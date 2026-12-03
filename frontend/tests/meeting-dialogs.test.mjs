import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'
import axios from 'axios'
import { createSSRApp, h, ref } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { globSync, readFileSync } from 'node:fs'
import { renderToString } from 'vue/server-renderer'
import { createServer } from 'vite'

// 用实际 Vue 组件验证渲染和提交，仅替换 HTTP 传输。中间件模式不监听端口。
let vite, limitsKey, respond
const originalAdapter = axios.defaults.adapter
const limits = { t1_max_chars: 100, max_doc_upload_mb: 1, audio_formats: ['mp3'], max_audio_upload_mb: 1, max_audio_duration_seconds: 60 }
before(async () => {
  axios.defaults.adapter = async config => ({ config, status: 200, headers: {}, data: respond(config) })
  vite = await createServer({ envDir: false, ssr: { noExternal: ['element-plus'] }, server: { middlewareMode: true, watch: null, hmr: false, ws: false } })
  limitsKey = (await vite.ssrLoadModule('/src/utils/transcript.ts')).limitsKey
})
after(async () => { axios.defaults.adapter = originalAdapter; await vite.close() })

async function render(name, prepare, props = {}, path = '/test/2') {
  const view = name.endsWith('View')
  const { default: component } = await vite.ssrLoadModule('/src/' + (view ? 'views/' : 'components/') + name + '.vue')
  const app = createSSRApp({ render: () => view ? h(RouterView) : h(component, props) })
  if (view) {
    const { ID_INJECTION_KEY, ZINDEX_INJECTION_KEY } = await vite.ssrLoadModule('element-plus')
    app.provide(ID_INJECTION_KEY, { prefix: 1, current: 0 })
    app.provide(ZINDEX_INJECTION_KEY, { current: 0 })
  }
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:section/:id?', component }] })
  app.use(router)
  await router.push(path)
  app.provide(limitsKey, ref(limits))
  const checks = []
  app.mixin({ serverPrefetch() {
    const check = Promise.resolve().then(() => prepare(this.$.type.__name, this.$.setupState))
    checks.push(check)
    return check
  } })
  const context = {}
  if (view) globalThis.window = { clearTimeout, addEventListener() {}, removeEventListener() {} }
  try {
    const html = await renderToString(app, context)
    await Promise.all(checks)
    return html + (context.teleports?.body ?? '')
  } finally { if (view) delete globalThis.window }
}

test('建会只有一组原文来源，选择非法文档或录音再提交只显示一个上传错误', async () => {
  globalThis.window = { clearTimeout }
  try {
    for (const mode of ['file', 'audio']) {
      const file = new File(['演示内容'], '选错.pptx')
      let meeting
      const html = await render('MeetingDialog', async (name, state) => {
        if (name === 'MeetingDialog') {
          meeting = state
          state.source.mode = mode
          Object.assign(state, { title: '筹备会', date: '2026-12-01', hour: '09:00' })
        }
        if (mode === 'file' && name === 'TranscriptInput') {
          await state.selectFile({ target: { files: [file] } })
          assert.equal(await meeting.submit('open'), false)
        }
        if (mode === 'audio' && name === 'AudioFileInput') {
          await state.select({ target: { files: [file] } })
          assert.equal(await meeting.submit('open'), false)
        }
      })
      assert.equal(html.match(/class="switcher"/g)?.length, 1)
      for (const label of ['粘贴文本', '上传文档', '上传录音', '提取信息', '仅创建会议', '创建并生成纪要']) assert.ok(html.includes(label))
      assert.equal(html.match(/role="alert"/g)?.length, 1)
      assert.match(html, mode === 'file' ? /请选择 .txt 或 .docx 文件/ : /请选择受支持的录音格式/)
    }
  } finally { delete globalThis.window }
})

