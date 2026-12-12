import assert from 'node:assert/strict'
import { after, beforeEach, test } from 'node:test'
import { readFileSync } from 'node:fs'
import axios from 'axios'
import { createRenderer, createSSRApp, h, ref, ssrContextKey } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createMemoryHistory, createRouter, routeLocationKey, RouterView } from 'vue-router'
import { createServer } from 'vite'
import { canAddMaterial, canAnalyze, evidenceSlice, lockedSource, validateDocument } from '../src/utils/topic.ts'
import { questionWav } from '../src/utils/wav.ts'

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
  material_snapshot_json: [source],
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
        side_b_refs: [cite]
      }
    ],
    supporting_evidence: [{ text: '交班记录', source_refs: [cite] }],
    unverified_warnings: ['撤去一条无法核对的出处'],
    speech_script: '时段仍需核对。'
  }
}
const progress = (stage, extra = {}) => ({
  stage,
  status: 'processing',
  answer_id: null,
  error_code: null,
  error_message: null,
  ...extra
})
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
  Object.defineProperty(globalThis, 'sessionStorage', {
    configurable: true,
    value: new (class extends Map {
      setItem(k, v) {
        this.set(k, v)
      }
      getItem(k) {
        return this.get(k) ?? null
      }
      removeItem(k) {
        this.delete(k)
      }
    })()
  })
})
after(async () => {
  if (!vite) return
  axios.defaults.adapter = adapter
  delete globalThis.window
  delete globalThis.sessionStorage
  await vite.close()
})

