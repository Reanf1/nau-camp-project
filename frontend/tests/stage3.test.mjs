import assert from 'node:assert/strict'
import { after, beforeEach, test } from 'node:test'
import { setImmediate as settle } from 'node:timers/promises'
import axios from 'axios'
import { createRenderer, createSSRApp, h, ref, ssrContextKey } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { createServer } from 'vite'
import { canAnalyze, evidenceSlice, lockedSource, validateDocument } from '../src/utils/topic.ts'

const caps = {
  llm: { available: true },
  asr: { available: true },
  tts: { available: true },
  realtime_voice: { available: true },
  limits: {
    audio_formats: ['wav', 'mp3'],
    max_audio_duration_seconds: 3600,
    max_audio_upload_mb: 100,
    max_doc_upload_mb: 10
  }
}
const source = { material_id: 7, material_revision_id: 11, version: 2, title: '换班计划', kind: 'schedule' }
const cite = { material_id: 7, material_revision_id: 11, char_start: 1, char_end: 4, quote: '检修组' }
const answer = {
  id: 31,
  topic_id: 1,
  created_at: '2026-12-05T12:00:00Z',
  question_text: '综合排期',
  material_snapshot_json: [source, { ...source, material_id: 8, material_revision_id: 12, version: 1, title: '交班表' }],
  judgment_status: 'insufficient_evidence',
  result_json: {
    judgment: { label: 'inference', stance: '暂缓', summary: '时段仍需核对' },
    next_actions: [{ label: 'recommendation', text: '联系晚班' }],
    core_facts: [{ label: 'fact', text: '班组已安排', source_refs: [cite] }],
    missing_info_gaps: ['缺少交班时间'],
    conflicts: [
      {
        topic: '换班时间',
        summary: '口头与书面记录有差异',
        side_a: '九点',
        side_b: '十点',
        side_a_refs: [cite],
        side_b_refs: [{ ...cite, material_id: 8, material_revision_id: 12, location: '第 2 页' }]
      }
    ],
    supporting_evidence: [{ text: '交班记录', source_refs: [cite] }],
    unverified_warnings: ['撤去一条无法核对的出处'],
    speech_script: '时段仍需核对。'
  }
}
const progress = (stage, extra = {}) => ({ stage, status: 'processing', ...extra })
let vite, key, handle, calls
const adapter = axios.defaults.adapter
// 没有匹配的用例时不启动 Vite，也不替换浏览器环境。
beforeEach(async () => {
  if (vite) return
  vite = await createServer({
    envDir: false,
    server: { middlewareMode: true, watch: null, hmr: false, ws: false }
  })
  key = (await vite.ssrLoadModule('/src/utils/topic.ts')).capabilitiesKey
  axios.defaults.adapter = async (config) => {
    calls.push(config)
    const result = await handle(config)
    return { config, status: 200, headers: result.headers ?? {}, data: result.blob ?? { code: 0, data: result } }
  }
  globalThis.window = {
    addEventListener() {},
    removeEventListener() {},
    location: new URL('http://localhost:5174/topics/1'),
    setTimeout
  }
})
beforeEach(() => {
  calls = []
  handle = config => assert.fail('意外请求 ' + config.url)
  const store = new Map()
  Object.defineProperty(globalThis, 'sessionStorage', { configurable: true, value: {
    setItem: (k, v) => store.set(k, v), getItem: k => store.get(k) ?? null, removeItem: k => store.delete(k),
  } })
})
after(async () => {
  if (!vite) return
  axios.defaults.adapter = adapter
  delete globalThis.window
  delete globalThis.sessionStorage
  await vite.close()
})

async function topicRouter(name, props, componentOnly = false) {
  const view = name.endsWith('View')
  const component = (await vite.ssrLoadModule('/src/' + (view ? 'views/' : 'components/') + name + '.vue')).default
  const route = { path: '/topics/:id', component: componentOnly ? { ...component, render: () => null } : component, props }
  const router = createRouter({ history: createMemoryHistory(), routes: [route, { path: '/topics', component }] })
  await router.push('/topics/1')
  return router
}