test('草稿录音自动转写，失败按任务重试，提交多次替换姓名后的最终编辑稿', async () => {
  globalThis.window = { clearTimeout }
  const calls = [], text = '说话人 1：明天开会。\nSpeaker 2: 收到。'
  const job = { id: 17, meeting_id: null, raw_text: text, speaker_map_json: {}, raw_segments_json: [
    { speaker: '说话人 1', start_ms: 0, end_ms: 3000, text: '明天开会。' }, { speaker: 'Speaker 2', start_ms: 3000, end_ms: 5500, text: '收到。' }] }
  let draft
  respond = ({ url, data }) => {
    calls.push(url)
    if (url === '/v1/speech/transcribe') {
      assert.equal(data.get('file').name, '现场.mp3')
      assert.equal(data.get('duration_seconds'), '9')
      return { code: 50202, message: '转写失败', data: { job_id: 17 } }
    }
    if (url === '/v1/speech/jobs/17') return { code: 0, data: { ...job, status: 'failed' } }
    if (url === '/v1/speech/jobs/17:transcribe') return { code: 0, data: { ...job, status: 'pending_review' } }
    const body = JSON.parse(data)
    if (url.endsWith('/extract-metadata')) {
      assert.deepEqual(body, { raw_text: draft.raw_text })
      return { code: 0, data: { title: '筹备会', meeting_date: '2026-12-01', meeting_hour: '15:30', participants: ['李明'] } }
    }
    assert.equal(url, '/v1/meetings')
    assert.deepEqual(body, { ...draft, title: '筹备会', meeting_date: '2026-12-01', meeting_hour: '15:30', participants: ['李明'] })
    return { code: 0, data: { id: 3 } }
  }
  try {
    const html = await render('AudioProofreadPanel', async (name, state) => {
      if (name !== 'AudioProofreadPanel') return
      await state.select(new File(['声音'], '现场.mp3'), 9)
      assert.equal(state.job.status, 'failed')
      await state.transcribe()
      state.addSpeaker()
      assert.equal(state.names['说话人 3'], '')
      state.removeSpeaker('说话人 3')
      assert.ok(!Object.hasOwn(state.names, '说话人 3'))
      state.names['Speaker 2'] = '张三'
      state.replaceNames()
      assert.match(state.finalText, /张三: 收到/)
      state.names['Speaker 2'] = ''
      state.replaceNames()
      assert.match(state.finalText, /Speaker 2: 收到/)
      state.names['Speaker 2'] = '李明'
      state.replaceNames()
      state.finalText = state.finalText.replace('明天', '周三')
      draft = state.draftProof()
      assert.deepEqual(draft, { speech_job_id: 17, speaker_map: { 'Speaker 2': '李明' },
        uncertain_segments: [], raw_text: '说话人 1：周三开会。\n李明: 收到。' })
    })
    assert.match(html, /<audio[^>]*controls[^>]*src="\/api\/v1\/speech\/jobs\/17\/audio"/)
    assert.match(html, /逐段核听（2）/)
    assert.match(html, /▶ 00:03/)
    assert.match(html, /<details class="proof-section"><summary[^>]*>替换说话人/)
    assert.ok(html.includes('＋ 添加说话人') && html.includes('替换到原文'))
    assert.doesNotMatch(html, /存疑段落|听不清|自定义说话人标签|<span>会议原文<\/span>/)
    await render('MeetingDialog', async (name, state) => {
      if (name !== 'MeetingDialog') return
      state.source.mode = 'audio'
      state.audioPanel = { ready: true, draftProof: () => draft }
      await state.extract()
      assert.equal(await state.submit('generate'), true)
    })
    assert.deepEqual(calls, ['/v1/speech/transcribe', '/v1/speech/jobs/17', '/v1/speech/jobs/17:transcribe',
      '/v1/meetings/extract-metadata', '/v1/meetings'])
  } finally { delete globalThis.window }
})


test('上传 Word 后展示完整原文，编辑后提取信息和建会均使用校对结果', async () => {
  const original = '主题：物资筹备\n李明：周三盘点。', edited = original.replace('周三', '周五')
  const calls = []
  respond = ({ url, data }) => {
    calls.push(url)
    if (url.endsWith('/parse-document')) {
      assert.equal(data.get('file').name, '会议.docx')
      return { code: 0, data: { raw_text: original, char_count: original.length, filename: '会议.docx' } }
    }
    assert.equal(JSON.parse(data).raw_text, edited)
    if (url.endsWith('/extract-metadata')) return { code: 0, data: { title: '物资筹备', participants: [], meeting_date: '2026-12-01', meeting_hour: '09:00' } }
    return { code: 0, data: { id: 4 } }
  }
  let meeting
  const html = await render('MeetingDialog', async (name, state) => {
    if (name === 'MeetingDialog') { meeting = state; state.source.mode = 'file' }
    if (name !== 'TranscriptInput') return
    await state.selectFile({ target: { files: [new File(['文档'], '会议.docx')] } })
    assert.equal(state.text, original)
    state.text = edited
    await meeting.extract()
    assert.equal(await meeting.submit('open'), true)
  })
  assert.ok(html.includes(edited + '</textarea>'))
  assert.deepEqual(calls, ['/v1/meetings/parse-document', '/v1/meetings/extract-metadata', '/v1/meetings'])
})