// 运行已编译组件的渲染及交互方法，用可观测的网络请求断言成功和失败路径。
async function render(name, props = {}, prepare = () => {}) {
  const view = name.endsWith('View')
  const component = (await vite.ssrLoadModule('/src/' + (view ? 'views/' : 'components/') + name + '.vue')).default
  const route = { path: '/topics/:id', component, props }
  const router = createRouter({ history: createMemoryHistory(), routes: [route, { path: '/topics', component }] })
  await router.push('/topics/1')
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
test('主题列表按名称或简介实时筛选，计数、卡片操作和空状态与结果一致', async () => {
  const topics = [
    { id: 1, title: '冷链运力', description: '评估夜间调度', active_material_count: 2 },
    { id: 2, title: '仓储升级', description: '规划 WMS 上线', active_material_count: 4 }
  ]
  const list = (query, rows = topics) => render('TopicsView', {}, (s) => {
    s.loading = false
    s.topics = rows
    s.query = query
  })
  const { html, state } = await list(' wms ')
  assert.match(html, /主题列表 <span class="count">1</)
  assert.match(html, /<h3><a[^>]*href="\/topics\/2"[^>]*>仓储升级</)
  assert.doesNotMatch(html, /冷链运力/)
  for (const action of ['打开主题', '编辑主题', '删除']) assert.ok(html.includes('>' + action + '<'))
  state.query = '运力'
  assert.deepEqual(state.results.map((t) => t.id), [1])
  state.query = ''
  assert.equal(state.results.length, 2)
  assert.match((await list('港口')).html, /没有匹配的决策主题<\/h2><p>试试其他关键词。/)
  assert.match((await list('', [])).html, /还没有决策主题/)
})
test('两个窗口分别编辑主题标题和简介只提交各自改动，并接收服务端合并后的主题', async () => {
  const initial = { id: 8, title: '夜班交接', description: '一号线', active_material_count: 2 }
  let latest = { ...initial }
  calls = []
  handle = config => (latest = { ...latest, ...JSON.parse(config.data) })
  const a = (await render('TopicsView')).state, b = (await render('TopicsView')).state
  a.edit(initial); b.edit(initial)
  a.title = '线路交接'
  assert.ok(await a.save())
  b.description = ''
  assert.ok(await b.save())
  assert.deepEqual(calls.map(c => JSON.parse(c.data)), [{ title: '线路交接' }, { description: '' }])
  assert.deepEqual(b.topics[0], { ...initial, title: '线路交接', description: '' })
  b.edit(latest); b.title += ' '
  assert.ok(await b.save())
  assert.equal(b.open, false)
  assert.equal(calls.length, 2)
})
test('新增与分析材料范围分别校验，五份时仍能编辑、重传与同步', async () => {
  assert.deepEqual([2, 3, 5, 6].map(canAnalyze), [false, true, true, false])
  assert.deepEqual([2, 4, 5].map(canAddMaterial), [true, true, false])
  assert.throws(() => validateDocument({ name: '换班.exe', size: 8 }, 10), /请选择/)
  assert.throws(() => validateDocument({ name: '排期.xlsx', size: 10 * 1024 ** 2 + 1 }, 10), /不能超过/)
  validateDocument({ name: '工单.PDF', size: 10 * 1024 ** 2 }, 10)
  const materials = Array.from({ length: 5 }, (_, i) => ({
    id: i + 1,
    title: '换班材料',
    current_version: 1,
    kind: i < 2 ? 'minutes_snapshot' : 'document',
    source_format: i < 2 ? 'minutes' : i === 2 ? 'paste' : 'pdf',
    source_minutes_id: i < 2 ? i + 10 : null,
    source_minutes_outdated: i === 0
  }))
  calls = []
  handle = () => ({ ...materials[0], current_version: 2, source_minutes_outdated: false })
  let updated
  let refreshes = 0
  const { html, state } = await render('TopicMaterials', { topicId: 1, materials,
    refresh: async () => { refreshes++ }, onUpdate: (m) => (updated = m) })
  assert.match(html, /disabled[^>]*>\s*＋ 新增材料/)
  assert.match(html, /原会议纪要有更新/)
  const cards = [...html.matchAll(/<article\b[^>]*>(.*?)<\/article>/gs)].map((match) => match[1])
  assert.deepEqual(cards.map((card) => card.includes('重新上传')), [false, false, true, true, true])
  for (const card of cards) {
    for (const action of ['查看原文', '编辑', '归档']) assert.ok(card.includes('>' + action + '<'))
  }
  const dialog = await vite.ssrLoadModule('/src/utils/decisions.ts')
  const sync = async (choice) => {
    const pending = state.change(materials[0])
    assert.equal(dialog.decision.value.accept, '确认同步')
    assert.match(dialog.decision.value.message, /替换当前材料正文/)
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
test('主题录入及纪要导入使用实际纪要编号，空标题保留表单', async () => {
  calls = []
  handle = ({ url }) =>
    url === '/v1/meetings'
      ? [
          { id: 17, has_minutes: true },
          { id: 18, has_minutes: false }
        ]
      : url.endsWith('/minutes')
        ? { id: 83, status: 'saved' }
        : { id: 4, title: '换班', active_material_count: 0 }
  const { state: topics } = await render('TopicsView')
  topics.edit()
  assert.equal(await topics.save(), false)
  topics.title = '换班'
  assert.equal(await topics.save(), true)
  const { state: m } = await render('MaterialDialog', { topicId: 1, materials: [] })
  await m.switchMode('minutes')
  assert.deepEqual(
    m.meetings.map((x) => x.id),
    [17]
  )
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
  calls = []
  const longTitle = '值班交接表'.repeat(51)
  handle = () => ({
    id: 11,
    material_id: 7,
    version: 2,
    title: longTitle,
    is_archived: true,
    normalized_text: '🔧检修组今早'
  })
  const { html, state } = await render(
    'SourceRevisionDrawer',
    { archived: true, source: { materialId: 7, revisionId: 11, version: 2, title: '旧排期', citation: cite } },
    async (s) => {
      // 立即监听已发起首次读取，等待其异步回写。
      await new Promise((resolve) => setImmediate(resolve))
      await s.load()
    }
  )
  assert.match(html, /已归档历史版本（第 2 版）/)
  assert.match(html, /<mark>检修组<\/mark>/)
  assert.ok(html.includes(longTitle + '</h2>'))
  assert.match(html, /<div class="dialog-body">[\s\S]*<mark>检修组<\/mark>/)
  const css = readFileSync(new URL('../src/styles/main.css', import.meta.url), 'utf8')
  assert.match(css, /\.dialog-head h2\s*\{[^}]*max-height:[^}]*overflow-y:\s*auto/)
  assert.match(css, /\.dialog-body\s*\{[^}]*min-height:\s*0;[^}]*overflow-y:\s*auto/)
  await state.load()
  assert.deepEqual(
    calls.map((c) => c.url),
    ['/v1/materials/7/revisions/2']
  )
})
test('编辑和重传始终更新原材料；关闭有改动的表单须先处置草稿', async () => {
  const material = { id: 5, title: '车辆轮检', kind: 'schedule', current_version: 2 }
  const dialog = await vite.ssrLoadModule('/src/utils/decisions.ts')
  calls = []
  handle = ({ method }) => method === 'get' ? { normalized_text: '周日轮检' } : { ...material, current_version: 3 }
  const { state } = await render('MaterialDialog', { topicId: 1, materials: [material], material })
  await state.read()
  assert.equal(state.dirty, false)
  state.text = '周六轮检'
  const closing = state.close()
  assert.match(dialog.decision.value.title, /未保存/)
  dialog.answer('cancel')
  await closing
  assert.equal(calls.length, 1)
  assert.equal(state.text, '周六轮检')
  await state.save()
  assert.deepEqual([calls[1].method, calls[1].url, JSON.parse(calls[1].data).text], ['patch', '/v1/materials/5', '周六轮检'])
  const { state: replace } = await render('MaterialDialog', { topicId: 1, materials: [material], material, reupload: true })
  replace.pick({ target: { files: [new File(['周一轮检'], '新排期.md')] } })
  assert.ok(await replace.save())
  assert.equal(calls[2].url, '/v1/materials/5/upload')
  assert.equal(calls[2].data.get('file').name, '新排期.md')
  assert.equal(calls[2].data.get('kind'), 'schedule')
  assert.equal(calls[2].data.get('expected_version'), '2')
})
test('首次上传和重传使用中文选档按钮，文件名只显示一次，读取和保存时禁止选择', async () => {
  const upload = (props, prepare) => render('MaterialDialog', { topicId: 1, materials: [], ...props }, prepare)
  const { html } = await upload({}, (s) => s.switchMode('upload'))
  assert.match(html, /<button[^>]*>选择文档<\/button>/)
  assert.match(html, /<input\b(?=[^>]*\bhidden)(?=[^>]*type="file")(?=[^>]*accept="\.txt,\.md,\.docx,\.xlsx,\.pdf")[^>]*>/)
  assert.match(html, /每份最多 10 MiB/)
  const file = new File(['周三检查设备'], '巡检计划.md')
  for (const phase of ['busy', 'loading']) {
    const result = await upload({ material: { id: 5, title: '检修计划', current_version: 1 }, reupload: true }, (s) => {
      s.pick({ target: { files: [file] } })
      s[phase] = true
    })
    assert.match(result.html, /<button[^>]* disabled[^>]*>重新选择文档<\/button>/)
    assert.equal(result.html.split(file.name).length - 1, 1)
  }
})
test('双页并发编辑及重传遇到版本冲突，保留草稿和文件，主动重读后才允许按新版保存', async () => {
  const { ApiError } = await vite.ssrLoadModule('/src/api/client.ts')
  for (const reupload of [false, true]) {
    const material = { id: 7, title: '巡检计划', kind: 'schedule', current_version: 1 }
    const latest = { ...material, title: '负责人提交的计划', kind: 'requirement', current_version: 2 }
    calls = []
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
    assert.equal(writes[1].title, '我的巡检记录')
    assert.equal(reupload ? writes[1].file.name : writes[1].text, reupload ? '巡检.md' : '需要复查泵站')
  }
})
test('切回主题页只刷新材料，合并焦点与可见事件，读取失败或离开页面不打扰用户', async t => {
  const component = (await vite.ssrLoadModule('/src/views/TopicWorkbenchView.vue')).default
  const tab = new EventTarget(), page = new EventTarget()
  page.visibilityState = 'visible'
  replaceForTest(t, globalThis, 'window', tab)
  replaceForTest(t, globalThis, 'document', page)
  const material = { id: 7, source_minutes_outdated: false }
  calls = []
  handle = ({ url }) => url.endsWith('/materials') ? [material] : url.endsWith('/decisions') ? [answer] : { id: 1 }
  // 用客户端渲染器挂载工作台，真实执行添加和移除监听的生命周期。
  const app = createRenderer({ createComment: () => ({}), insert() {}, remove() {} })
    .createApp({ ...component, render: () => null })
  app.provide(ssrContextKey, {})
  app.provide(routeLocationKey, { params: { id: '1' } })
  const state = app.mount({}).$.setupState
  const settle = () => new Promise(resolve => setImmediate(resolve))
  try {
    await settle()
    const history = state.answers
    assert.equal(state.active.id, answer.id)
    calls = []
    const pending = Promise.withResolvers()
    handle = () => pending.promise
    page.visibilityState = 'hidden'
    page.dispatchEvent(new Event('visibilitychange'))
    await settle()
    assert.equal(calls.length, 0)
    tab.dispatchEvent(new Event('focus'))
    await settle()
    assert.equal(calls.length, 1)
    page.visibilityState = 'visible'
    page.dispatchEvent(new Event('visibilitychange'))
    tab.dispatchEvent(new Event('focus'))
    await settle()
    assert.deepEqual(calls.map(c => c.url), ['/v1/topics/1/materials'])
    assert.equal(state.loading, false)
    pending.resolve([{ ...material, source_minutes_outdated: true }])
    await settle()
    assert.equal(state.materials[0].source_minutes_outdated, true)
    assert.equal(state.answers, history)
    assert.equal(state.active.id, answer.id)
    handle = () => [material]
    tab.dispatchEvent(Object.assign(new Event('storage'), { key: '其他数据' }))
    await settle()
    assert.equal(calls.length, 1)
    tab.dispatchEvent(Object.assign(new Event('storage'), { key: 'peixun:minutes-sync' }))
    await settle()
    assert.equal(state.materials[0].source_minutes_outdated, false)
    handle = () => { throw new Error('连接中断') }
    tab.dispatchEvent(new Event('pageshow'))
    await settle()
    assert.equal(calls.length, 3)
    assert.equal(state.error, '')
    assert.equal(state.materials[0].source_minutes_outdated, false)
  } finally {
    app.unmount()
  }
  tab.dispatchEvent(new Event('focus'))
  tab.dispatchEvent(new Event('pageshow'))
  tab.dispatchEvent(Object.assign(new Event('storage'), { key: 'peixun:minutes-sync' }))
  page.dispatchEvent(new Event('visibilitychange'))
  await settle()
  assert.equal(calls.length, 3)
})
test('实时正式答案自动选中并去重，切换历史仍按各自的原始版本打开出处', async () => {
  const { state } = await render('TopicWorkbenchView')
  state.showAnswer(answer)
  state.showAnswer({ ...answer, id: 32 })
  state.showAnswer({ ...answer, id: 32 })
  state.showAnswer({ ...answer, id: 33, topic_id: 9 })
  assert.deepEqual(state.answers.map(a => a.id), [32, 31])
  assert.equal(state.active.id, 32)
  state.selected = 31
  state.view(state.active.material_snapshot_json[0], cite)
  assert.deepEqual(state.source, { materialId: 7, revisionId: 11, version: 2, title: '换班计划', citation: cite })
})
test('语音问题可校对，按阶段轮询且只接收核实答案；材料改版后刷新并使用新编号', async () => {
  calls = []
  sessionStorage.clear()
  globalThis.document = {
    createElement: () => ({
      duration: 4,
      set src(v) {
        queueMicrotask(() => this.onloadedmetadata?.())
      },
      removeAttribute() {},
      load() {}
    })
  }
  let askCount = 0,
    refreshes = 0,
    delivered = [],
    view
  const ids = [],
    stages = []
  handle = ({ url, data, params }) => {
    if (url.endsWith('question-audio')) {
      assert.equal(data.get('file').name, '巡检.wav')
      return { job_id: 91, raw_text: '请问明天排期' }
    }
    if (url.endsWith('/decisions')) {
      const body = JSON.parse(data)
      ids.push(body.request_id)
      assert.equal(params.background, true)
      assert.equal(body.question_text, '请核对晚班排期')
      assert.equal(body.speech_job_id, 91)
      return ++askCount === 1
        ? progress('failed', { status: 'failed', error_code: 40904, error_message: '材料已更新' })
        : progress('calling_llm')
    }
    if (url.includes('/requests/')) {
      stages.push(view.stage)
      assert.deepEqual(delivered, [])
      return stages.length === 1
        ? progress('verifying')
        : progress('succeeded', { status: 'succeeded', answer_id: 31 })
    }
    assert.equal(url, '/v1/decisions/31')
    return answer
  }
  try {
    const { state } = await render('DecisionQuestion', {
      topicId: 1,
      count: 3,
      refresh: async () => {
        refreshes++
      },
      onAnswer: (a) => delivered.push(a)
    })
    view = state
    await state.attach({ target: { files: [new File(['pcm'], '巡检.wav')] } })
    assert.equal(state.question, '请问明天排期')
    state.question = '请核对晚班排期'
    await state.run()
    assert.ok(state.stale)
    assert.deepEqual(delivered, [])
    await state.run()
    assert.notEqual(ids[0], ids[1])
    assert.equal(refreshes, 1)
    assert.deepEqual(stages, ['模型分析中', '核对原文出处'])
    assert.deepEqual(delivered, [answer])
    assert.equal(state.job, undefined)
    assert.equal(state.question, '')
    assert.equal(state.dirty, false)
  } finally {
    delete globalThis.document
  }
})
test('分析中阻止第二次选录音；下一条问题和未提交的转写稿都受离开保护', async () => {
  const props = { topicId: 1, count: 3, refresh: async () => {} }
  const { html } = await render('DecisionQuestion', props, s => { s.busy = true })
  assert.match(html, /<button[^>]* disabled[^>]*>\s*按键录音提问/)
  const input = html.match(/<input\b[^>]*type="file"[^>]*>/u)?.[0]
  assert.match(input, /\bhidden\b/)
  assert.match(input, /\bdisabled\b/)
  const css = readFileSync(new URL('../src/styles/main.css', import.meta.url), 'utf8')
  assert.match(css, /input\[type="file"\]\[hidden\]\s*\{\s*display:\s*none/)
  const { state, router } = await render('DecisionQuestion', props)
  const dialogs = await vite.ssrLoadModule('/src/utils/decisions.ts')
  async function tryLeaving() {
    const leaving = router.push('/topics')
    await new Promise(resolve => setImmediate(resolve))
    assert.match(dialogs.decision.value?.title ?? '', /未保存/)
    dialogs.answer('cancel')
    await leaving
    assert.equal(router.currentRoute.value.fullPath, '/topics/1')
  }
  const gate = Promise.withResolvers()
  calls = []
  handle = ({ url }) => url.endsWith('/decisions') ? gate.promise : answer
  state.adoptAudio({ job_id: 57, raw_text: '今天的检修条件是什么？' }, '检修.wav')
  await tryLeaving()
  const running = state.run()
  await state.attach({ target: { files: [new File(['其他录音'], '其他.wav')] } })
  state.question = '明天是否需要备车？'
  state.clearAudio()
  await tryLeaving()
  gate.resolve(progress('succeeded', { status: 'succeeded', answer_id: 31 }))
  await running
  assert.deepEqual([state.question, state.job, state.dirty], ['明天是否需要备车？', undefined, true])
  assert.deepEqual(calls.map(c => c.url), ['/v1/topics/1/decisions', '/v1/decisions/31'])
  await tryLeaving()
  // 用户选择「保存后离开」再回来时，旧请求的结果不能删除另存的新草稿。
  await state.storeDraft()
  const stored = sessionStorage.getItem('topic-question:1')
  state.pending = JSON.parse(calls[0].data)
  handle = ({ url }) => url.includes('/requests/') ? progress('succeeded', { status: 'succeeded', answer_id: 31 }) : answer
  await state.run(true, JSON.stringify([state.pending.question_text, 57, '检修.wav']))
  assert.equal(sessionStorage.getItem('topic-question:1'), stored)
  assert.equal(state.question, '明天是否需要备车？')
  assert.equal(calls.filter(c => c.method === 'post').length, 1)
})
test('五段卡片分开事实、推断、建议与两侧出处，朗读能暂停、停止及从中文错误恢复', async () => {
  calls = []
  let fail = false,
    media
  handle = ({ data }) => {
    assert.equal(JSON.parse(data).decision_answer_id, 31)
    return fail
      ? {
          blob: new Blob([JSON.stringify({ code: 50203, message: 'WAV 文件头无效' })]),
          headers: { 'content-type': 'application/json' }
        }
      : { blob: new Blob(['声音']), headers: { 'content-type': 'audio/mpeg' } }
  }
  globalThis.Audio = class {
    constructor() {
      media = this
    }
    async play() {
      this.playing = true
    }
    pause() {
      this.playing = false
    }
    removeAttribute() {}
    load() {}
  }
  try {
    const { state, html } = await render('DecisionAnswer', { answer })
    for (const label of [
      '依据不足',
      '推断',
      '建议',
      '客观事实',
      '核心事实',
      '冲突点',
      '观点 A',
      '观点 B',
      '前置缺口',
      '支持依据',
      '撤去一条'
    ])
      assert.ok(html.includes(label), label)
    assert.equal(html.match(/查看出处 · 换班计划（第 2 版）/g).length, 4)
    const sufficient = await render('DecisionAnswer', { answer: { ...answer, judgment_status: 'sufficient' } })
    assert.match(sufficient.html, /<div class="badges"><span class="tag">依据充分<\/span><\/div>/)
    await state.speak()
    assert.ok(media.playing)
    await state.speak()
    assert.equal(state.reading, 'paused')
    await state.speak()
    state.stop()
    assert.equal(media.playing, false)
    assert.equal(calls.length, 1)
    fail = true
    await state.speak()
    assert.equal(state.error, '暂时无法播放语音，请重试')
    const { ApiError } = await vite.ssrLoadModule('/src/api/client.ts')
    const { topicError } = await vite.ssrLoadModule('/src/utils/topic.ts')
    assert.match(topicError(new ApiError(409, 40901, '版本冲突')), /材料.*最新版本/)
    assert.match(topicError(new ApiError(429, 42901, '超过流量阈值')), /使用人数较多/)
    assert.equal(state.reading, 'idle')
  } finally {
    delete globalThis.Audio
  }
})
function replaceForTest(t, target, name, value) {
  const old = Object.getOwnPropertyDescriptor(target, name)
  Object.defineProperty(target, name, { configurable: true, value })
  t.after(() => old ? Object.defineProperty(target, name, old) : Reflect.deleteProperty(target, name))
}

test('出处显示锁定版本的段落、页码或工作表；旧答案仅显示版本', async () => {
  const locations = ['第 3 段', '第 2 页 · 第 1 段', '工作表「夜班」· 第 4 行', '', undefined]
  for (const location of locations) {
    const { html } = await render('DecisionSources', { refs: [{ ...cite, location }], snapshot: [{ ...source, version: 1 }] })
    assert.ok(html.includes('查看出处 · 换班计划（第 1 版' + (location ? ' · ' + location : '') + '）'))
  }
})

test('问题录音使用标准 44 字节 WAV 头，按小端 PCM16 原样保留尾帧', async () => {
  const frames = [Uint8Array.of(0, 128, 255, 127).buffer, Uint8Array.of(1, 0).buffer]
  const file = questionWav(frames), bytes = Buffer.from(await file.arrayBuffer())
  assert.deepEqual([file.name, file.type, file.size], ['voice-question.wav', 'audio/wav', 50])
  assert.deepEqual([0, 8, 12, 36].map(i => bytes.toString('ascii', i, i + 4)), ['RIFF', 'WAVE', 'fmt ', 'data'])
  assert.deepEqual([4, 16, 24, 28, 40].map(i => bytes.readUInt32LE(i)), [42, 16, 16000, 32000, 6])
  assert.deepEqual([20, 22, 32, 34].map(i => bytes.readUInt16LE(i)), [1, 1, 2, 16])
  assert.deepEqual(Array.from(bytes.subarray(44)), [0, 128, 255, 127, 1, 0])
})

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

test('按键录音结束后先转写，保留转写期间的手填问题，分析只提交用户核对后的文字', async t => {
  const mic = questionMic(t), props = { topicId: 1, count: 3, refresh: async () => {} }
  calls = []; sessionStorage.clear()
  const { state, html } = await render('DecisionQuestion', props, async s => {
    s.question = '待核对的问题'
    await s.startRecording()
    mic.feed(48003)
    await s.run()
    await s.attach({ target: { files: [new File(['其他录音'], '其他.wav')] } })
  })
  assert.match(html, /正在录音 · 1 秒/)
  for (const title of ['开始分析', '上传音频提问']) assert.match(html, new RegExp('<button[^>]* disabled[^>]*>\\s*' + title))
  assert.ok(html.includes('结束录音并转文字') && html.includes('取消录音'))
  assert.equal(calls.length, 0)
  const ids = new Set()
  for (const edited of [false, true]) {
    if (edited) { await state.startRecording(); mic.feed(48003) }
    const gate = Promise.withResolvers()
    handle = async ({ url, data }) => {
      assert.equal(url, '/v1/topics/1/question-audio')
      const file = data.get('file')
      assert.deepEqual([file.name, file.size], ['voice-question.wav', 44 + 16001 * 2])
      ids.add(data.get('request_id'))
      return gate.promise
    }
    state.microphone.toggle()
    assert.ok(state.uploading && mic.tracks.at(-1).stopped && mic.contexts.at(-1).closed)
    if (edited) state.question = '保留我的新问题'
    gate.resolve({ job_id: 81, raw_text: '新机组是否就绪' })
    await new Promise(resolve => setImmediate(resolve))
    if (edited) {
      assert.equal(state.question, '保留我的新问题')
      state.adoptAudio(state.alternate.result, state.alternate.filename)
    }
    assert.deepEqual([state.question, state.job], ['新机组是否就绪', 81])
  }
  assert.equal(ids.size, 2)
  state.question = '新机组是否具备交接条件？'
  handle = ({ url, data }) => {
    if (url.endsWith('/decisions')) {
      assert.equal(JSON.parse(data).question_text, '新机组是否具备交接条件？')
      assert.equal(JSON.parse(data).speech_job_id, 81)
      return progress('succeeded', { status: 'succeeded', answer_id: 31 })
    }
    return answer
  }
  await state.run()
  assert.deepEqual(calls.map(c => c.url.split('/').at(-1)), ['question-audio', 'question-audio', 'decisions', '31'])
})

test('取消、空录音、过短录音和卸载均释放麦克风；拒绝授权提示当前端口并保留文字', async t => {
  const mic = questionMic(t)
  const component = (await vite.ssrLoadModule('/src/components/DecisionQuestion.vue')).default
  const app = createRenderer({ createComment: () => ({}), insert() {}, remove() {} })
    .createApp({ ...component, render: () => null }, { topicId: 1, count: 3, refresh: async () => {} })
  app.provide(ssrContextKey, {}); app.provide(key, ref(caps))
  sessionStorage.clear(); calls = []
  const state = app.mount({}).$.setupState
  state.question = '回退方案是否齐备？'
  for (const samples of [0, 1000, 48000]) {
    await state.startRecording()
    if (samples) mic.feed(samples)
    if (samples === 48000) state.cancelRecording()
    else { state.microphone.toggle(); assert.match(state.error, /录音太短/) }
    assert.ok(mic.tracks.at(-1).stopped && mic.contexts.at(-1).closed)
  }
  const device = navigator.mediaDevices.getUserMedia
  navigator.mediaDevices.getUserMedia = async () => { throw new Error('NotAllowedError') }
  await state.startRecording()
  assert.equal(state.error, '请在本机 http://localhost:5174 允许麦克风权限，或改用打字 / 上传音频提问。')
  assert.equal(state.uploadDisabled, false); assert.equal(state.question, '回退方案是否齐备？')
  state.caps = { ...caps, asr: { available: false } }
  const opened = mic.contexts.length
  await state.startRecording()
  assert.equal(mic.contexts.length, opened)
  state.caps = caps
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
  const { quietFrame } = await vite.ssrLoadModule('/src/utils/voiceAudio.ts')
  assert.equal(quietFrame(sent[0]), false)
  assert.equal(quietFrame(new ArrayBuffer(1280)), true)
})
test('实时语音按材料数开放连接，切换判停方式沿用固定栏宽，窄屏使用单栏', async t => {
  voiceSocket(t)
  for (const [count, mode] of [[undefined, 'server_vad'], [0, 'manual'], [2, 'smart_turn'], [3, 'manual'], [5, 'server_vad']]) {
    const { html, state } = await render('RealtimeVoice', { topicId: 1, count }, s => {
      s.mode = mode
    })
    const allowed = count >= 3
    assert.equal(/<button[^>]*disabled[^>]*>\s*连接实时语音/.test(html), !allowed)
    assert.equal(html.includes('添加至少 3 份材料即可开启实时语音分析。'), !allowed)
    assert.match(html, /class="form-grid voice-settings"/)
    assert.equal(html.includes('aria-label="静音时长"'), mode === 'server_vad')
    try {
      state.connect()
      assert.equal(state.connected, allowed)
    } finally {
      state.disconnect()
    }
  }
  const layout = readFileSync(new URL('../src/views/TopicWorkbenchView.vue', import.meta.url), 'utf8')
  assert.match(layout, /\.voice-settings\s*\{\s*grid-template-columns: repeat\(2, minmax\(0, 1fr\)\)/)
  assert.match(layout, /@media \(max-width: 640px\)\s*\{\s*\.form-grid\.voice-settings\s*\{ grid-template-columns: minmax\(0, 1fr\)/)
})
test('配置经服务端确认才启用采集，首帧锁定两项设置，重连后可重新配置', async t => {
  const { frames, packet } = voiceSocket(t)
  const tracks = [], nodes = [], commands = []
  replaceForTest(t, navigator, 'mediaDevices', { async getUserMedia() {
    const track = { stop() { this.stopped = true } }
    tracks.push(track)
    return { getTracks: () => [track], getAudioTracks: () => [track] }
  } })
  replaceForTest(t, globalThis, 'AudioContext', class {
    audioWorklet = { async addModule() {} }
    createMediaStreamSource() { return { connect() {}, disconnect() {} } }
    async resume() {}
    async close() {}
  })
  replaceForTest(t, globalThis, 'AudioWorkletNode', class {
    port = { postMessage: action => commands.push(action), close() { this.closed = true } }
    constructor() { nodes.push(this) }
    connect() {}
    disconnect() { this.disconnected = true }
  })
  const settle = () => new Promise(resolve => setImmediate(resolve))
  let view
  try {
    const { html } = await render('RealtimeVoice', { topicId: 1, count: 3 }, async s => {
      view = s
      s.connect()
      packet({ type: 'session.ready' })
      s.enableMic()
      assert.equal(frames.at(-1).mode, 'server_vad')
      assert.equal(tracks.length, 0)
      packet({ type: 'session.updated', mode: 'manual', silence_duration_ms: 1500 })
      await settle()
      assert.equal(s.mode, 'manual')
      assert.equal(s.silence, 1500)
      assert.equal(s.micReady, true)
      assert.deepEqual(commands, [])
      // 配置变更前从旧线程发出的消息，在新配置确认后也不能发送。
      const lateFrame = nodes[0].port.onmessage
      s.mode = 'server_vad'
      s.configure()
      packet({ type: 'session.updated', mode: 'server_vad', silence_duration_ms: 1200 })
      await settle()
      lateFrame({ data: new ArrayBuffer(1280) })
      assert.equal(s.audioStarted, false)
      assert.deepEqual(commands, ['start'])
      nodes[1].port.onmessage({ data: new ArrayBuffer(1280) })
      assert.equal(frames.at(-1).type, 'audio.append')
      assert.equal(s.audioStarted, true)
      s.configure()
      assert.equal(frames.at(-1).type, 'audio.append')
    })
    for (const label of ['轮次判断', '静音时长'])
      assert.match(html, new RegExp('aria-label="' + label + '"[^>]* disabled'))
    assert.match(html, /结束会话后重新连接/)
    assert.match(html, /<form class="voice-message"><label for="voice-text">在实时会话中打字<\/label><input id="voice-text"[^>]*><button type="submit" disabled>发送文字<\/button><\/form>/)
    view.disconnect()
    assert.ok(tracks.every(track => track.stopped && !track.onended))
    assert.ok(nodes.every(node => node.port.closed && !node.port.onmessage && node.disconnected))
    view.connect()
    packet({ type: 'session.ready' })
    assert.equal(frames.at(-1).type, 'session.configure')
    assert.equal(view.audioStarted, false)
  } finally {
    view?.disconnect()
  }
})
test('兼容采集仅在手动录音时输出，完成时冲出尾帧，断开后释放迟到的授权', async t => {
  const { useVoiceInput } = await vite.ssrLoadModule('/src/utils/voiceInput.ts')
  const output = [], track = { stop() { this.stopped = true } }
  let result = { getTracks: () => [track], getAudioTracks: () => [track] }
  replaceForTest(t, navigator, 'mediaDevices', { getUserMedia: () => Promise.resolve(result) })
  const node = { connect() {}, disconnect() { this.disconnected = true } }
  const context = { sampleRate: 48000, createScriptProcessor: () => node,
    createMediaStreamSource: () => ({ connect() {}, disconnect() {} }) }
  const input = useVoiceInput({ frame: pcm => { output.push(pcm.byteLength); return true },
    commit: () => output.push('commit'), unavailable: () => assert.fail('应能采集') })
  await input.open(context, 'manual')
  const block = { inputBuffer: { getChannelData: () => new Float32Array(2048).fill(0.5) } }
  node.onaudioprocess(block)
  assert.deepEqual(output, [])
  input.toggle()
  node.onaudioprocess(block)
  input.toggle()
  assert.deepEqual(output, [1280, 84, 'commit'])
  input.close()
  assert.ok(track.stopped && node.disconnected && !node.onaudioprocess)
  const permission = Promise.withResolvers()
  result = permission.promise
  const opening = input.open(context, 'server_vad')
  input.close()
  const late = { stop() { this.stopped = true } }
  permission.resolve({ getTracks: () => [late] })
  await opening
  assert.ok(late.stopped)
  assert.equal(input.micReady.value, false)
})
test('实时会话逐片播放，插话清空队列，旧研判只追加历史而不覆盖当前状态', async t => {
  let ctx
  const { frames, packet } = voiceSocket(t)
  const schedule = [], stops = [], answers = []
  globalThis.AudioContext = class {
    currentTime = 1
    destination = {}
    constructor() {
      ctx = this
    }
    async resume() {}
    async close() {}
    createBuffer(n, size, hz) {
      assert.equal(hz, 24000)
      return { duration: size / hz, getChannelData: () => new Float32Array(size) }
    }
    createBufferSource() {
      return {
        connect() {},
        disconnect() {},
        start(t) {
          schedule.push(t)
        },
        stop() {
          stops.push(1)
        }
      }
    }
  }
  const chunk = btoa('\0'.repeat(4800))
  try {
    const { state } = await render('RealtimeVoice', { topicId: 1, count: 3, onAnswer: (a) => answers.push(a) })
    state.connect()
    try {
      packet({ type: 'session.ready' })
      packet({ type: 'session.updated', mode: 'manual', silence_duration_ms: 800 })
      assert.match(state.micHint, /http:\/\/localhost:5174\b/)
      state.typed = '核对换班时间'
      state.sendText()
      assert.equal(frames.at(-1).type, 'text')
      assert.ok(state.connected && state.ready)
      assert.equal(state.captions.at(-1).text, '核对换班时间')
      assert.equal(frames.some(f => f.type === 'close'), false)
      for (const [i, cut] of ['input_audio_buffer.speech_started', 'button', 'interrupted'].entries()) {
        packet({ type: 'response.created', response_id: 'r' + i })
        const base = { response_id: 'r' + i, item_id: 'a' + i }
        packet({ ...base, type: 'response.audio_transcript.delta', delta: '核对换班' })
        packet({ ...base, type: 'response.audio.delta', delta: chunk })
        packet({ ...base, type: 'response.audio.delta', delta: chunk })
        assert.ok(schedule.at(-1) > schedule.at(-2))
        ctx.currentTime = schedule.at(-2) + 0.05
        state.tick()
        const pos = frames.at(-1)
        assert.equal(pos.type, 'playback')
        assert.ok(pos.played_ms >= 49 && pos.played_ms <= 50)
        if (cut === 'button') state.interrupt()
        else packet({ type: cut })
        assert.deepEqual(frames.at(-1), cut === 'interrupted' ? pos : { ...pos, type: 'interrupt' })
        const n = frames.length
        packet({ type: 'interrupted' })
        packet({ ...base, type: 'response.audio.delta', delta: chunk })
        assert.equal(frames.length, n)
        assert.equal(stops.length, (i + 1) * 2)
        assert.equal(schedule.length, (i + 1) * 2)
      }
      const last = { response_id: '完整播报', item_id: '最后一条' }
      packet({ ...last, type: 'response.created' })
      packet({ ...last, type: 'response.audio_transcript.delta', delta: '核对完成' })
      packet({ ...last, type: 'response.audio.delta', delta: chunk })
      packet({ ...last, type: 'response.done', status: 'completed' })
      assert.equal(frames.at(-1).played_text, '')
      ctx.currentTime = schedule.at(-1) + 1
      // 下一次打字在两次定时回执之间发生，此时设备已播完。
      state.typed = '下一个班次呢？'
      state.sendText()
      assert.deepEqual(frames.at(-2), { type: 'playback', item_id: '最后一条', played_text: '核对完成', played_ms: 100 })
      assert.equal(frames.at(-1).type, 'text')
      assert.equal(state.speaking, false)
      assert.equal(state.status, '正在倾听')
      const completed = frames.length
      state.tick()
      packet({ type: 'input_audio_buffer.speech_started' })
      assert.equal(frames.length, completed)
      packet({ type: 'response.created', response_id: '工具请求' })
      packet({ type: 'tool_call_started', call_id: '上一轮', request_id: '旧问题' })
      packet({ type: 'response.done', response_id: '工具请求', status: 'completed' })
      state.interrupt()
      assert.equal(state.status, '已打断')
      assert.equal(frames.at(-1).type, 'interrupt')
      packet({ type: 'tool_call_started', call_id: '本轮', request_id: '新问题' })
      const oldAnswer = { ...answer, request_id: '旧问题' }
      packet({ type: 'decision_answer_ready', call_id: '上一轮', answer: oldAnswer })
      assert.equal(state.status, '正在分析材料')
      packet({ type: 'response.created', response_id: '回答中' })
      packet({ type: 'response.audio.delta', response_id: '回答中', item_id: '语音', delta: chunk })
      packet({ type: 'decision_answer_ready', call_id: '上一轮', answer: oldAnswer })
      assert.equal(state.status, '语音播报中')
      const currentAnswer = { ...answer, id: 32, request_id: '新问题' }
      packet({ type: 'decision_answer_ready', call_id: '本轮', answer: currentAnswer })
      assert.equal(state.status, '语音播报中')
      assert.deepEqual(answers, [oldAnswer, oldAnswer, currentAnswer])
      packet({ type: 'response.done', response_id: '回答中', status: 'completed' })
      ctx.currentTime = schedule.at(-1) + 1
      state.tick()
      packet({ type: 'tool_call_started', call_id: '最后', request_id: '另一问题' })
      packet({ type: 'decision_answer_ready', call_id: '最后', answer: oldAnswer })
      assert.equal(state.status, '正在分析材料')
      packet({ type: 'decision_answer_ready', call_id: '最后', answer: { ...answer, request_id: '另一问题' } })
      assert.equal(state.status, '正在倾听')
    } finally {
      state.disconnect()
    }
  } finally {
    delete globalThis.AudioContext
  }
})
test('实时研判重试和新的播报会清除旧错误，迟到答案保留当前提示', async () => {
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
  state.receive(failed)
  assert.ok(state.error)
  state.receive({ type: 'response.created', response_id: '新回答' })
  assert.equal(state.error, '')
  const analyzing = await render('RealtimeVoice', { topicId: 1, count: 3 }, s => {
    s.connected = true
    s.receive({ type: 'tool_call_started', ...retry })
  })
  assert.match(analyzing.html, /role="progressbar" aria-label="正在分析材料"/)
  assert.equal(analyzing.state.connected, true)
})
test('跨模块和详情导航更新标签页标题，取消导航保留原标题，站点图标随页面内嵌', async () => {
  globalThis.document = { title: '', addEventListener() {}, removeEventListener() {} }
  globalThis.location = window.location
  window.history = { state: {}, length: 1, replaceState(s) { this.state = s }, pushState(s) { this.state = s } }
  try {
    const { router } = await vite.ssrLoadModule('/src/router/index.ts')
    // 本例运行实际路由与导航守卫，页面内容由各组件用例覆盖。
    for (const record of router.getRoutes()) {
      if (record.components) record.components.default = { render: () => null }
    }
    for (const [path, label] of [['/topics', '决策分析'], ['/meetings/5', '会议纪要'], ['/projects', '项目跟进'],
      ['/projects/8', '项目跟进'], ['/topics/1', '决策分析'], ['/meetings/new', '会议纪要']]) {
      await router.push(path)
      assert.equal(document.title, label + ' · 会议工作台')
    }
    const remove = router.beforeEach(() => false)
    await router.push('/topics')
    remove()
    assert.equal(document.title, '会议纪要 · 会议工作台')
    const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8')
    assert.match(html, /<title>会议工作台<\/title>/)
    assert.match(decodeURIComponent(html), /rel="icon" type="image\/svg\+xml" href="data:image\/svg\+xml,<svg/)
    router.options.history.destroy()
  } finally {
    delete globalThis.document
    delete globalThis.location
    delete window.history
  }
})

test('提问方式共享卡片并保留组件，发布结果后定位同卡内的分析记录', async () => {
  const { state, html } = await render('TopicWorkbenchView', {}, s => {
    s.topic = { id: 1, title: '配送交接' }
    s.loading = false
    s.showAnswer(answer)
    s.voice = { connected: true, status: '正在倾听' }
    s.mode = 'question'
  })
  assert.match(html, /向材料提问[\s\S]*文字 \/ 音频提问[\s\S]*实时语音对话[\s\S]*正在倾听/)
  assert.match(html, /<button[^>]*>结束语音<\/button>/)
  assert.match(html, /class="voice-body"[^>]*display:none/)
  assert.match(html, /analysis-records[^>]*>[\s\S]*查看分析[\s\S]*<article class="decision-result topic-flow"/)
  let scroll
  state.resultPanel = { scrollIntoView(options) { scroll = options } }
  state.showAnswer({ ...answer, id: 99 })
  await Promise.resolve()
  assert.equal(state.selected, 99)
  assert.deepEqual(scroll, { behavior: 'smooth', block: 'start' })
})

test('统一进度条使用分段实值，模型等待显示估算，核对及完成使用正式阶段', async () => {
  for (const [props, value] of [
    [{ stage: 'preparing' }, 6], [{ stage: 'calling_llm' }, 88], [{ stage: 'verifying' }, 94],
    [{ stage: 'succeeded' }, 100], [{ task: { status: 'running', progress_current: 2, progress_total: 5 } }, 40],
    [{ task: { status: 'queued', progress_current: 0, progress_total: 1 } }, 0],
  ]) {
    const { state, html } = await render('ProgressBar', { label: '整理交接记录', ...props }, s => { s.now = s.start + 180_000 })
    assert.equal(state.percent, value)
    assert.match(html, new RegExp('role="progressbar"[^>]*aria-valuenow="' + value + '"'))
    assert.match(html, /已耗时 180 秒/)
  }
})

test('会话存储拒绝访问时不抛错，损坏或过时草稿只清理自身', async t => {
  const { safeSessionGet, safeSessionSet, safeSessionRemove, safeSessionJson } = await import('../src/utils/storage.ts')
  const valid = value => Array.isArray(value)
  sessionStorage.clear()
  assert.ok(safeSessionSet('保留', '["夜班排期"]'))
  for (const raw of ['未写完的草稿', '{"旧格式":true}']) {
    safeSessionSet('问题', raw)
    assert.equal(safeSessionJson('问题', valid), null)
    assert.equal(safeSessionGet('问题'), null)
  }
  assert.deepEqual(safeSessionJson('保留', valid), ['夜班排期'])
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'sessionStorage')
  Object.defineProperty(globalThis, 'sessionStorage', { configurable: true, get() { throw new DOMException('禁止访问', 'SecurityError') } })
  t.after(() => Object.defineProperty(globalThis, 'sessionStorage', previous))
  assert.equal(safeSessionSet('问题', '草稿'), false)
  assert.equal(safeSessionJson('问题', valid), null)
  safeSessionRemove('问题')
  const { state } = await render('DecisionQuestion', { topicId: 1, count: 3, refresh: async () => {} })
  state.question = '尚未保存的文字'
  assert.equal(await state.storeDraft(), false)
  assert.equal(state.dirty, true)
})

test('实时连接发送失败保留文字及已存草稿，重连发送成功才追加字幕和清空草稿', async t => {
  const { frames, packet, socket } = voiceSocket(t)
  const { state, html } = await render('RealtimeVoice', { topicId: 1, count: 3 })
  assert.match(html, /role="log" aria-live="polite" aria-relevant="additions"/)
  for (const failure of ['已关闭', '发送异常']) {
    state.connect(); packet({ type: 'session.ready' })
    state.typed = '检查下一班安排'; state.savedText = '检查下一班'
    sessionStorage.setItem(state.textKey, state.savedText)
    if (failure === '已关闭') socket().readyState = 3
    else socket().send = () => { throw new Error('连接已断开') }
    state.sendText()
    assert.match(state.error, /输入内容已保留/)
    assert.deepEqual([state.typed, state.savedText, sessionStorage.getItem(state.textKey), state.ready, state.connected],
      ['检查下一班安排', '检查下一班', '检查下一班', false, false])
    assert.equal(state.captions.length, 0)
  }
  state.connect(); packet({ type: 'session.ready' }); state.sendText()
  assert.deepEqual(frames.at(-1), { type: 'text', text: '检查下一班安排' })
  assert.equal(state.captions.at(-1).text, '检查下一班安排')
  assert.deepEqual([state.typed, state.savedText, sessionStorage.getItem(state.textKey)], ['', '', null])
  state.typed = '还有哪些设备需要交接？'
  socket().onclose()
  assert.equal(state.ready, false)
  assert.match(state.error, /输入内容已保留/)
})

test('断线后输入框仍可编辑，重连后发送的是修改过的草稿', async t => {
  const { frames, packet, socket } = voiceSocket(t)
  const { html, state } = await render('RealtimeVoice', { topicId: 1, count: 3 }, s => {
    t.after(() => s.disconnect())
    s.connect()
    packet({ type: 'session.ready' })
    s.typed = '夜班由谁交接？'
    socket().readyState = 3
    s.sendText()
  })
  assert.match(html, /<input id="voice-text" value="夜班由谁交接？"><button type="submit" disabled>发送文字<\/button>/)
  assert.match(html, /实时连接已断开，输入内容已保留，请重连后再发送/)
  assert.equal(state.captions.length, 0)

  state.typed = '夜班设备由谁交接？'
  state.connect()
  packet({ type: 'session.ready' })
  state.sendText()
  assert.deepEqual(frames.filter(f => f.type === 'text'), [{ type: 'text', text: '夜班设备由谁交接？' }])
  assert.deepEqual(state.captions.map(c => c.text), ['夜班设备由谁交接？'])
  assert.equal(state.typed, '')
})