// 需要挂载和卸载的用例也通过 RouterView 提供真实路由与离开保护。
async function mountTopic(name, props) {
  const router = await topicRouter(name, props, true)
  const app = createRenderer({ createComment: () => ({}), insert() {}, remove() {} })
    .createApp({ render: () => h(RouterView) }).use(router)
  app.provide(ssrContextKey, {})
  app.provide(key, ref(caps))
  let state
  app.mixin({ mounted() { if (this.$.type.__name === name) state = this.$.setupState } })
  app.mount({})
  return { state, app }
}

async function render(name, props = {}, prepare = () => {}) {
  const router = await topicRouter(name, props)
  const app = createSSRApp({ render: () => h(RouterView) }).use(router)
  app.provide(key, ref(caps))
  let state
  const checks = []
  app.mixin({
    serverPrefetch() {
      if (this.$.type.__name === name) {
        state = this.$.setupState
        const work = Promise.resolve().then(() => prepare(state))
        checks.push(work)
        return work
      }
    }
  })
  const ctx = {}
  const html = await renderToString(app, ctx)
  await Promise.all(checks)
  return { html: html + (ctx.teleports?.body ?? ''), state, router }
}

test('材料达到上限仍可同步纪要，冲突后须先重读', async () => {
  assert.deepEqual([2, 3, 5, 6].map(canAnalyze), [false, true, true, false])
  assert.throws(() => validateDocument({ name: '换班.exe', size: 8 }, 10), /请选择/)
  assert.throws(() => validateDocument({ name: '排期.xlsx', size: 10 * 1024 ** 2 + 1 }, 10), /不能超过/)
  validateDocument({ name: '工单.PDF', size: 10 * 1024 ** 2 }, 10)
  const materials = Array.from({ length: 5 }, (_, i) => ({
    id: i + 1, title: '换班材料', current_version: 1, kind: i ? 'schedule' : 'minutes_snapshot',
    source_format: i ? 'pdf' : 'minutes', source_minutes_id: i ? null : 10, source_minutes_outdated: !i
  }))
  handle = () => ({ ...materials[0], current_version: 2, source_minutes_outdated: false })
  let updated
  let refreshes = 0
  const { html, state } = await render('TopicMaterials', { topicId: 1, materials,
    refresh: async () => { refreshes++ }, onUpdate: (m) => (updated = m) })
  assert.match(html, /disabled[^>]*>\s*＋ 新增材料/)
  assert.match(html, /原会议纪要有更新/)
  const dialog = await vite.ssrLoadModule('/src/utils/decisions.ts')
  const sync = async (choice) => {
    const pending = state.change(materials[0])
    assert.equal(dialog.decision.value.accept, '确认同步')
    dialog.answer(choice)
    await pending
  }
  await sync('cancel')
  assert.equal(calls.length, 0)
  await sync('accept')
  assert.equal(updated.current_version, 2)
  assert.equal(calls[0].url, '/v1/materials/1')
  assert.deepEqual(JSON.parse(calls[0].data), { sync_from_minutes: true, expected_version: 1 })
  const { ApiError } = await vite.ssrLoadModule('/src/api/client.ts')
  handle = () => { throw new ApiError(409, 40901, '材料已更新') }
  await sync('accept')
  assert.equal(state.conflictId, 1)
  await state.change(materials[0])
  await state.reload()
  assert.equal(refreshes, 1)
  assert.equal(calls.length, 2)
  assert.equal(state.conflictId, undefined)
})

test('导入仅列出已保存纪要，使用纪要编号并拦截重复导入', async () => {
  handle = ({ url }) => url === '/v1/meetings'
    ? [{ id: 17, has_minutes: true }, { id: 18, has_minutes: false }]
    : { id: 83, status: 'saved' }
  const { state: m } = await render('MaterialDialog', { topicId: 1, materials: [] })
  await m.switchMode('minutes')
  assert.deepEqual(m.meetings.map(x => x.id), [17])
  m.mid = 17
  await m.save()
  assert.deepEqual(JSON.parse(calls.at(-1).data), {
    source_format: 'minutes',
    source_minutes_id: 83,
    kind: 'minutes_snapshot'
  })
  const savedCount = calls.length
  const duplicate = await render('MaterialDialog', { topicId: 1, materials: [{ source_minutes_id: 83 }] }, async s => {
    s.mode = 'minutes'
    s.mid = 17
    s.title = '换班补充说明'
    assert.equal(await s.save(), false)
  })
  assert.deepEqual(calls.slice(savedCount).map(c => c.url), ['/v1/meetings/17/minutes'])
  assert.match(duplicate.html, /该会议纪要已在本主题材料中，请直接在列表中编辑或同步/)
  assert.equal(duplicate.state.title, '换班补充说明')
})