test('归属弹窗创建项目后自动选中，目标列表按项目缓存，其他事项不随之入账', async () => {
  const rows = [1, 2].map(id => ({ minutes_item_id: id, item_type: id === 2 ? 'action_item' : 'conclusion', content: '事项' + id,
    item_status: 'in_progress', owner: '李明', owner_status: 'explicit', due_date_status: 'tbd', source_refs: [] }))
  const allocations = { minutes_revision: 2, allocation_revision: 1, allocations: rows }
  const project = { id: 8, name: '物资借还', description: '社团物资' }, calls = []
  respond = ({ url, method, data }) => {
    calls.push(method + ' ' + url)
    if (url.endsWith('/allocations')) return { code: 0, data: allocations }
    if (method === 'post') { assert.equal(JSON.parse(data).name, project.name); return { code: 0, data: project } }
    return { code: 0, data: [] }
  }
  let panel
  const html = await render('AllocationPanel', async (name, state) => {
    if (name === 'AllocationPanel') {
      panel = state
      await state.load()
      state.changeDecision(rows[0], 'assign_new')
      assert.equal(state.creating.minutes_item_id, 1)
      assert.equal(state.choices[1].decision, 'unassign')
    } else if (name === 'ProjectEditDialog') {
      state.name = project.name; state.description = project.description; await state.save()
    }
  }, { meetingId: 2 })
  assert.match(html, /事项2[\s\S]*负责人<\/dt><dd>李明[\s\S]*截止时间<\/dt><dd>待确认[\s\S]*任务状态<\/dt><dd>进行中/)
  assert.deepEqual(panel.changed, [1])
  assert.equal(panel.creating, undefined)
  assert.equal(panel.choices[1].projectId, 8)
  await panel.selectProject(rows[1], 8)
  assert.equal(calls.filter(c => c.endsWith('/tasks')).length, 1)
  assert.equal(calls.filter(c => c.endsWith('/conclusions')).length, 1)
  assert.ok(!calls.some(c => c.includes(':confirm')))
})

test('下拉面板在窗口底部仍向下定位，滚动后同步坐标，键盘跳过禁用选项', async () => {
  const rect = { left: 12, bottom: 360, width: 182 }, changes = []
  globalThis.window = { innerHeight: 400 }
  try {
    const html = await render('AppSelect', async (name, state) => {
      if (name !== 'AppSelect') return
      state.trigger = { focus() {}, getBoundingClientRect: () => rect, closest: () => null, matches: () => false, contains: () => false }
      const key = value => state.keydown({ key: value, preventDefault() {}, stopPropagation() {} })
      await state.expand()
      assert.deepEqual(state.position, { top: '364px', left: '12px', minWidth: '182px', width: '182px', maxHeight: '32px' })
      rect.bottom = 100
      state.place()
      assert.equal(state.position.top, '104px')
      assert.equal(state.position.maxHeight, '240px')
      state.choose(0)
      assert.equal(state.open, true)
      assert.equal(state.active, 1)
      key('ArrowDown'); assert.equal(state.active, 3)
      key('ArrowUp'); assert.equal(state.active, 1)
      key('Enter'); assert.equal(state.open, false)
      assert.deepEqual(changes, [12])
      await state.expand()
      key('Escape'); assert.equal(state.open, false)
      await state.expand()
      state.outside({ target: {} }); assert.equal(state.open, false)
      await state.expand()
    }, { label: '目标项目', modelValue: undefined, options: [{ value: undefined, label: '请选择项目', disabled: true },
      { value: 12, label: '活动' }, { value: 13, label: '旧项目', disabled: true }, { value: 14, label: '物资' }],
      'onUpdate:modelValue': value => changes.push(value) })
    assert.match(html, /role="combobox"[^>]*aria-expanded="true"/)
    assert.match(html, /role="listbox"/)
    assert.equal(html.match(/role="option"/g).length, 4)
    assert.match(html, /aria-disabled="true"[^>]*>请选择项目/)
  } finally { delete globalThis.window }
})

test('逐段核听播到句末暂停一次，手动拖动或使用总播放器续播可跨过句末', async () => {
  const turn = { start_ms: 3000, end_ms: 5500 }, audio = {
    currentTime: 0, paused: true, pauses: 0,
    async play() { this.paused = false },
    pause() { this.paused = true; this.pauses++ },
  }
  await render('AudioProofreadPanel', async (name, state) => {
    if (name !== 'AudioProofreadPanel') return
    state.player = audio
    await state.playAt(turn)
    assert.equal(audio.currentTime, 3)
    state.seeking(); state.playing()
    audio.currentTime = 5.49
    state.timeupdate(); assert.equal(audio.pauses, 0)
    audio.currentTime = 5.5
    state.timeupdate(); state.timeupdate(); assert.equal(audio.pauses, 1)
    await state.playAt(turn)
    state.playing(); state.seeking()
    audio.currentTime = 8
    state.seeking(); state.timeupdate(); assert.equal(audio.pauses, 1)
    await state.playAt(turn)
    audio.pause(); state.clearSegment()
    await audio.play(); state.playing()
    audio.currentTime = 9
    state.timeupdate(); assert.equal(audio.pauses, 2)
  })
})

test('匿名稿重新提取会清除上次自动填入的参会人，并保留手填名单', async () => {
  let participants = ['陈晨']
  respond = () => ({ code: 0, data: { participants } })
  await render('MeetingDialog', async (name, state) => {
    if (name !== 'MeetingDialog') return
    state.source.text = '陈晨：联系周敏。'
    await state.extract()
    assert.equal(state.participants, '陈晨')
    state.source.text = '说话人 1：联系周敏。'
    participants = []
    await state.extract()
    assert.equal(state.participants, '')
    state.participants = '王悦'
    await state.extract()
    assert.equal(state.participants, '王悦')
  })
})

