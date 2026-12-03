import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'
import axios from 'axios'
import { createSSRApp, h, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createServer } from 'vite'

// 用实际 Vue 组件验证渲染和提交，仅替换 HTTP 传输。中间件模式不监听端口。
let vite, limitsKey, respond
const originalAdapter = axios.defaults.adapter
const limits = { t1_max_chars: 100, max_doc_upload_mb: 1, audio_formats: ['mp3'], max_audio_upload_mb: 1, max_audio_duration_seconds: 60 }
before(async () => {
  axios.defaults.adapter = async config => ({ config, status: 200, headers: {}, data: respond(config) })
  vite = await createServer({ envDir: false, server: { middlewareMode: true, watch: null, hmr: false, ws: false } })
  limitsKey = (await vite.ssrLoadModule('/src/utils/transcript.ts')).limitsKey
})
after(async () => { axios.defaults.adapter = originalAdapter; await vite.close() })

async function render(name, prepare, props = {}) {
  const { default: component } = await vite.ssrLoadModule('/src/components/' + name + '.vue')
  const app = createSSRApp({ render: () => h(component, props) })
  app.provide(limitsKey, ref(limits))
  const checks = []
  app.mixin({ serverPrefetch() {
    const check = Promise.resolve().then(() => prepare(this.$.type.__name, this.$.setupState))
    checks.push(check)
    return check
  } })
  const context = {}
  const html = await renderToString(app, context)
  await Promise.all(checks)
  return html + (context.teleports?.body ?? '')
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

test('草稿录音自动转写，失败按任务重试，提交已替换姓名和勾选存疑的最终编辑稿', async () => {
  globalThis.window = { clearTimeout }
  const calls = [], text = '说话人 1：明天开会。\nSpeaker 2: 收到。'
  const job = { id: 17, meeting_id: null, raw_text: text, speaker_map_json: {}, raw_segments_json: [
    { speaker: '说话人 1', start_ms: 0, text: '明天开会。' }, { speaker: 'Speaker 2', start_ms: 3000, text: '收到。' }] }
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
      return { code: 0, data: { title: '筹备会', meeting_date: '2026-12-01', meeting_hour: '09:00', participants: ['李明'] } }
    }
    assert.equal(url, '/v1/meetings')
    assert.deepEqual(body, { ...draft, title: '筹备会', meeting_date: '2026-12-01', meeting_hour: '09:00', participants: ['李明'] })
    return { code: 0, data: { id: 3 } }
  }
  try {
    const html = await render('AudioProofreadPanel', async (name, state) => {
      if (name !== 'AudioProofreadPanel') return
      await state.select(new File(['声音'], '现场.mp3'), 9)
      assert.equal(state.job.status, 'failed')
      await state.transcribe()
      state.names['Speaker 2'] = '李明'
      state.flag(1, true)
      state.replaceNames()
      state.finalText = state.finalText.replace('明天', '周三')
      draft = state.draftProof()
      assert.deepEqual(draft, { speech_job_id: 17, speaker_map: { 'Speaker 2': '李明' },
        uncertain_segments: [1], raw_text: '说话人 1：周三开会。\n李明: 收到。' })
    })
    assert.match(html, /<audio[^>]*controls[^>]*src="\/api\/v1\/speech\/jobs\/17\/audio"/)
    assert.match(html, /逐段核听（2）/)
    assert.match(html, /▶ 00:03/)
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

test('归属弹窗立即创建真实项目并刷新列表，同组建议选中新项目后按已有项目确认', async () => {
  const rows = [1, 2, 3].map(id => ({ minutes_item_id: id, draft_key: id < 3 ? 'g' : null,
    proposed_new_project_name: id < 3 ? '物资借还' : null, project_id: null, content: '事项' + id }))
  const allocations = { minutes_revision: 2, allocation_revision: 1, allocations: rows }
  const projects = [], calls = []
  respond = ({ url, method, data }) => {
    calls.push(method + ' ' + url)
    if (url === '/v1/projects') {
      if (method === 'get') return { code: 0, data: [...projects] }
      const project = { id: 8, ...JSON.parse(data) }
      projects.push(project)
      return { code: 0, data: project }
    }
    return { code: 0, data: allocations }
  }
  let panel
  const html = await render('AllocationPanel', async (name, state) => {
    if (name === 'AllocationPanel') {
      panel = state
      await panel.load()
      state.changeDecision(rows[2], { target: { value: 'assign_existing' } })
      const select = { value: 'assign_new' }
      state.changeDecision(rows[2], { target: select })
      assert.deepEqual(state.creating.ids, [3])
      assert.equal(select.value, 'assign_existing')
      state.creating = undefined
      state.createSuggested(rows[0])
    } else if (name === 'ProjectEditDialog') {
      assert.equal(state.name, '物资借还')
      state.description = '社团物资'
      await state.save()
    }
  }, { meetingId: 2 })
  assert.match(html, /目标项目<select/)
  assert.match(html, /<option value="assign_new">新建项目<\/option>/)
  assert.doesNotMatch(html, /<button\b[^>]*>\s*＋?\s*新建项目\s*<\/button>/)
  assert.deepEqual(panel.projects, [{ id: 8, name: '物资借还', description: '社团物资' }])
  assert.equal(panel.creating, undefined)
  assert.deepEqual(panel.choices[1], { decision: 'assign_existing', projectId: 8 })
  assert.deepEqual(panel.choices[2], panel.choices[1])
  assert.equal(panel.choices[3].decision, 'assign_existing')
  assert.deepEqual(calls, ['get /v1/projects', 'get /v1/meetings/2/allocations', 'post /v1/projects', 'get /v1/projects'])
})