test('锁定版本与 Unicode 码点同时匹配，归档后复用缓存，错引不高亮', async () => {
  assert.equal(lockedSource([source], { ...cite, material_revision_id: 12 }), undefined)
  assert.deepEqual(evidenceSlice('🔧检修组今早', cite), { before: '🔧', mark: '检修组', after: '今早' })
  assert.throws(() => evidenceSlice('🔧别的文本', cite), /不符/)
  handle = () => ({ id: 11, material_id: 7, version: 2, title: source.title, is_archived: true, normalized_text: '🔧检修组今早' })
  const { html, state } = await render(
    'SourceRevisionDrawer',
    { archived: true, source: { materialId: 7, revisionId: 11, version: 2, title: '旧排期', citation: cite } },
    async (s) => {
      // 立即监听已发起首次读取，等待其异步回写。
      await settle()
      await s.load()
    }
  )
  assert.match(html, /已归档历史版本（第 2 版）/)
  assert.match(html, /<mark>检修组<\/mark>/)
  await state.load()
  assert.deepEqual(calls.map(c => c.url), ['/v1/materials/7/revisions/2'])
})

test('双页并发编辑及重传遇到版本冲突，保留草稿和文件，主动重读后才允许按新版保存', async () => {
  const { ApiError } = await vite.ssrLoadModule('/src/api/client.ts')
  for (const reupload of [false, true]) {
    const material = { id: 7, title: '巡检计划', kind: 'schedule', current_version: 1 }
    const latest = { ...material, title: '负责人提交的计划', kind: 'requirement', current_version: 2 }
    const writes = []
    handle = ({ method, url, data }) => {
      if (url.endsWith('/materials')) return [latest]
      if (method === 'get') return { version: url.endsWith('/1') ? 1 : 2,
        title: latest.title, kind: latest.kind, normalized_text: url.endsWith('/1') ? '周日检查' : '周一检查' }
      const body = reupload ? Object.fromEntries(data) : JSON.parse(data)
      writes.push(body)
      if (Number(body.expected_version) !== 2) throw new ApiError(409, 40901, '版本冲突')
      return { ...latest, current_version: 3 }
    }
    const { state } = await render('MaterialDialog', { topicId: 1, materials: [material], material, reupload })
    await state.read()
    state.title = '我的巡检记录'
    state.kind = 'other'
    if (reupload) state.pick({ target: { files: [new File(['现场记录'], '巡检.md')] } })
    else state.text = '需要复查泵站'
    assert.equal(await state.save(), false)
    assert.equal(state.conflict, true)
    assert.equal(await state.save(), false)
    assert.equal(writes.length, 1)
    await state.read()
    assert.equal(state.comparison.normalized_text, '周一检查')
    assert.deepEqual([state.title, state.kind, reupload ? state.file.name : state.text],
      ['我的巡检记录', 'other', reupload ? '巡检.md' : '需要复查泵站'])
    assert.ok(await state.save())
    assert.deepEqual(writes.map(w => w.expected_version), reupload ? ['1', '2'] : [1, 2])
    assert.equal(calls.at(-1).url, reupload ? '/v1/materials/7/upload' : '/v1/materials/7')
    assert.equal(reupload ? writes[1].file.name : writes[1].text, reupload ? '巡检.md' : '需要复查泵站')
  }
})