const originalDoc = { id: 5, meeting_id: 2, version: 1, raw_text: '旧原文', normalized_text: '旧原文',
  char_count: 3, segments: [], created_at: '2026-12-03T09:00:00Z' }
const textMeeting = { id: 2, title: '例会', participants: [], meeting_date: '2026-12-03', meeting_hour: '09:00',
  has_active_document: true, latest_speech_job_status: null }

test('编辑原文复用建会录音校对，转写就绪后可保存，切换与关闭保护草稿', async () => {
  const { decision, answer } = await vite.ssrLoadModule('/src/utils/decisions.ts')
  let view, input, proof
  const urls = []
  respond = ({ url, data }) => {
    urls.push(url)
    assert.equal(url, '/v1/speech/transcribe')
    assert.equal(data.get('file').name, '现场.mp3')
    return { code: 0, data: { id: 17, meeting_id: null, status: 'pending_review', raw_text: '说话人 1：开会。',
      speaker_map_json: {}, raw_segments_json: [{ speaker: '说话人 1', text: '开会。', start_ms: 0, end_ms: 2000 }] } }
  }
  const html = await render('MeetingWorkbenchView', async (name, state) => {
    if (name === 'MeetingWorkbenchView') {
      view = state
      state.meeting = { ...textMeeting }; state.latest = originalDoc; state.loading = false
      state.editDocument()
      await state.switchDocMode('audio')
      assert.equal(state.canSaveDocument, false)
    }
    if (name === 'TranscriptInput') input = state
    if (name === 'AudioProofreadPanel') {
      // SSR 不挂载模板 ref，显式连接组件与工作台使用的同一组公开方法。
      view.docAudio = { get ready() { return state.ready }, get hasFile() { return !!state.file },
        get busy() { return state.processing }, draftProof: state.draftProof }
      await state.select(new File(['声音'], '现场.mp3'), 2)
      assert.equal(view.canSaveDocument, true)
      state.names['说话人 1'] = '李航'
      state.replaceNames()
      proof = state.draftProof()
      assert.equal(proof.raw_text, '李航：开会。')
      const switchFile = input.switchMode('file')
      assert.match(decision.value.message, /未保存/)
      answer('cancel'); await switchFile
      assert.equal(view.docSource.mode, 'audio')
      const close = view.closeDocument()
      answer('cancel'); await close
      assert.equal(view.docEditor, true)
      assert.deepEqual(view.docAudio.draftProof(), proof)
      const switchText = input.switchMode('text')
      answer('accept'); await switchText
      assert.equal(view.docSource.mode, 'text')
      assert.equal(view.docSource.text, originalDoc.raw_text)
      assert.equal(view.docDirty, false)
    }
  })
  assert.deepEqual(urls, ['/v1/speech/transcribe'])
  assert.match(html, /<dialog[^>]*class="[^"]*\bwide\b[^"]*"/)
  for (const label of ['粘贴文本', '上传文档', '上传录音', '保存新版原文', '逐段核听（1）', '替换到原文']) assert.ok(html.includes(label), label)
  assert.match(html, /<audio[^>]*controls/)
  assert.doesNotMatch(html, /存疑段落|查看\/重校原录音/)
})

test('编辑原文认领同一录音，覆盖取消保留草稿，确认后刷新纪要和原录音入口', async () => {
  const { decision, answer } = await vite.ssrLoadModule('/src/utils/decisions.ts')
  const source = { raw_text: '陈晨：会议改到周五。', speech_job_id: 17, speaker_map: { '说话人 1': '陈晨' }, uncertain_segments: [] }
  const doc = { ...originalDoc, id: 6, version: 2, raw_text: source.raw_text, normalized_text: source.raw_text }
  const saved = { status: 'saved', id: 3, document_id: 5, revision_no: 1, summary: '原摘要', summary_source_refs: [],
    conclusions: [], pending_items: [], action_items: [], needs_regenerate: true }
  const bodies = [], reads = []
  respond = ({ url, data }) => {
    if (url.endsWith('/documents')) {
      bodies.push(JSON.parse(data))
      return bodies.at(-1).confirm_overwrite ? { code: 0, data: doc } : { code: 40908, message: '已有保存的纪要，请确认修改原文' }
    }
    reads.push(url)
    if (url.endsWith('/minutes')) return { code: 0, data: saved }
    if (url.endsWith('/document')) return { code: 0, data: doc }
    assert.equal(url, '/v1/meetings/2')
    return { code: 0, data: { ...textMeeting, latest_speech_job_status: 'confirmed' } }
  }
  const html = await render('MeetingWorkbenchView', async (name, state) => {
    if (name !== 'MeetingWorkbenchView') return
    state.loading = false; state.meeting = { ...textMeeting }; state.latest = originalDoc
    state.editDocument(); await state.switchDocMode('audio')
    state.docAudio = { ready: true, hasFile: true, draftProof: () => source }
    assert.equal(await state.saveDocument(), false)
    assert.equal(state.requireConfirm, true)
    const cancel = state.saveDocument()
    assert.match(decision.value.message, /待重新生成/)
    answer('cancel'); assert.equal(await cancel, false)
    assert.equal(state.docEditor, true)
    assert.equal(state.latest.id, 5)
    assert.equal(bodies.length, 1)
    const confirm = state.saveDocument()
    answer('accept'); assert.equal(await confirm, true)
    assert.equal(state.docEditor, false)
    assert.equal(state.latest.id, 6)
    assert.equal(state.minutes.document_id, 5)
  })
  assert.deepEqual(bodies, [false, true].map(confirm_overwrite => ({ ...source, confirm_overwrite })))
  assert.deepEqual(reads.sort(), ['/v1/meetings/2', '/v1/meetings/2/document', '/v1/meetings/2/minutes'])
  assert.match(html, /查看\/重校原录音/)
  assert.match(html, /原文已改，待重新生成/)
})

test('会议工作台三个页签平级，项目进度始终提供查看项目菜单', async () => {
  for (const tab of ['projects', 'progress']) {
    const html = await render('MeetingWorkbenchView', (name, state) => {
      if (name !== 'MeetingWorkbenchView') return
      state.loading = false
      state.meeting = { title: '例会', participants: [], meeting_date: '2026-12-03', meeting_hour: '09:00' }
      state.minutes = { status: 'saved', revision_no: 1, document_id: 2, action_items: [] }
    }, {}, '/meetings/2?tab=' + tab)
    const tabs = html.match(/<div class="work-tabs meeting-tabs"[^>]*>(.*?)<\/div>/s)[1]
    assert.deepEqual([...tabs.matchAll(/<button[^>]*>([^<]+)<\/button>/g)].map(m => m[1]), ['会议纪要', '事项归属', '项目进度'])
    assert.equal(html.includes('AI 识别归属建议'), tab === 'projects')
    assert.equal(html.includes('aria-label="查看项目"') && html.includes('前往事项归属'), tab === 'progress')
  }
})

test('项目卡片与详情均显示创建和最后修改时间，编辑入口统一为编辑项目', async () => {
  const project = { id: 2, name: '物资', meetings: [], state_revision: 0, created_at: '2026-12-01T09:05:00', updated_at: '2026-12-03T10:06:00' }
  for (const view of ['ProjectsView', 'ProjectDetailView']) {
    const html = await render(view, (name, state) => {
      if (name !== view) return
      state.loading = false
      if (view === 'ProjectsView') state.projects = [project]
      else state.project = project
    })
    assert.match(html, /创建时间 · 2026-12-01 09:05/)
    assert.match(html, /最后修改时间 · 2026-12-03 10:06/)
    assert.match(html, /<button[^>]*>编辑项目<\/button>/)
    assert.doesNotMatch(html, /项目版本/)
  }
})