test('跨页修改纪要只刷新关联材料，读取失败保留当前答案和材料', async t => {
  const tab = new EventTarget(), page = new EventTarget()
  page.visibilityState = 'visible'
  replaceForTest(t, globalThis, 'window', tab)
  replaceForTest(t, globalThis, 'document', page)
  const material = { id: 7, source_minutes_outdated: false }
  handle = ({ url }) => url.endsWith('/materials') ? [material] : url.endsWith('/decisions') ? [answer] : { id: 1 }
  const { state, app } = await mountTopic('TopicWorkbenchView')
  try {
    await settle()
    const history = state.answers
    assert.equal(state.active.id, answer.id)
    calls = []
    handle = () => [{ ...material, source_minutes_outdated: true }]
    tab.dispatchEvent(Object.assign(new Event('storage'), { key: 'peixun:minutes-sync' }))
    await settle()
    assert.deepEqual(calls.map(c => c.url), ['/v1/topics/1/materials'])
    assert.equal(state.materials[0].source_minutes_outdated, true)
    assert.equal(state.answers, history)
    handle = () => { throw new Error('连接中断') }
    tab.dispatchEvent(new Event('pageshow'))
    await settle()
    assert.equal(state.materials[0].source_minutes_outdated, true)
    assert.equal(state.error, '')
  } finally {
    app.unmount()
  }
})

test('实时正式答案自动选中并去重，切换历史仍按各自的原始版本打开出处', async () => {
  const { state } = await render('TopicWorkbenchView')
  state.showAnswer(answer)
  const newer = { ...answer, id: 32, material_snapshot_json: [{ ...source, material_revision_id: 15, version: 3 }] }
  state.showAnswer(newer)
  state.showAnswer(newer)
  state.showAnswer({ ...answer, id: 33, topic_id: 9 })
  assert.deepEqual(state.answers.map(a => a.id), [32, 31])
  assert.equal(state.active.id, 32)
  state.selected = 31
  state.view(state.active.material_snapshot_json[0], cite)
  assert.deepEqual(state.source, { materialId: 7, revisionId: 11, version: 2, title: '换班计划', citation: cite })
})

test('校对后的语音问题遇到材料改版，刷新后用新编号重跑，只发布核实过的答案', async () => {
  const ids = [], delivered = []
  let refreshes = 0, polls = 0
  handle = ({ url, data, params }) => {
    if (url.endsWith('/decisions')) {
      const body = JSON.parse(data)
      ids.push(body.request_id)
      assert.equal(params.background, true)
      assert.equal(body.question_text, '请核对晚班排期')
      assert.equal(body.speech_job_id, 91)
      return ids.length === 1
        ? progress('failed', { status: 'failed', error_code: 40904, error_message: '材料已更新' })
        : progress('calling_llm')
    }
    if (url.includes('/requests/')) {
      assert.deepEqual(delivered, [])
      return ++polls === 1
        ? progress('verifying')
        : progress('succeeded', { status: 'succeeded', answer_id: 31 })
    }
    assert.equal(url, '/v1/decisions/31')
    return answer
  }
  const { state } = await render('DecisionQuestion', {
    topicId: 1, count: 3, refresh: async () => { refreshes++ }, onAnswer: a => delivered.push(a)
  })
  state.adoptAudio({ job_id: 91, raw_text: '请问明天排期' }, '巡检.wav')
  state.question = '请核对晚班排期'
  await state.run()
  assert.ok(state.stale)
  assert.deepEqual(delivered, [])
  await state.run()
  assert.notEqual(ids[0], ids[1])
  assert.equal(refreshes, 1)
  assert.equal(polls, 2)
  assert.deepEqual(delivered, [answer])
  assert.equal(state.dirty, false)
})

test('分析中阻止第二次选录音，迟到的答案不能清空下一条问题', async () => {
  const props = { topicId: 1, count: 3, refresh: async () => {} }
  const { state, router } = await render('DecisionQuestion', props)
  const dialogs = await vite.ssrLoadModule('/src/utils/decisions.ts')
  async function tryLeaving() {
    const leaving = router.push('/topics')
    await settle()
    assert.match(dialogs.decision.value?.title ?? '', /未保存/)
    dialogs.answer('cancel')
    await leaving
    assert.equal(router.currentRoute.value.fullPath, '/topics/1')
  }
  const gate = Promise.withResolvers()
  handle = ({ url }) => url.endsWith('/decisions') ? gate.promise : answer
  state.adoptAudio({ job_id: 57, raw_text: '今天的检修条件是什么？' }, '检修.wav')
  await tryLeaving()
  const running = state.run()
  await state.attach({ target: { files: [new File(['其他录音'], '其他.wav')] } })
  state.question = '明天是否需要备车？'
  state.clearAudio()
  gate.resolve(progress('succeeded', { status: 'succeeded', answer_id: 31 }))
  await running
  assert.deepEqual([state.question, state.job, state.dirty], ['明天是否需要备车？', undefined, true])
  assert.deepEqual(calls.map(c => c.url), ['/v1/topics/1/decisions', '/v1/decisions/31'])
  await tryLeaving()
})