test('归属网格保持两列，逐段核听与下拉面板独立滚动', () => {
  const css = readFileSync(new URL('../src/styles/main.css', import.meta.url), 'utf8')
  assert.match(css, /\.allocation-fields\s*\{\s*grid-template-columns: repeat\(2, minmax\(0, 1fr\)\)/)
  assert.doesNotMatch(css, /\.allocation-fields\s*\{\s*grid-template-columns: minmax\(0, 1fr\)/)
  for (const cls of ['proof-turns', 'select-list']) {
    const rule = css.match(new RegExp('\\.' + cls + '\\s*\\{([^}]+)'))[1]
    assert.match(rule, /max-height: 240px/)
    assert.match(rule, /overflow-y: auto/)
  }
})

test('建会录音栏目按校对顺序显示，独立重校保留原文标签与已有未改稿的历史标记', async () => {
  globalThis.window = { clearTimeout }
  const raw = '说话人 1：欢迎。'
  const job = { id: 7, status: 'confirmed', raw_text: raw, final_text: raw, confirmed_document_id: 5,
    raw_segments_json: [{ speaker: '说话人 1', start_ms: 0, end_ms: 1200, text: '欢迎。' }], speaker_map_json: {} }
  try {
    const html = await render('MeetingDialog', (name, state) => {
      if (name === 'MeetingDialog') state.source.mode = 'audio'
      if (name === 'AudioProofreadPanel') state.sync({ ...job, status: 'pending_review', confirmed_document_id: null })
    })
    const items = ['会议主题 <b', '会议时间 <b', '参会人</span>', '会议原文 <b', '选择会议录音', '<audio', '逐段核听（1）', '替换说话人</summary>', '<textarea']
    let previous = -1
    for (const item of items) {
      const offset = html.indexOf(item)
      assert.ok(offset > previous, item)
      previous = offset
    }
    assert.equal((html.match(/class="meeting-field-title">会议原文/g) ?? []).length, 1)
    const proof = await render('AudioProofreadPanel', (name, state) => {
      if (name !== 'AudioProofreadPanel') return
      state.sync(job, { id: 5, segments: [{ segment_index: 0, uncertain: true }] })
      state.loading = false
      assert.deepEqual(state.proof().uncertain_segments, [0])
    }, { meetingId: 3 })
    assert.match(proof, /<span>会议原文<\/span>/)
    assert.doesNotMatch(proof, /听不清|存疑段落|自定义说话人/)
  } finally { delete globalThis.window }
})

test('模态框中的下拉面板保持可交互，重选全部项目可恢复空筛选值', async () => {
  let menuShown = false
  const choices = []
  globalThis.window = { innerHeight: 700 }
  try {
    await render('AppSelect', async (name, state) => {
      if (name !== 'AppSelect') return
      state.trigger = { focus() {}, closest: () => ({}), matches: () => false, getBoundingClientRect: () => ({ bottom: 200, left: 40, width: 120 }) }
      state.panel = { children: [], showPopover() { menuShown = true } }
      await state.expand()
      assert.ok(menuShown && state.inDialog)
      state.choose(0)
    }, { label: '筛选项目', modelValue: 2, options: [{ value: undefined, label: '全部项目' }, { value: 2, label: '活动' }],
      'onUpdate:modelValue': value => choices.push(value) })
    assert.deepEqual(choices, [undefined])
  } finally { delete globalThis.window }
})

test('所有 Vue 页面和组件统一使用自定义下拉框', () => {
  const root = new URL('../src/', import.meta.url)
  for (const file of globSync('**/*.vue', { cwd: root })) {
    assert.doesNotMatch(readFileSync(new URL(file, root), 'utf8'), /<select\b/i, file)
  }
})

const event = {
  id: 1, action: 'update_task', source_kind: 'meeting', created_at: '2026-12-03T01:34:00+00:00', target_type: 'task',
  target_id: 5, target_code: 'T-005', target_title: '制作海报', meeting_id: 2, meeting_title: '宣传会', meeting_datetime: '2026-12-03T09:33',
  source_item_type: 'conclusion', source_refs: [{ meeting_id: 6, document_id: 12, segment_index: 3, char_start: 5, char_end: 8, quote: '已发布' }],
  before_snapshot: { status: 'in_progress', owner: '李明' }, after_snapshot: { status: 'done', owner: '陈晨' }, affected_items: [], active: true,
}
test('会议进度只读，单项目默认选中，多项目切换重新读取，结论推进保留跨会出处', async () => {
  const ids = []
  respond = ({ url, method, params }) => {
    assert.equal(url, '/v1/meetings/2/project-progress'); assert.equal(method, 'get')
    ids.push(params.project_id)
    return { code: 0, data: { linked_projects: [{ id: 7, name: '宣传' }, { id: 8, name: '物资' }], selected_project_id: params.project_id ?? 7,
      before_meeting: { prior_meetings: [], tasks: [], conclusions: [] },
      current_meeting_changes: { project_created_in_meeting: true, meeting_linked: true, conclusion_changes: [], task_changes: [event] } } }
  }
  const html = await render('ProjectProgressPanel', async (name, state) => {
    if (name !== 'ProjectProgressPanel') return
    await state.load()
    assert.equal(state.selected, 7)
    await state.load(8)
    assert.equal(state.selected, 8)
  }, { meetingId: 2 })
  assert.deepEqual(ids, [undefined, 8])
  for (const label of ['查看项目', '截止本次会议前，该项目暂无更早的会议进展', '本场会议新建了该项目', '由结论推进', '进行中', '已完成', '李明', '陈晨']) assert.ok(html.includes(label), label)
  assert.match(html, /href="\/meetings\/6\?doc=12&amp;seg=3&amp;start=5&amp;end=8"/)
})
test('移除或删除关联会议时嵌套展示每条撤回结果，已删会议保留原名', async () => {
  for (const action of ['remove_meeting', 'delete_meeting']) {
    const e = { ...event, action, source_kind: 'manual', meeting_deleted: true, source_refs: [], target_type: 'meeting', active: false,
      affected_items: [{ entity_type: 'task', id: 1, code: 'T-001', title: '联系场地', disposition: 'deleted' },
        { entity_type: 'conclusion', id: 1, code: 'C-001', title: '活动地点', disposition: 'reverted' }] }
    const html = await render('ProjectEvents', () => {}, { events: [e] })
    assert.match(html, /<ul class="affected-items"[^>]*>[\s\S]*任务 T-001 · 联系场地[\s\S]*已删除[\s\S]*结论 C-001 · 活动地点[\s\S]*已回滚[\s\S]*<\/ul>/)
    assert.match(html, /来源会议已删除（宣传会）/); assert.doesNotMatch(html, /href="\/meetings\/2"/)
    assert.match(html, /已撤回/); assert.match(html, /项目内修改/)
  }
})
test('任务和结论维护按条目地址提交修改字段，手工新增的任务默认未开始', async () => {
  const calls = []
  respond = ({ url, method, data }) => { calls.push([url, method, JSON.parse(data)]); return { code: 0, data: {} } }
  for (const [kind, item] of [['task', undefined], ['task', { id: 4, title: '任务', status: 'in_progress', owner: '张三' }],
    ['conclusion', undefined], ['conclusion', { id: 6, content: '旧结论', note: '原说明' }]]) {
    await render('ProjectItemDialog', async (name, state) => {
      if (name !== 'ProjectItemDialog') return
      if (kind === 'task') { if (item) state.fields.status = 'done'; else state.fields.title = '联系场地' }
      else if (item) state.fields.note = ''
      else state.fields.content = '安排线下活动'
      await state.save()
    }, { projectId: 9, kind, item })
  }
  assert.deepEqual(calls, [
    ['/v1/projects/9/tasks', 'post', { title: '联系场地', status: 'todo' }],
    ['/v1/projects/9/tasks/4', 'patch', { status: 'done' }],
    ['/v1/projects/9/conclusions', 'post', { content: '安排线下活动' }],
    ['/v1/projects/9/conclusions/6', 'patch', { note: null }],
  ])
})
test('会议信息编辑可按小时再选分钟，也可提交手输时分', async () => {
  const changes = []
  await render('DateTimeHourPicker', (name, state) => {
    if (name !== 'DateTimeHourPicker') return
    state.dateText = '2026-12-01'; state.hourText = ''; state.tab = 'hour'
    state.pickTime('23'); assert.equal(state.tab, 'minute')
    state.pickTime('34'); state.confirm()
    state.hourText = '09:07'; state.confirm()
  }, { date: '2026-12-01', hour: '00:00', 'onUpdate:hour': v => changes.push(v) })
  assert.deepEqual(changes, ['23:34', '09:07'])
})

test('AI 同组建议可调整项目说明及条目，提交失败保留草稿，重试复用相同请求', async () => {
  const rows = [1, 2].map(id => ({ minutes_item_id: id, item_type: 'conclusion', item_status: 'open', content: '会议结论' + id, source_refs: [],
    applied_project_id: null, target_action: null, applied_payload: null }))
  const suggestion = { draft_key: 'group', proposed_new_project_name: '宣传', project_id: null, target_action: 'create_conclusion',
    proposed_payload: { note: '建议说明' } }
  const proposed = rows.map(row => ({ ...row, suggestion }))
  const result = allocations => ({ minutes_revision: 1, allocation_revision: 3, allocations })
  const submissions = []
  let suggested = false
  respond = ({ url, method, data }) => {
    if (url.endsWith(':suggest')) { suggested = true; return { code: 0, data: result(proposed) } }
    if (url.endsWith('/allocations')) return { code: 0, data: result(suggested ? proposed : rows) }
    if (url.endsWith(':confirm')) {
      submissions.push(JSON.parse(data))
      return submissions.length === 1 ? { code: 50301, message: '稍后重试' } : { code: 0, data: result(rows) }
    }
    assert.equal(method, 'get')
    return { code: 0, data: [] }
  }
  await render('AllocationPanel', async (name, state) => {
    if (name !== 'AllocationPanel') return
    await state.load(true)
    assert.deepEqual(state.changed, [1, 2])
    assert.equal(state.choices[1].fields.note, '建议说明')
    state.choices[1].fields.note = '人工核对'
    state.openGroup(proposed[0]); assert.equal(state.group.name, '宣传')
    state.prepareGroup({ draft_key: 'group', name: '宣传筹备', description: '负责宣传物料' })
    await state.confirm()
    assert.ok(state.error)
    assert.equal(state.choices[1].fields.note, '人工核对')
    await state.confirm()
    assert.deepEqual(state.changed, [])
  }, { meetingId: 2 })
  assert.equal(submissions.length, 2)
  assert.deepEqual(submissions[0], submissions[1])
  assert.deepEqual(submissions[0].new_projects, [{ draft_key: 'group', name: '宣传筹备', description: '负责宣传物料' }])
  assert.deepEqual(submissions[0].allocations.map(a => a.conclusion_payload.note), ['人工核对', '建议说明'])
})

test('从项目详情关联已有会议，移除时先确认，再重新读取任务与结论', async () => {
  const { answer, decision } = await vite.ssrLoadModule('/src/utils/decisions.ts')
  const meeting = { id: 3, title: '筹备会', meeting_datetime: '2026-12-03T08:03', relation_source: 'confirmed' }
  const extra = { ...meeting, id: 6, title: '宣传会', meeting_datetime: '2026-12-03T09:31' }
  let project = { id: 2, name: '活动', created_at: '2026-12-02T01:00:00Z', updated_at: '2026-12-03T03:00:00Z', state_revision: 1, meetings: [meeting] }
  const calls = []
  respond = ({ method, url, data }) => {
    calls.push(method + ' ' + url)
    if (url === '/v1/meetings') return { code: 0, data: [meeting, extra] }
    if (url.endsWith('/meetings') && method === 'post') {
      assert.deepEqual(JSON.parse(data), { meeting_id: 6 }); project = { ...project, meetings: [meeting, extra] }
    }
    if (url.endsWith('/meetings/3') && method === 'delete') project = { ...project, meetings: [extra] }
    return { code: 0, data: url.endsWith('/projects') ? [project] : /\/(tasks|conclusions)$/.test(url) ? [] : project }
  }
  const html = await render('ProjectDetailView', async (name, state) => {
    if (name !== 'ProjectDetailView') return
    await state.load()
    await state.openLink(); assert.deepEqual(state.available.map(v => v.value), [6])
    state.selectedMeeting = 6; await state.addMeeting()
    assert.deepEqual(state.related.map(m => m.id), [3, 6])
    const remove = state.removeMeeting(meeting)
    assert.match(decision.value.message, /撤回.*任务和结论.*原会议与本项目均保留/)
    answer('accept'); await remove
    assert.deepEqual(state.related.map(m => m.id), [6])
  })
  assert.match(html, /09:31 · 宣传会/)
  assert.match(html, /href="\/meetings\/6"/)
  assert.ok(calls.includes('delete /v1/projects/2/meetings/3'))
  assert.equal(calls.filter(s => s.endsWith('/tasks')).length, 2)
  assert.equal(calls.filter(s => s.endsWith('/conclusions')).length, 2)
})

test('从概览打开结论或任务的发展过程，请求对应条目历史并保留项目最新状态', async () => {
  const project = { id: 2, name: '宣传', created_at: '2026-12-02T01:00:00Z', updated_at: '2026-12-03T03:00:00Z', state_revision: 2, meetings: [] }
  const calls = []
  respond = ({ url }) => { calls.push(url); return { code: 0, data: [event] } }
  for (const kind of ['task', 'conclusion']) {
    const html = await render('ProjectDetailView', (name, state) => {
      if (name !== 'ProjectDetailView') return
      state.project = project; state.loading = false
      state.tasks = [{ id: 5, task_code: 'T-005', title: '制作海报', status: 'done', owner: '陈晨', progress_note: '已发布' }]
      state.conclusions = [{ id: 5, conclusion_code: 'C-005', content: '海报已定稿', note: '请存档' }]
      state.show(kind, 5)
    })
    assert.match(html, /发展过程/)
    assert.ok(html.includes(kind === 'task' ? '进展说明：已发布' : '补充说明：请存档'))
  }
  assert.deepEqual(calls, ['/v1/tasks/5/history', '/v1/conclusions/5/history'])
})

test('查看出处只切换会议页签，归属表单挂载条件和键均独立于出处查询参数', async () => {
  const { parse } = await import('vue/compiler-sfc')
  const ast = parse(readFileSync(new URL('../src/views/MeetingWorkbenchView.vue', import.meta.url), 'utf8')).descriptor.template.ast
  function find(node, tag, parents = []) {
    if (node.tag === tag) return [...parents, node]
    for (const child of node.children ?? []) { const result = find(child, tag, [...parents, node]); if (result) return result }
  }
  const path = find(ast, 'AllocationPanel')
  const dirs = path.flatMap(n => n.props ?? []).filter(p => p.exp).map(p => [p.name, p.exp.content])
  assert.ok(dirs.some(([name, exp]) => name === 'show' && exp.includes("tab === 'projects'")))
  assert.ok(!dirs.some(([name, exp]) => name === 'if' && /\b(tab|sourceQuery)\b/.test(exp)))
  assert.ok(dirs.some(([name, exp]) => name === 'bind' && exp === 'minutes?.revision_no'))
})

test('已新建的条目也可选为建议更新的目标，切回原项目能恢复已确认的选择', async () => {
  const task = { id: 4, task_code: 'T-004', title: '制作海报', status: 'in_progress' }
  const row = { minutes_item_id: 7, item_type: 'action_item', content: '设计海报', target_action: 'create_task', applied_project_id: 8,
    applied_task_id: 4, applied_payload: task, source_refs: [] }
  respond = ({ url }) => ({ code: 0, data: url.endsWith('/allocations') ? { allocations: [row] } : url.endsWith('/tasks') ? [task] : [] })
  await render('AllocationPanel', async (name, s) => {
    if (name !== 'AllocationPanel') return
    await s.load()
    const d = s.choices[7]
    assert.deepEqual(s.options(row, d).map(o => o.value), ['create_task', 'task:4'])
    s.changeDecision(row, 'unassign'); await s.selectProject(row, 8)
    assert.equal(d.target, 'create_task'); assert.equal(d.fields.title, task.title)
    assert.deepEqual(s.changed, [])
  }, { meetingId: 2 })
})
test('归属页的本场出处留在当前工作台，跨会出处另开原文保留草稿', async () => {
  const ref = { document_id: 3, segment_index: 1, char_start: 4, char_end: 8, quote: '原文' }
  const html = await render('ProjectSources', () => {}, { meetingId: 2, preserveDraft: true, refs: [ref, { ...ref, meeting_id: 6 }] })
  const links = html.match(/<a\b[^>]+>/g)
  assert.match(links[0], /href="\/meetings\/2\?doc=3/); assert.doesNotMatch(links[0], /target="_blank"/)
  assert.match(links[1], /href="\/meetings\/6\?doc=3/); assert.match(links[1], /target="_blank"/)
})