test('证据不足时展示缺口与分属不同版本的双方出处，朗读失败可恢复', async t => {
  let fail = true
  handle = ({ data }) => {
    assert.equal(JSON.parse(data).decision_answer_id, 31)
    return fail
      ? {
          blob: new Blob([JSON.stringify({ code: 50203, message: 'WAV 文件头无效' })]),
          headers: { 'content-type': 'application/json' }
        }
      : { blob: new Blob(['声音']), headers: { 'content-type': 'audio/mpeg' } }
  }
  replaceForTest(t, globalThis, 'Audio', class {
    async play() {}
    pause() {}
    removeAttribute() {}
    load() {}
  })
  const { state, html } = await render('DecisionAnswer', { answer })
  assert.match(html, /依据不足.*班组已安排.*缺少交班时间.*交班记录/s)
  assert.match(html, /九点.*?查看出处 · 换班计划（第 2 版）.*?十点.*?查看出处 · 交班表（第 1 版 · 第 2 页）/s)
  await state.speak()
  assert.equal(state.reading, 'idle')
  assert.match(state.error, /暂时无法播放语音/)
  fail = false
  await state.speak()
  assert.equal(state.reading, 'playing')
  assert.equal(state.error, '')
  state.stop()
})

function replaceForTest(t, target, name, value) {
  const old = Object.getOwnPropertyDescriptor(target, name)
  Object.defineProperty(target, name, { configurable: true, value })
  t.after(() => old ? Object.defineProperty(target, name, old) : Reflect.deleteProperty(target, name))
}

// 只替换物理设备，组件仍走实际 48kHz 采集、降采样、结束回执、WAV 封装和上传。
function questionMic(t) {
  const contexts = [], tracks = []
  replaceForTest(t, navigator, 'mediaDevices', { async getUserMedia() {
    const track = { stop() { this.stopped = true } }
    tracks.push(track)
    return { getTracks: () => [track], getAudioTracks: () => [track] }
  } })
  replaceForTest(t, globalThis, 'AudioContext', class {
    sampleRate = 48000
    constructor() { contexts.push(this) }
    createMediaStreamSource() { return { connect() {}, disconnect() {} } }
    createScriptProcessor() { return this.processor = { connect() {}, disconnect() {} } }
    async resume() {}
    async close() { this.closed = true }
  })
  return { tracks, contexts, feed(samples) {
    contexts.at(-1).processor.onaudioprocess({ inputBuffer: { getChannelData: () => new Float32Array(samples).fill(.5) } })
  } }
}

test('按键录音提交含尾帧的录音文件，转写结果须经选择才替换手填问题', async t => {
  const mic = questionMic(t)
  const gate = Promise.withResolvers()
  handle = () => gate.promise
  const { state } = await render('DecisionQuestion', { topicId: 1, count: 3, refresh: async () => {} })
  await state.startRecording()
  mic.feed(48003)
  state.microphone.toggle()
  state.question = '保留我的新问题'
  assert.ok(mic.tracks[0].stopped && mic.contexts[0].closed)
  gate.resolve({ job_id: 81, raw_text: '新机组是否就绪' })
  await settle()
  assert.deepEqual(calls.map(c => c.url), ['/v1/topics/1/question-audio'])
  const file = calls[0].data.get('file')
  assert.equal(file.type, 'audio/wav')
  assert.equal(file.size, 44 + 16001 * 2)
  assert.equal(Buffer.from(await file.arrayBuffer()).readUInt32LE(24), 16000)
  assert.equal(state.question, '保留我的新问题')
  state.adoptAudio(state.alternate.result, state.alternate.filename)
  assert.deepEqual([state.question, state.job], ['新机组是否就绪', 81])
})

test('过短录音和拒绝授权不上传，卸载后释放迟到的麦克风授权', async t => {
  const mic = questionMic(t)
  const { state, app } = await mountTopic('DecisionQuestion', { topicId: 1, count: 3, refresh: async () => {} })
  state.question = '回退方案是否齐备？'
  await state.startRecording()
  mic.feed(1000)
  state.microphone.toggle()
  assert.match(state.error, /录音太短/)
  assert.ok(mic.tracks[0].stopped)
  const device = navigator.mediaDevices.getUserMedia
  navigator.mediaDevices.getUserMedia = async () => { throw new Error('NotAllowedError') }
  await state.startRecording()
  assert.match(state.error, /localhost:5174.*麦克风权限/)
  assert.equal(state.uploadDisabled, false); assert.equal(state.question, '回退方案是否齐备？')
  const permission = Promise.withResolvers()
  navigator.mediaDevices.getUserMedia = () => permission.promise
  const opening = state.startRecording()
  app.unmount()
  permission.resolve(await device())
  await opening
  assert.ok(mic.tracks.every(track => track.stopped) && mic.contexts.every(ctx => ctx.closed))
  assert.equal(calls.length, 0)
})

function voiceSocket(t) {
  let ws
  const frames = []
  replaceForTest(t, globalThis, 'WebSocket', class {
    static OPEN = 1
    readyState = 1
    constructor(url) {
      assert.equal(url, 'ws://localhost:5174/api/v1/topics/1/realtime')
      ws = this
    }
    send(raw) { frames.push(JSON.parse(raw)) }
    close() {}
  })
  return { frames, socket: () => ws, packet: e => ws.onmessage({ data: JSON.stringify(e) }) }
}

test('采集线程跨回调将 48kHz 两声道变为 16kHz 小端单声道，手动发送前冲出尾帧', async t => {
  let Input
  replaceForTest(t, globalThis, 'sampleRate', 48000)
  replaceForTest(t, globalThis, 'AudioWorkletProcessor', class { port = {} })
  replaceForTest(t, globalThis, 'registerProcessor', (_, ctor) => { Input = ctor })
  await import('../src/audio/pcm-input.worklet.js?worklet-test')
  const node = new Input(),
    sent = []
  node.port.postMessage = (buffer) => sent.push(buffer)
  node.port.onmessage({ data: 'start' })
  const channels = [new Float32Array(128).fill(1), new Float32Array(128)]
  for (let i = 0; i < 16; i++) node.process([channels])
  node.port.onmessage({ data: 'commit' })
  node.process([channels])
  assert.deepEqual(
    sent.map((b) => b.byteLength ?? b),
    [1280, 84, 'commit']
  )
  assert.equal(new DataView(sent[0]).getInt16(0, true), 16384)
})

test('实时语音配置确认后才开麦，切换模式丢弃旧帧，首帧后锁定设置', async t => {
  const { frames, packet } = voiceSocket(t)
  const { tracks } = questionMic(t)
  const nodes = []
  AudioContext.prototype.audioWorklet = { async addModule() {} }
  replaceForTest(t, globalThis, 'AudioWorkletNode', class {
    port = { postMessage() {}, close() {} }
    constructor() { nodes.push(this) }
    connect() {}
    disconnect() {}
  })
  const { state } = await render('RealtimeVoice', { topicId: 1, count: 3 })
  t.after(() => state.disconnect())
  state.connect()
  packet({ type: 'session.ready' })
  state.enableMic()
  assert.equal(tracks.length, 0)
  packet({ type: 'session.updated', mode: 'manual', silence_duration_ms: 1500 })
  await settle()
  const lateFrame = nodes[0].port.onmessage
  state.mode = 'server_vad'
  state.configure()
  packet({ type: 'session.updated', mode: 'server_vad', silence_duration_ms: 1200 })
  await settle()
  lateFrame({ data: new ArrayBuffer(1280) })
  assert.equal(state.audioStarted, false)
  nodes[1].port.onmessage({ data: new ArrayBuffer(1280) })
  assert.equal(frames.at(-1).type, 'audio.append')
  assert.ok(state.settingsLocked)
  state.disconnect()
  assert.ok(tracks.every(track => track.stopped))
})

test('实时语音顺序播放，插话时上报实际播放位置，忽略迟到的音频', async t => {
  const { frames, packet } = voiceSocket(t)
  const schedule = []
  let ctx, stops = 0
  replaceForTest(t, globalThis, 'AudioContext', class {
    currentTime = 1
    constructor() { ctx = this }
    async resume() {}
    async close() {}
    createBuffer(_channels, size, hz) {
      assert.equal(hz, 24000)
      return { duration: size / hz, getChannelData: () => new Float32Array(size) }
    }
    createBufferSource() {
      return { connect() {}, disconnect() {}, start(t) { schedule.push(t) }, stop() { stops++ } }
    }
  })
  const { state } = await render('RealtimeVoice', { topicId: 1, count: 3 })
  t.after(() => state.disconnect())
  state.connect()
  packet({ type: 'session.ready' })
  packet({ type: 'session.updated', mode: 'manual', silence_duration_ms: 800 })
  const audio = { response_id: 'r', item_id: 'a', type: 'response.audio.delta', delta: btoa('\0'.repeat(4800)) }
  packet({ type: 'response.created', response_id: 'r' })
  packet(audio)
  packet(audio)
  assert.ok(schedule[1] > schedule[0])
  ctx.currentTime = schedule[0] + 0.05
  packet({ type: 'input_audio_buffer.speech_started' })
  const cut = frames.at(-1)
  assert.equal(cut.type, 'interrupt')
  assert.ok(cut.played_ms >= 49 && cut.played_ms <= 50)
  packet({ type: 'interrupted' })
  packet(audio)
  assert.equal(stops, 2)
  assert.equal(schedule.length, 2)
})

test('实时研判重试清除旧错误，迟到的正式答案保留历史且不覆盖当前提示', async () => {
  const published = []
  const { state } = await render('RealtimeVoice', { topicId: 1, onAnswer: a => published.push(a.id) })
  const first = { call_id: '首轮', request_id: '第一问' }, retry = { call_id: '重试', request_id: '第二问' }
  const failed = { type: 'error', code: 50201, message: '研判未完成' }
  state.receive({ type: 'tool_call_started', ...first })
  state.receive({ ...failed, ...first })
  assert.match(state.error, /无法得到可核对的分析结果/)
  state.receive({ type: 'tool_call_started', ...retry })
  assert.equal(state.error, '')
  state.error = '连接曾中断'
  state.receive({ type: 'decision_answer_ready', call_id: first.call_id, answer: { ...answer, request_id: first.request_id } })
  assert.equal(state.error, '连接曾中断')
  state.receive({ type: 'decision_answer_ready', call_id: retry.call_id, answer: { ...answer, id: 32, request_id: retry.request_id } })
  assert.deepEqual(published, [31, 32])
  assert.equal(state.error, '')
})

test('会话存储拒绝访问时保留未保存的问题', async t => {
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'sessionStorage')
  Object.defineProperty(globalThis, 'sessionStorage', { configurable: true, get() { throw new DOMException('禁止访问', 'SecurityError') } })
  t.after(() => Object.defineProperty(globalThis, 'sessionStorage', previous))
  const { state } = await render('DecisionQuestion', { topicId: 1, count: 3, refresh: async () => {} })
  state.question = '尚未保存的文字'
  assert.equal(await state.storeDraft(), false)
  assert.equal(state.dirty, true)
})

test('实时语音发送失败保留草稿，重连后仅发送用户修订的文字', async t => {
  const { frames, packet, socket } = voiceSocket(t)
  const { state } = await render('RealtimeVoice', { topicId: 1, count: 3 })
  t.after(() => state.disconnect())
  state.connect()
  packet({ type: 'session.ready' })
  state.typed = '检查下一班安排'
  state.savedText = '检查下一班'
  sessionStorage.setItem(state.textKey, state.savedText)
  socket().send = () => { throw new Error('连接已断开') }
  state.sendText()
  assert.match(state.error, /输入内容已保留/)
  assert.equal(state.typed, '检查下一班安排')
  assert.equal(sessionStorage.getItem(state.textKey), state.savedText)
  assert.equal(state.captions.length, 0)
  state.typed = '夜班设备由谁交接？'
  state.connect()
  packet({ type: 'session.ready' })
  state.sendText()
  assert.deepEqual(frames.filter(f => f.type === 'text'), [{ type: 'text', text: '夜班设备由谁交接？' }])
  assert.deepEqual(state.captions.map(c => c.text), ['夜班设备由谁交接？'])
  assert.deepEqual([state.typed, state.savedText, sessionStorage.getItem(state.textKey)], ['', '', null])
})
