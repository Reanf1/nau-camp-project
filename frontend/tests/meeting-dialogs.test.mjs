import assert from 'node:assert/strict'
import { after, beforeEach, test } from 'node:test'
import axios from 'axios'
import { createRenderer, createSSRApp, h, markRaw, nextTick, ref, ssrContextKey } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { globSync, readFileSync } from 'node:fs'
import { renderToString } from 'vue/server-renderer'
import { createServer } from 'vite'

// 用实际 Vue 组件验证渲染和提交，仅替换 HTTP 传输。中间件模式不监听端口。
let vite, limitsKey, respond
const originalAdapter = axios.defaults.adapter
const limits = { t1_max_chars: 100, max_doc_upload_mb: 1, audio_formats: ['mp3'], max_audio_upload_mb: 1, max_audio_duration_seconds: 60 }
// 仅在首个匹配的用例中启动，避免过滤掉整份文件后才完成异步初始化。
beforeEach(async () => {
  if (vite) return
  axios.defaults.adapter = async config => ({ config, status: 200, headers: {}, data: respond(config) })
  vite = await createServer({ envDir: false, ssr: { noExternal: ['element-plus'] }, server: { middlewareMode: true, watch: null, hmr: false, ws: false } })
  limitsKey = (await vite.ssrLoadModule('/src/utils/transcript.ts')).limitsKey
})
after(async () => { axios.defaults.adapter = originalAdapter; await vite?.close() })

async function render(name, prepare, props = {}, path = '/test/2') {
  const view = name.endsWith('View')
  const { default: component } = await vite.ssrLoadModule('/src/' + (view ? 'views/' : 'components/') + name + '.vue')
  const app = createSSRApp({ render: () => view ? h(RouterView) : h(component, props) })
  if (view) {
    const { ID_INJECTION_KEY, ZINDEX_INJECTION_KEY } = await vite.ssrLoadModule('element-plus')
    app.provide(ID_INJECTION_KEY, { prefix: 1, current: 0 })
    app.provide(ZINDEX_INJECTION_KEY, { current: 0 })
  }
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:section/:id?', component }, { name: 'workbench', path: '/meetings/:id', component }] })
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
    return (html + (context.teleports?.body ?? '')).replace(/<!--[\s\S]*?-->/g, '')
  } finally { if (view) delete globalThis.window }
}

test('逐段核听不依赖 timeupdate 即可贴回句末，手动拖动或总播放器可跨过句末', async t => {
  t.mock.timers.enable({ apis: ['setInterval'] })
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
    audio.currentTime = 5.512
    t.mock.timers.tick(15)
    assert.equal(audio.currentTime, 5.5)
    state.timeupdate(); assert.equal(audio.pauses, 1)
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

const originalDoc = { id: 5, meeting_id: 2, version: 1, raw_text: '旧原文', normalized_text: '旧原文',
  char_count: 3, segments: [], created_at: '2026-12-03T09:00:00Z' }
const textMeeting = { id: 2, title: '例会', participants: [], meeting_date: '2026-12-03', meeting_hour: '09:00',
  has_minutes: true, has_active_document: true, latest_speech_job_status: null }

// 入队回执只含后台编号，最终结果必须通过详情接口读取。
const ticket = (task_type, extra = {}) => ({ id: 71, task_type, status: 'queued', meeting_id: 2, speech_job_id: null,
  title: '机组例检', progress_text: '排队中', progress_current: 0, progress_total: 0, ...extra })
const success = (task, result) => ({ ...task, status: 'succeeded', progress_text: '已完成', result })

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
  assert.deepEqual(bodies, [false, true].map(confirm_overwrite => ({ ...source, confirm_overwrite, expected_document_id: 5, expected_revision_no: 0 })))
  assert.deepEqual(reads.sort(), ['/v1/meetings/2', '/v1/meetings/2/document', '/v1/meetings/2/minutes'])
  assert.match(html, /查看\/重校原录音/)
  assert.match(html, /原文已改，待重新生成/)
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
  assert.ok(html.indexOf('本场会议带来的变化') < html.indexOf('截止本次会议前的项目发展'))
  assert.match(html, /href="\/meetings\/6\?doc=12&amp;segment=3&amp;start=5&amp;end=8&amp;focus=source"/)
})

test('任务和结论维护按条目地址提交修改字段，手工新增的任务默认未开始', async () => {
  const calls = []
  respond = ({ url, method, data }) => { calls.push([url, method, JSON.parse(data)]); return { code: 0, data: {} } }
  for (const [kind, item] of [['task', undefined], ['task', { id: 4, revision_no: 11, title: '任务', status: 'in_progress', owner: '张三' }],
    ['conclusion', undefined], ['conclusion', { id: 6, revision_no: 5, content: '旧结论', note: '原说明' }]]) {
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
    ['/v1/projects/9/tasks/4', 'patch', { status: 'done', expected_revision: 11 }],
    ['/v1/projects/9/conclusions', 'post', { content: '安排线下活动' }],
    ['/v1/projects/9/conclusions/6', 'patch', { note: null, expected_revision: 5 }],
  ])
})

test('同组 AI 建议共用一份名称，手动加入的事项一起确认，失败重试沿用原请求', async () => {
  const rows = ['北线增加夜间班次', '冷链车提前半小时到仓', '复查南线装车顺序', '核对周转箱余量'].map((content, i) =>
    ({ minutes_item_id: i + 1, item_type: 'conclusion', content, source_refs: [] }))
  const rec = { draft_key: 'night', proposed_new_project_name: '夜间调度', project_id: null, target_action: 'create_conclusion',
    proposed_payload: { note: '周三开始执行' } }
  const proposed = rows.map((row, i) => ({ ...row, suggestion: i < 3 ? rec : null }))
  const result = allocations => ({ minutes_revision: 1, allocation_revision: 3, allocations })
  const submissions = []
  respond = ({ url, method, data }) => {
    if (url.endsWith(':suggest')) return { code: 0, data: ticket('allocation_suggest') }
    if (url.endsWith('/background-tasks/71')) return { code: 0, data: success(ticket('allocation_suggest'), result(proposed)) }
    if (url.endsWith('/allocations')) return { code: 0, data: result(rows) }
    if (url.endsWith(':confirm')) {
      submissions.push(JSON.parse(data))
      return submissions.length === 1 ? { code: 50301, message: '稍后重试' } : { code: 0, data: result(rows) }
    }
    assert.equal(method, 'get'); assert.equal(url, '/v1/projects')
    return { code: 0, data: [] }
  }
  let panel
  const html = await render('AllocationPanel', async (name, state) => {
    if (name !== 'AllocationPanel') return
    panel = state
    await state.load(true)
    assert.deepEqual(state.changed, [1, 2, 3])
    assert.deepEqual(rows.map(r => state.choices[r.minutes_item_id].decision), ['assign_new', 'assign_existing', 'assign_existing', 'unassign'])
    state.changeDecision(rows[2], 'unassign')
    state.choices[1].newProject.name = '北区夜班调度'
    assert.equal(state.choices[2].newProject.name, '北区夜班调度')
    assert.equal(state.choices[3].newProject, undefined)
    assert.deepEqual([...state.suggested], [1, 2])
    state.changeDecision(rows[3], 'assign_existing')
    assert.ok(state.projectOptions.some(o => o.value === 'night' && o.label === '北区夜班调度（待新建）'))
    await state.selectProject(rows[3], 'night')
    state.choices[1].fields.note = '周五首发'
    assert.deepEqual(state.writeOptions(rows[0], state.choices[1]).map(o => o.label), ['新建结论'])
  }, { meetingId: 2 })
  assert.match(html, /新项目名称<input[^>]*value="北区夜班调度"/)
  assert.equal(html.match(/新项目名称<input/g).length, 1)
  assert.equal(html.match(/<span>北区夜班调度（待新建）<\/span>/g).length, 2)
  assert.equal(html.match(/已填入 AI 建议/g).length, 2)
  assert.doesNotMatch(html, /readonly|建议同组事项归入|采用归属建议|创建并归入|目标任务|目标结论/)
  await panel.confirm(); assert.ok(panel.error)
  assert.equal(panel.choices[1].fields.note, '周五首发')
  await panel.confirm(); assert.deepEqual(panel.changed, [])
  assert.equal(submissions.length, 2); assert.deepEqual(submissions[0], submissions[1])
  assert.deepEqual(submissions[0].new_projects, [{ draft_key: 'night', name: '北区夜班调度' }])
  assert.deepEqual(submissions[0].allocations[2], { minutes_item_id: 3, decision: 'unassign' })
  const assigned = submissions[0].allocations.filter(a => a.decision !== 'unassign')
  assert.deepEqual(assigned.map(a => [a.minutes_item_id, a.decision, a.draft_key, a.project_id]),
    [1, 2, 4].map(id => [id, 'assign_new', 'night', undefined]))
  assert.deepEqual(assigned.map(a => a.conclusion_payload.note), ['周五首发', '周三开始执行', undefined])
})

test('手动新建留在本页，共用草稿按事项顺序接棒，移除最后一个引用即取消新建', async () => {
  const rows = [9, 5, 2, 7].map(id => ({ minutes_item_id: id, item_type: 'action_item', content: '复查仓位 ' + id, source_refs: [] }))
  const calls = []
  respond = ({ method, url }) => { calls.push([method, url]); return { code: 0, data: url.endsWith('/allocations') ? { allocations: rows } : [] } }
  await render('AllocationPanel', async (name, s) => {
    if (name !== 'AllocationPanel') return
    await s.load()
    s.changeDecision(rows[0], 'assign_new')
    const key = s.choices[9].newProject.draft_key
    assert.equal(s.projectOptions.at(-1).label, '未命名新项目（待新建）')
    s.choices[9].newProject.name = '仓位复查'
    for (const row of [rows[2], rows[1]]) {
      s.changeDecision(row, 'assign_existing'); await s.selectProject(row, key)
      assert.deepEqual(s.writeOptions(row, s.choices[row.minutes_item_id]).map(o => o.label), ['新建任务'])
    }
    s.choices[5].fields.owner = '陈工'
    s.changeDecision(rows[3], 'assign_new')
    const other = s.choices[7].newProject.draft_key
    assert.notEqual(key, other)
    s.changeDecision(rows[0], 'assign_existing'); await s.selectProject(rows[0], other)
    assert.equal(s.choices[5].decision, 'assign_new'); assert.equal(s.choices[5].fields.owner, '陈工')
    s.choices[5].newProject.name = '新仓位复查'
    assert.equal(s.choices[2].newProject.name, '新仓位复查')
    s.changeDecision(rows[1], 'unassign'); assert.equal(s.choices[2].decision, 'assign_new')
    s.changeDecision(rows[2], 'unassign'); assert.ok(!s.projectOptions.some(o => o.value === key))
    assert.deepEqual(s.changed, [9, 7])
    for (const row of [rows[0], rows[3]]) s.changeDecision(row, 'unassign')
    assert.equal(s.newProjects.size, 0); assert.deepEqual(s.changed, [])
  }, { meetingId: 2 })
  assert.deepEqual(calls, [['get', '/v1/projects'], ['get', '/v1/meetings/2/allocations']])
})

test('待新建项目空名、与已有项目或另一份草稿重名时只报一次，并聚焦名称字段', async () => {
  const rows = [12, 14].map(id => ({ minutes_item_id: id, item_type: 'conclusion', content: '完成交付', source_refs: [] }))
  const requests = []
  respond = ({ method, url }) => { requests.push(method); return { code: 0, data: url.endsWith('/allocations') ? { allocations: rows } : [{ id: 8, name: '  Local Service  ' }] } }
  const html = await render('AllocationPanel', async (name, s) => {
    if (name !== 'AllocationPanel') return
    await s.load()
    const focus = []
    s.form = { querySelector: selector => ({ querySelector: () => ({ focus: () => focus.push(selector) }), scrollIntoView() {} }) }
    s.changeDecision(rows[0], 'assign_new')
    assert.equal(await s.confirm(), false); assert.match(s.projectIssue.text, /请填写新项目名称/)
    s.choices[12].newProject.name = 'local SERVICE  '
    assert.match(s.projectIssue.text, /归入已有项目/); assert.equal(await s.confirm(), false)
    s.choices[12].newProject.name = 'Pump A'
    s.changeDecision(rows[1], 'assign_new')
    s.choices[14].newProject.name = ' pump a '; s.editingName = 14
    assert.equal(await s.confirm(), false); assert.equal(s.error, '')
    assert.deepEqual(focus, [12, 12, 14].map(id => '[data-project-for="' + id + '"]'))
    assert.ok(s.projectOptions.some(o => o.value === 8))
  }, { meetingId: 2 })
  assert.equal(html.match(/role="alert"/g).length, 1); assert.match(html, /aria-invalid="true"/)
  assert.deepEqual(requests, ['get', 'get'])
})

test('项目弹窗拦截空名和其他项目的同名，编辑当前项目可保留自己的名称', async () => {
  const own = { id: 3, name: 'Station B', description: '复查' }, other = { id: 4, name: ' Station A ' }
  const writes = []
  respond = ({ method, url }) => { writes.push([method, url]); return { code: 0, data: own } }
  for (const project of [undefined, own]) {
    const html = await render('ProjectEditDialog', async (name, s) => {
      if (name !== 'ProjectEditDialog') return
      s.name = ' '; assert.equal(await s.save(), false); assert.match(s.nameError, /请填写项目名称/)
      if (project) { s.name = 'STATION B'; assert.equal(await s.save(), true) }
      s.name = ' station A  '; assert.equal(await s.save(), false)
    }, { project, projects: [other, own] })
    assert.equal(html.match(/已有同名项目，请修改名称或直接使用已有项目/g).length, 1)
    assert.match(html, /<button class="primary" disabled>/)
  }
  assert.deepEqual(writes, [['patch', '/v1/projects/3']])
})

test('从项目详情关联已有会议，移除时先确认，再重新读取任务与结论', async () => {
  const { answer, decision } = await vite.ssrLoadModule('/src/utils/decisions.ts')
  const meeting = { id: 3, title: '筹备会', meeting_datetime: '2026-12-03T08:03', relation_source: 'confirmed' }
  const extra = { ...meeting, id: 6, title: '宣传会', meeting_datetime: '2026-12-03T09:31', needs_resync: true }
  let project = { id: 2, name: '活动', created_at: '2026-12-02T01:00:00Z', updated_at: '2026-12-03T03:00:00Z', state_revision: 1, meetings: [meeting], stale_items: [] }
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
  assert.match(html, /href="\/meetings\/6\?tab=projects"[^>]*>核对事项归属/)
  assert.match(html, /href="\/meetings\/6"/)
  assert.ok(calls.includes('delete /v1/projects/2/meetings/3'))
  assert.equal(calls.filter(s => s.endsWith('/tasks')).length, 2)
  assert.equal(calls.filter(s => s.endsWith('/conclusions')).length, 2)
})

test('从概览打开结论或任务的发展过程，请求对应条目历史并保留项目最新状态', async () => {
  const project = { id: 2, name: '宣传', created_at: '2026-12-02T01:00:00Z', updated_at: '2026-12-03T03:00:00Z', state_revision: 2, meetings: [], stale_items: [] }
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

test('软件发布归属按写入方式列出精简目标，初次打开忽略历史建议，空建议也不会打标', async () => {
  const task = { id: 41, task_code: 'T-041', title: '切换只读流量', status: 'in_progress' }
  const conclusion = { id: 6, conclusion_code: 'C-006', content: '保留上个稳定镜像', note: '' }
  const project = { id: 8, name: '网关升级' }
  const existing = { project_id: 8, target_action: 'update_task', target_task_id: 41, proposed_payload: { status: 'done' } }
  const rows = ['写入放量已完成', '切换只读流量', '继续观察错误率', '保留上个稳定镜像'].map((content, i) => ({
    minutes_item_id: i + 1, item_type: i === 1 ? 'action_item' : 'conclusion', content, source_refs: [], suggestion: existing,
    ...(i === 1 ? { applied_project_id: 8, applied_task_id: 41, target_action: 'create_task', applied_payload: task } : {}),
    ...(i === 3 ? { applied_project_id: 8, applied_conclusion_id: 6, target_action: 'create_conclusion', applied_payload: conclusion } : {}),
  }))
  const result = allocations => ({ minutes_revision: 3, allocation_revision: 8, allocations })
  const requests = []
  respond = ({ url }) => {
    requests.push(url)
    if (url.endsWith('/allocations')) return { code: 0, data: result(rows) }
    if (url.endsWith(':suggest')) return { code: 0, data: ticket('allocation_suggest') }
    if (url.endsWith('/background-tasks/71')) return { code: 0, data: success(ticket('allocation_suggest'), result(rows.map((r, i) => ({ ...r, suggestion: i === 0 ? existing : i === 2
      ? { project_id: null, proposed_new_project_name: null, draft_key: null, target_action: null, proposed_payload: {} } : null })))) }
    return { code: 0, data: url.endsWith('/projects') ? [project] : url.endsWith('/tasks') ? [task] : [conclusion] }
  }
  const initial = await render('AllocationPanel', async (name, s) => {
    if (name !== 'AllocationPanel') return
    await s.load()
    assert.deepEqual(s.changed, [])
    assert.equal(s.choices[1].decision, 'unassign')
    assert.equal(s.choices[2].action, 'create_task')
    assert.deepEqual(s.writeOptions(rows[1], s.choices[2]).map(o => o.label), ['新建任务', '更新已有任务'])
    assert.deepEqual(s.writeOptions(rows[3], s.choices[4]).map(o => o.label), ['新建结论', '更新已有结论', '更新已有任务'])
  }, { meetingId: 2 })
  assert.match(initial, /当前关联：T-041/); assert.match(initial, /当前关联：C-006/)
  assert.doesNotMatch(initial, /已填入 AI 建议|采用归属建议|建议同组事项归入|创建并归入|本事项已新建|目标任务|目标结论/)
  assert.ok(!requests.some(url => url.endsWith(':suggest')))
  const suggested = await render('AllocationPanel', async (name, s) => {
    if (name !== 'AllocationPanel') return
    await s.load(true)
    assert.deepEqual([...s.suggested], [1])
    const d = s.choices[1]
    assert.deepEqual([d.decision, d.projectId, d.action, d.targetId, d.fields.status], ['assign_existing', 8, 'update_task', 41, 'done'])
    assert.equal(s.choices[3].decision, 'unassign')
    assert.deepEqual(s.targetOptions(d).map(o => o.label), ['T-041 · 切换只读流量'])
    s.selectTarget(rows[3], 'update_conclusion')
    assert.equal(s.choices[4].targetId, undefined)
    assert.deepEqual(s.targetOptions(s.choices[4]).map(o => o.label), ['C-006 · 保留上个稳定镜像'])
    s.selectTarget(rows[3], 'update_conclusion', 6)
  }, { meetingId: 2 })
  assert.match(suggested, /<div class="form-grid allocation-fields"><label>写入方式[\s\S]*?<label>目标任务/)
  assert.match(suggested, /原有结论 · C-006[\s\S]*更新后结论/)
  assert.match(suggested, /原有任务 · T-041[\s\S]*更新后任务/)
  assert.match(suggested, /补充说明 <small>（选填）/)
  assert.match(suggested, /aria-label="目标结论"/)
  assert.doesNotMatch(suggested, /更新已有任务：T-|更新已有结论：C-|对应项目条目|建议同组事项归入|创建并归入|采用归属建议/)
  assert.equal(suggested.match(/已填入 AI 建议/g).length, 1)
})

test('设备巡检没有现有任务时显示禁用提示，没选目标不能按新建提交', async () => {
  const row = { minutes_item_id: 1, item_type: 'action_item', content: '检查主泵振动幅值', source_refs: [], item_status: 'open' }
  respond = ({ url }) => ({ code: 0, data: url.endsWith('/projects') ? [{ id: 2, name: '主泵维护' }]
    : url.endsWith('/allocations') ? { allocations: [row] } : [] })
  const html = await render('AllocationPanel', async (name, s) => {
    if (name === 'AllocationPanel') {
      await s.load(); await s.selectProject(row, 2); s.selectTarget(row, 'update_task')
      assert.deepEqual(s.targetOptions(s.choices[1]), [{ value: undefined, label: '该项目暂无已有任务', disabled: true }])
      await s.confirm(); assert.match(s.error, /请选择目标任务/)
    }
  }, { meetingId: 2 })
  assert.match(html, /该项目暂无已有任务/); assert.doesNotMatch(html, /进展说明<textarea/)
})

test('物流调度进度中的本场出处走侧栏，跨场出处保留会议、版本及区间', async () => {
  const source = { document_id: 19, segment_index: 1, char_start: 3, char_end: 7, quote: '改走北线' }
  const update = { ...event, meeting_id: 2, meeting_title: '运输排班', target_title: '复核北线时段',
    source_refs: [source, { ...source, meeting_id: 8, document_id: 11 }] }
  respond = () => ({ code: 0, data: { selected_project_id: 3, linked_projects: [{ id: 3, name: '夜间配送' }],
    before_meeting: { prior_meetings: [], tasks: [], conclusions: [] },
    current_meeting_changes: { meeting_linked: true, conclusion_changes: [], task_changes: [update] } } })
  const html = await render('MeetingWorkbenchView', async (name, s) => {
    if (name === 'MeetingWorkbenchView') { s.loading = false; s.latest = originalDoc; s.meeting = { ...textMeeting, title: '运输排班' } }
    if (name === 'ProjectProgressPanel') await s.load()
  }, {}, '/meetings/2?tab=progress')
  assert.match(html, /<button[^>]*class="source-chip"[^>]*>查看出处 · 原文第 2 段/)
  assert.match(html, /href="\/meetings\/8\?doc=11&amp;segment=1&amp;start=3&amp;end=7&amp;focus=source"/)
  assert.match(html, /href="\/meetings\/2\?doc=19&amp;segment=1&amp;start=3&amp;end=7"[^>]*>相关会议/)
})

test('桌面底部下拉与横屏日期面板先滚出空间再向下展开', async t => {
  // 模拟页面滚动和已滚到底的弹窗内容区，滚动量受真实的剩余内容高度限制。
  const viewport = { innerWidth: 667, innerHeight: 375 }
  const page = { scrollTop: 0 }, modal = {}, body = {}
  globalThis.window = viewport
  globalThis.document = { scrollingElement: page, body, createElement: () => ({ style: {}, setAttribute() {}, remove() {} }) }
  globalThis.getComputedStyle = () => ({ overflowY: 'auto' })
  globalThis.requestAnimationFrame = callback => setTimeout(callback, 0)
  t.after(() => { for (const key of ['window', 'document', 'getComputedStyle', 'requestAnimationFrame']) delete globalThis[key] })
  for (const name of ['AppSelect', 'DateTimeHourPicker']) {
    let offset = 0, reserve = 0, popovers = 0
    const picker = name === 'DateTimeHourPicker'
    const scroller = { parentElement: modal, getBoundingClientRect: () => ({ top: 70 }),
      get scrollTop() { return offset }, set scrollTop(value) { offset = Math.min(value, reserve) },
      append(space) { reserve += parseFloat(space.style.height) } }
    const anchor = { parentElement: picker ? scroller : body, closest: () => picker ? modal : null,
      matches: () => false, focus() {}, getBoundingClientRect() {
        const bottom = 371 - (picker ? offset : page.scrollTop)
        return { top: bottom - 40, bottom, width: 162, left: 12 }
      } }
    const options = ['新建任务', '更新已有任务', '取消关联', '另存任务'].map((label, value) => ({ label, value }))
    const html = await render(name, async (component, s) => {
      if (component !== name) return
      s.trigger = markRaw(anchor)
      if (picker) {
        s.field = anchor
        s.panel = { showPopover() { popovers++ }, hidePopover() {}, style: {}, offsetWidth: 320 }
        await s.toggle()
        assert.equal(popovers, 1)
        assert.ok(parseFloat(s.panel.style.maxHeight) >= 240)
        assert.equal(parseFloat(s.panel.style.top), anchor.getBoundingClientRect().bottom + 4)
        s.pickDate('2026-12-04'); s.tab = 'hour'; s.pickTime('23'); s.pickTime('34')
        assert.equal(s.hourText, '23:34')
      } else {
        s.panel = { scrollTop: 19, clientHeight: 145, children: options.map((_, i) => ({ offsetTop: i * 35 + 4, offsetHeight: 35 })) }
        await s.expand(); await nextTick()
        assert.ok(parseFloat(s.position.maxHeight) >= 160)
        assert.equal(parseFloat(s.position.top), anchor.getBoundingClientRect().bottom + 4)
        assert.equal(s.panel.scrollTop, 0)
        s.keydown({ key: 'ArrowDown', preventDefault() {} })
        assert.equal(s.active, 1)
      }
    }, picker ? { date: '', hour: '' } : { modelValue: 0, label: '写入方式', options })
    if (picker) {
      assert.match(html, /popover="manual"/)
      const css = readFileSync(new URL('../src/components/DateTimeHourPicker.vue', import.meta.url), 'utf8')
      assert.match(css, /\.hour-panel\s*\{[^}]*overflow: auto/)
      assert.match(css, /\.picker-body\s*\{[^}]*min-height: [1-9][\d.]*rem/)
    } else assert.match(html, /role="option"[^>]*title="新建任务"/)
  }
})

test('提取只补齐空白信息，时间冲突在操作区提示，采用后才覆盖手填时间', async () => {
  const metadata = { title: '发版复核', meeting_date: '2026-12-05', meeting_hour: '15:32', participants: ['林工'] }
  respond = () => ({ code: 0, data: metadata })
  let form
  const html = await render('MeetingDialog', async (name, s) => {
    if (name !== 'MeetingDialog') return
    form = s
    Object.assign(s, { title: '测试环境上线', date: '2026-12-04', hour: '09:17' })
    s.source.text = '明日下午三点三十二分复核。'
    await s.extract()
    assert.deepEqual([s.title, s.date, s.hour, s.participants], ['测试环境上线', '2026-12-04', '09:17', '林工'])
    s.participants = '张工'
    await s.extract()
    assert.equal(s.participants, '张工')
  })
  assert.match(html, /<\/fieldset><\/div>.*dialog-feedback[^>]*>已保留所填会议时间。原文提取的时间为 2026-12-05 15:32。.*采用提取时间.*<footer/s)
  form.adoptTime()
  assert.deepEqual([form.date, form.hour, form.extractedTime], ['2026-12-05', '15:32', undefined])
  const busy = await render('MeetingDialog', (name, s) => { if (name === 'MeetingDialog') s.extracting = true })
  assert.match(busy, /aria-label="关闭" disabled/); assert.match(busy, /<button disabled>取消/)
})

// 使用真实的 HTTP 错误响应路径，确认界面只展示可公开的操作提示。
function unavailable(config, message, data = null) {
  throw new axios.AxiosError('Service Unavailable', 'ERR_BAD_RESPONSE', config, null, {
    status: 503, headers: {}, data: { code: 50301, message, data, trace_id: 'private-trace' },
  })
}

test('提取和生成缺少模型配置时各提示一次，保留主题和原文，后台授权失败也提示如何处理', async () => {
  respond = config => unavailable(config, '尚未配置模型密钥')
  const transcript = '班长：明天九点交接设备。'
  const form = await render('MeetingDialog', async (name, s) => {
    if (name !== 'MeetingDialog') return
    s.title = '交接会'
    s.source.text = transcript
    await s.extract()
    assert.equal(s.title, '交接会')
    assert.equal(s.source.text, transcript)
  })
  const workbench = await render('MeetingWorkbenchView', async (name, s) => {
    if (name !== 'MeetingWorkbenchView') return
    s.loading = false; s.meeting = textMeeting; s.latest = originalDoc
    await s.generate('ensure')
    assert.equal(s.latest.raw_text, originalDoc.raw_text)
  })
  for (const html of [form, workbench]) {
    assert.equal(html.match(/role="alert"/g)?.length, 1)
    assert.match(html, /模型.*配置.*重试/)
    assert.doesNotMatch(html, /稍后再试|密钥|50301|private-trace/)
  }
  const { taskFailure } = await vite.ssrLoadModule('/src/utils/backgroundTasks.ts')
  const failed = ticket('minutes_generate', { status: 'failed', error_message: '模型密钥无效或没有访问权限' })
  assert.match(taskFailure(failed), /模型.*授权.*重试/)
  assert.doesNotMatch(taskFailure({ ...failed, error_message: '模型密钥无效或没有访问权限，内部日志 private-trace' }), /内部日志|private-trace/)
})

test('录音上传缺少配置时保留文件，转写授权失败后重试保留同一录音和手填校对稿', async () => {
  const file = new File(['录音'], '交接.mp3')
  const job = { id: 17, status: 'failed', raw_segments_json: [], original_name: file.name }
  globalThis.window = { clearTimeout }
  try {
    respond = config => unavailable(config, '尚未配置语音转写服务')
    const draft = await render('AudioProofreadPanel', async (name, s) => {
      if (name !== 'AudioProofreadPanel') return
      await s.select(file, 12)
      assert.equal(s.file, file)
      assert.equal(s.retryId, undefined)
    })
    assert.match(draft, /语音转写.*配置.*粘贴文本/)
    respond = config => config.method === 'get' ? { code: 0, data: job }
      : unavailable(config, '语音转写服务授权不可用', { job_id: job.id })
    const saved = await render('AudioProofreadPanel', async (name, s) => {
      if (name !== 'AudioProofreadPanel') return
      s.loading = false
      await s.select(file, 12)
      await s.transcribe()
      await s.paste()
      s.finalText = '我来核对交接记录。'
      await s.transcribe()
      assert.equal(s.retryId, job.id)
      assert.equal(s.finalText, '我来核对交接记录。')
      assert.ok(s.manual && s.dirty)
    }, { meetingId: 2 })
    assert.match(saved, /语音转写.*授权.*粘贴/)
    for (const html of [draft, saved]) {
      assert.equal(html.match(/role="alert"/g)?.length, 1)
      assert.doesNotMatch(html, /稍后再试|50301|private-trace/)
    }
  } finally { delete globalThis.window }
})

test('事项漏选项目时按顺序定位，保留草稿，只有读取失败或版本冲突才提示重读', async () => {
  const rows = [3, 7].map(id => ({ minutes_item_id: id, item_type: 'conclusion', content: '校准传感器', source_refs: [] }))
  respond = ({ url }) => url.endsWith(':confirm') ? { code: 40903, message: '归属信息已更新' }
    : { code: 0, data: url.endsWith('/allocations') ? { allocations: rows } : [] }
  let form, focused, centered
  const html = await render('AllocationPanel', async (name, s) => {
    if (name !== 'AllocationPanel') return
    form = s
    await s.load()
    rows.forEach(row => s.changeDecision(row, 'assign_existing'))
    s.form = { querySelector(selector) { return {
      querySelector: () => ({ focus() { focused = selector } }), scrollIntoView() { centered = selector },
    } } }
    await s.confirm()
    assert.equal(s.projectIssue.id, 3); assert.equal(focused, '[data-project-for="3"]'); assert.equal(centered, focused)
  }, { meetingId: 2 })
  assert.match(html, /aria-invalid="true" aria-describedby="project-error-3"/)
  assert.match(html, /请为这条事项选择目标项目/); assert.doesNotMatch(html, /重新读取归属/)
  await form.selectProject(rows[0], 12); await form.confirm()
  assert.equal(form.projectIssue.id, 7)
  await form.selectProject(rows[1], 12); await form.confirm()
  assert.equal(form.reloadNeeded, true); assert.deepEqual(form.changed, [3, 7])
})

test('项目历史事件独立成卡，撤回项展开字段差异，区分系统删除与项目内修改', async () => {
  const task = { entity_type: 'task', id: 12, code: 'T-012', title: '切换冷备站点', disposition: 'reverted',
    before_snapshot: { status: 'done', owner: '张工' }, after_snapshot: { status: 'todo', owner: '何工' } }
  const conclusion = { entity_type: 'conclusion', id: 15, code: 'C-015', title: '切换窗口', disposition: 'deleted',
    before_snapshot: { content: '凌晨两点切换' }, after_snapshot: { content: '凌晨两点切换', deleted: true } }
  const change = { ...event, target_type: 'meeting', meeting_deleted: true, meeting_title: '站点交接', source_refs: [], affected_items: [task, conclusion] }
  const html = await render('ProjectEvents', () => {}, { events: [
    { ...change, id: 1, action: 'remove_meeting', source_kind: 'manual' },
    { ...change, id: 2, action: 'delete_meeting', source_kind: 'system' },
    { ...event, id: 3, action: 'create_task' },
    { ...event, id: 4, action: 'keep_stale_item' },
    { ...event, id: 5, action: 'create_task', active: false },
  ] })
  const cards = [...html.matchAll(/<article class="([^"]*)">([\s\S]*?)<\/article>/g)].map(([, classes, content]) => {
    const names = classes.split(' ')
    assert.ok(names.includes('project-event'))
    return { tone: names.find(name => name.startsWith('event-')), content }
  })
  assert.deepEqual(cards.map(card => card.tone), [
    'event-withdrawn', 'event-withdrawn', 'event-created', 'event-updated', 'event-withdrawn'
  ])
  for (const { content: card } of cards.slice(0, 2)) {
    assert.match(card, /已恢复[\s\S]*任务状态[\s\S]*已完成<\/span> → 未开始/)
    assert.match(card, /结论 C-015[\s\S]*结论内容[\s\S]*凌晨两点切换<\/span> → 已删除/)
    assert.match(card, /来源会议已删除（站点交接）/)
    assert.doesNotMatch(card, /条目状态|已回滚|href="\/meetings\/2"/)
  }
  assert.match(cards[0].content, /项目内修改/)
  assert.match(cards[1].content, /随会议删除自动撤回/); assert.doesNotMatch(cards[1].content, /项目内修改/)
  assert.doesNotMatch(html, /<ol\b|project-timeline/)
})

test('建会先入队再打开工作台，入队失败只重试生成，带任务编号进入不重复生成', async () => {
  const events = [], minutes = { id: 11, status: 'saved', revision_no: 1, document_id: 5,
    summary: '交班安排', summary_source_refs: [], conclusions: [], action_items: [], pending_items: [] }
  let fail = true
  respond = ({ url, params }) => {
    events.push(url)
    if (url.endsWith(':generate')) {
      assert.equal(params.background, true)
      return fail ? { code: 50201, message: '暂时无法生成' } : { code: 0, data: ticket('minutes_generate') }
    }
    return { code: 0, data: url.endsWith('/71') ? success(ticket('minutes_generate'), minutes) :
      url.endsWith('/document') ? originalDoc : url.endsWith('/minutes') ? minutes : { ...textMeeting, has_minutes: false } }
  }
  await render('MeetingDialog', async (name, s) => {
    if (name !== 'MeetingDialog') return
    Object.assign(s, { title: '交接会', date: '2026-12-05', hour: '09:15' })
    s.source.text = '班长：明天九点交接设备。'
    assert.equal(await s.submit('generate'), false)
    assert.match(s.failure, /会议已创建/)
    fail = false
    assert.equal(await s.submit('generate'), true)
  }, { onSaved: (m, next, task) => events.push([m.id, next, task]) })
  assert.deepEqual(events, ['/v1/meetings', '/v1/meetings/2/minutes:generate', '/v1/meetings/2/minutes:generate', [2, 'generate', 71]])
  events.length = 0
  await render('MeetingWorkbenchView', async (name, s) => {
    if (name === 'MeetingWorkbenchView') { await s.openWorkbench(); assert.equal(s.minutes.id, 11) }
  }, {}, '/meetings/2?task=71')
  assert.ok(events.includes('/v1/background-tasks/71'))
  assert.ok(!events.some(url => url.endsWith(':generate')))
})

test('保存冲突把唯一报错带回视口，成功保存按条目和切片保留或清除高亮', async () => {
  const src = { document_id: 5, segment_index: 1, char_start: 2, char_end: 4, quote: '交班' }
  const base = { id: 11, status: 'saved', revision_no: 1, document_id: 5, summary: '交班安排',
    conclusions: [], action_items: [], pending_items: [], summary_source_refs: [src] }
  let reply = { code: 40901, message: '版本已更新' }, focused = false, scroll, cleared = 0
  respond = () => reply
  await render('MeetingWorkbenchView', async (name, s) => {
    if (name !== 'MeetingWorkbenchView') return
    s.acceptMinutes(base)
    s.pane = { clearHighlight() { cleared++ } }
    s.errorBanner = { querySelector: () => ({ focus() { focused = true } }), scrollIntoView(options) { scroll = options } }
    s.draft.summary = '交班安排已更新'
    s.active = { target: 'summary', index: 0, source: src }
    s.audit = 'draft'
    assert.equal(await s.save(), false)
    assert.equal(s.audit, null)
    assert.ok(focused)
    assert.deepEqual(scroll, { behavior: 'smooth', block: 'center' })
    assert.equal(s.dirty, true)
    reply = { code: 0, data: { ...base, summary: s.draft.summary, revision_no: 2,
      summary_source_refs: [{ ...src, segment_index: 0 }, src] } }
    const signals = []
    window.localStorage = { setItem: (...args) => signals.push(args) }
    assert.ok(await s.save())
    assert.equal(s.active.index, 1); assert.equal(cleared, 0)
    assert.equal(signals[0][0], 'peixun:minutes-sync')
    s.draft.summary = '再次确认交班'
    reply = { code: 0, data: { ...base, revision_no: 3, summary: s.draft.summary, summary_source_refs: [] } }
    assert.ok(await s.save())
    assert.equal(s.active, null); assert.equal(cleared, 1)
  })
})

test('会议列表和工作台页头统一显示模拟模型', async () => {
  const meeting = { ...textMeeting, model_name: 'mock', projects: [] }
  const list = await render('MeetingsView', (name, s) => {
    if (name === 'MeetingsView') { s.loading = false; s.meetings = [meeting] }
  })
  assert.match(list, /<span class="tag">模拟模型<\/span>/)
  const detail = await render('MeetingWorkbenchView', (name, s) => {
    if (name === 'MeetingWorkbenchView') { s.loading = false; s.meeting = meeting }
  })
  assert.match(detail, /模型 · 模拟模型/)
})

test('首次生成先读取会议和原文，直接生成；确认归属后刷新页头与干净的纪要', async () => {
  const calls = [], fresh = '2026-12-04T11:34:19Z'
  const minutes = { status: 'saved', document_id: 5, revision_no: 1, summary: '完成迁移', summary_source_refs: [], action_items: [], conclusions: [], pending_items: [] }
  respond = ({ url, params }) => {
    calls.push(url.split('/').at(-1))
    if (url.endsWith(':generate')) { assert.equal(params.background, true); return { code: 0, data: ticket('minutes_generate') } }
    if (url.endsWith('/background-tasks/71')) return { code: 0, data: success(ticket('minutes_generate'), minutes) }
    return { code: 0, data: url.endsWith('/document') ? originalDoc : url.includes('/minutes') ? minutes
      : { ...textMeeting, updated_at: calls.includes('minutes:generate') ? fresh : '2026-12-03T11:00:00Z' } }
  }
  await render('MeetingWorkbenchView', async (name, s) => {
    if (name !== 'MeetingWorkbenchView') return
    await s.openWorkbench()
    assert.deepEqual(calls, ['2', 'document', 'minutes:generate', '71', '2', 'document'])
    calls.length = 0
    respond = ({ url }) => {
      calls.push(url)
      return { code: 0, data: url.endsWith('/minutes') ? minutes : { ...textMeeting, updated_at: '2026-12-06T08:45:00Z' } }
    }
    await s.allocationConfirmed()
    assert.equal(s.meeting.updated_at, '2026-12-06T08:45:00Z')
    assert.ok(calls.includes('/v1/meetings/2/minutes'))
    calls.length = 0
    s.draft.summary = '人工校对中'
    await s.allocationConfirmed()
    assert.deepEqual(calls, ['/v1/meetings/2']); assert.equal(s.draft.summary, '人工校对中')
  }, {}, '/meetings/2?generate=1')
})

test('窄屏从归属草稿定位原文后可返回同一事项，桌面只移动侧栏', async () => {
  const source = { meeting_id: 2, document_id: 5, segment_index: 0, char_start: 1, char_end: 3, quote: '机房' }
  const doc = { ...originalDoc, normalized_text: '🔧机房复核', segments: [{ segment_index: 0, char_start: 0, char_end: 5 }] }
  const row = { minutes_item_id: 1, item_type: 'conclusion', content: '机房已复核', source_refs: [source] }
  respond = ({ url }) => ({ code: 0, data: url.endsWith('/allocations') ? { allocations: [row] } : [] })
  let view, editor, chips, pane
  const html = await render('MeetingWorkbenchView', async (name, s) => {
    if (name === 'MeetingWorkbenchView') {
      view = s; s.loading = false; s.latest = doc; s.meeting = textMeeting
      s.minutes = { status: 'saved', revision_no: 4, document_id: 5 }
    }
    if (name === 'AllocationPanel') { editor = s; await s.load(); await s.selectProject(row, 3); s.choices[1].fields.note = '已安排复检' }
    if (name === 'ProjectSources') chips = s
    if (name === 'TranscriptPane' && s.props.readonly) pane = s
  }, {}, '/meetings/2?tab=projects')
  const origin = chips.links[0].button, moved = []
  assert.ok(html.includes('id="' + origin + '"'))
  view.projectPane = { display: pane.display, clearHighlight: pane.clearHighlight, scrollToSource: () => moved.push('原文') }
  for (const narrow of [false, true]) {
    globalThis.window = { matchMedia: () => ({ matches: narrow }) }
    globalThis.document = { getElementById: id => id === origin && { focus() {}, scrollIntoView: () => moved.push('事项') } }
    try {
      await view.showProjectSource(origin, source)
      assert.equal(pane.segments[0].mark, '机房'); assert.equal(view.projectButton, origin)
      if (narrow) view.returnToItem()
      await view.showProjectSource(origin, source)
      assert.equal(pane.selected, null); assert.equal(view.route.fullPath, '/meetings/2?tab=projects')
    } finally { delete globalThis.window; delete globalThis.document }
  }
  assert.deepEqual(moved, ['原文', '事项']); assert.equal(editor.choices[1].fields.note, '已安排复检')
})

test('项目链接同时高亮纪要和原句，单列查看出处时只滚到原句，点会议名称时停在事项', async () => {
  const source = { document_id: 5, segment_index: 0, char_start: 1, char_end: 3 }
  const doc = { ...originalDoc, normalized_text: '🔧机房复核', segments: [{ segment_index: 0, char_start: 0, char_end: 5 }] }
  for (const [narrow, focusSource] of [[true, true], [true, false], [false, true], [false, false]]) {
    const scrolled = []
    const path = '/meetings/2?doc=5&segment=0&start=1&end=3&item=9' + (focusSource ? '&focus=source' : '')
    let view
    const html = await render('MeetingWorkbenchView', async (name, state) => {
      if (name === 'MeetingWorkbenchView') {
        view = state; view.loading = false; view.meeting = textMeeting; view.latest = doc
        window.matchMedia = query => { assert.equal(query, '(max-width: 880px)'); return { matches: narrow } }
        view.draft = { rows: [{ id: 9, source_refs: [source] }], summary_source_refs: [] }
        view.editor = { revealItem: target => scrolled.push(['事项', target]) }
      }
      if (name !== 'TranscriptPane') return
      const mark = { scrollIntoView: ({ block }) => scrolled.push(['原句', block]), getBoundingClientRect: () => ({ top: 0, bottom: 20, height: 20 }) }
      state.list = { clientHeight: 200, getBoundingClientRect: () => ({ top: 0, bottom: 200 }),
        querySelector: selector => selector === '[data-index="0"]' && { querySelector: s => s === 'mark' && mark } }
      view.pane = { display: state.display }
      await view.revealCitation()
      assert.equal(view.citedItem, 9); assert.equal(view.active.index, 0)
    }, {}, path)
    assert.match(html, /<mark>机房<\/mark>/)
    assert.equal(html.includes('返回事项'), focusSource)
    assert.deepEqual(scrolled, narrow && focusSource ? [['原句', 'center']] : [['事项', 9]])
  }
})

test('录音上传失败沿用原任务重试，建会认领最后的校对稿', async () => {
  const calls = [], job = { id: 17, raw_text: '说话人 1：更换滤芯。', raw_segments_json: [], speaker_map_json: {} }
  const audioTask = ticket('speech_transcribe', { meeting_id: null, speech_job_id: 17 })
  respond = ({ url, data, params }) => {
    calls.push(url)
    if (url.endsWith('transcribe')) {
      assert.equal(params.background, true)
      if (data) assert.equal(data.get('duration_seconds'), '12')
      return { code: 0, data: { ...audioTask, id: data ? 71 : 72 } }
    }
    if (url.endsWith('/71')) return { code: 0, data: { ...audioTask, status: 'failed', error_message: '录音服务暂时中断' } }
    if (url.endsWith('/72')) return { code: 0, data: success({ ...audioTask, id: 72 }, job) }
    if (url.endsWith('/meetings')) {
      assert.equal(JSON.parse(data).speech_job_id, 17); assert.equal(JSON.parse(data).raw_text, '何工：更换两组滤芯。')
      return { code: 0, data: { id: 2 } }
    }
    return { code: 0, data: { ...job, status: calls.includes('/v1/background-tasks/72') ? 'pending_review' : 'failed' } }
  }
  globalThis.window = { clearTimeout }
  try {
    let form
    await render('MeetingDialog', async (name, s) => {
      if (name === 'MeetingDialog') { form = s; s.source.mode = 'audio'; Object.assign(s, { title: '设备维护', date: '2026-12-05', hour: '18:12' }) }
      if (name !== 'AudioProofreadPanel') return
      await s.select(new File(['录音'], '交班.mp3'), 12); await s.transcribe()
      s.names['说话人 1'] = '何工'; s.replaceNames(); s.finalText = s.finalText.replace('更换', '更换两组')
      form.audioPanel = { ready: true, draftProof: s.draftProof }
      assert.equal(await form.submit('open'), true)
    })
    assert.deepEqual(calls, ['/v1/speech/transcribe', '/v1/background-tasks/71', '/v1/speech/jobs/17', '/v1/speech/jobs/17:transcribe',
      '/v1/background-tasks/72', '/v1/speech/jobs/17', '/v1/meetings'])
  } finally { delete globalThis.window }
})

test('队列显示活动数、分段进度、失败原因与草稿文件名，会议任务返回对应页签', async () => {
  const { queue, taskLocation } = await vite.ssrLoadModule('/src/utils/backgroundTasks.ts')
  const jobs = [
    ticket('minutes_generate', { status: 'running', progress_text: '第 2/3 段' }),
    ticket('allocation_suggest', { id: 72, status: 'queued' }),
    ticket('speech_transcribe', { id: 73, status: 'failed', error_message: '录音服务暂时中断' }),
    ticket('speech_transcribe', { id: 74, meeting_id: null, status: 'succeeded', title: '录音转写 · 物流排班.m4a' }),
  ]
  try {
    queue.value = { active_count: 2, tasks: jobs }
    const html = await render('TaskQueue', (name, s) => { if (name === 'TaskQueue') s.open = true })
    for (const label of ['排队中', '进行中', '第 2/3 段', '已完成', '失败', '录音服务暂时中断', '物流排班.m4a']) assert.ok(html.includes(label), label)
    assert.match(html, /class="queue-count">2</)
    assert.deepEqual(jobs.map(job => taskLocation(job)?.query), [
      { tab: undefined, task: '71' }, { tab: 'projects', task: '72' }, { tab: 'audio', task: '73' }, undefined,
    ])
  } finally { queue.value = { active_count: 0, tasks: [] } }
})

test('会议录音在入队前被判为损坏时提示重选，保留会议且不轮询任务', async () => {
  const calls = []
  respond = ({ url, params, data }) => {
    calls.push(url)
    assert.equal(params.background, true)
    assert.equal(data.get('file').name, '站点巡检.m4a')
    return { code: 42200, message: '录音文件内容无效' }
  }
  globalThis.window = { clearTimeout }
  try {
    const html = await render('AudioProofreadPanel', async (name, s) => {
      if (name !== 'AudioProofreadPanel') return
      s.loading = false
      await s.select(new File(['无效文件头'], '站点巡检.m4a'), 15)
      await s.transcribe()
      assert.equal(s.file, null); assert.equal(s.retryId, undefined)
    }, { meetingId: 2 })
    assert.match(html, /请重新选择有效的录音文件/); assert.deepEqual(calls, ['/v1/meetings/2/audio'])
  } finally { delete globalThis.window }
})

test('离开页面后可按后台编号重新接回任务，读到进行中进度后再取最终结果', async () => {
  const { effectScope } = await import('vue')
  const { useBackgroundTask } = await vite.ssrLoadModule('/src/utils/backgroundTasks.ts')
  const task = ticket('allocation_suggest'), allocations = { allocations: [], stale_items: [] }
  const session = new Map()
  const original = Object.getOwnPropertyDescriptor(globalThis, 'sessionStorage')
  Object.defineProperty(globalThis, 'sessionStorage', { configurable: true, value: {
    setItem: (k, v) => session.set(k, v), getItem: k => session.get(k), removeItem: k => session.delete(k),
  } })
  const first = effectScope(), second = effectScope()
  try {
    const leaving = first.run(() => useBackgroundTask('allocation_suggest', 2))
    // 入队网络响应可能在卸载后才到，此时仍要记下编号，避免再次提交。
    first.stop()
    assert.equal(await leaving.follow(task), undefined)
    let reads = 0
    respond = ({ method, url }) => {
      assert.equal(method, 'get'); assert.equal(url, '/v1/background-tasks/71')
      return { code: 0, data: ++reads === 1 ? { ...task, status: 'running', progress_text: '正在核对项目条目' } : success(task, allocations) }
    }
    const returning = second.run(() => useBackgroundTask('allocation_suggest', 2))
    assert.equal(returning.pending(), task.id)
    const completion = returning.follow(returning.pending())
    await new Promise(resolve => setImmediate(resolve))
    assert.equal(returning.progress.value, '正在核对项目条目')
    assert.deepEqual(await completion, allocations)
    returning.forget(task.id); assert.equal(returning.pending(), undefined)
  } finally {
    second.stop()
    if (original) Object.defineProperty(globalThis, 'sessionStorage', original)
    else delete globalThis.sessionStorage
  }
})

test('过时结论与任务按项目、条目和原会议处置，历史保留来源与快照', async () => {
  const row = { id: 91, event_ids: [91, 104, 97], project_id: 9, project_name: '电站轮检', entity_type: 'task', entity_id: 4, code: 'T-004',
    title: '核对电表', source_meeting_id: 18, source_meeting_title: '值班交接', action_kind: 'created' }
  const calls = [], updates = []
  respond = ({ method, url, data }) => { calls.push([method, url, JSON.parse(data)]); return { code: 0, data: { stale_items: [] } } }
  for (const decision of ['keep', 'withdraw']) {
    const item = decision === 'keep' ? row : { ...row, entity_type: 'conclusion', code: 'C-004', action_kind: 'updated' }
    const html = await render('StaleItems', (name, s) => name === 'StaleItems' && s.resolve(item, decision),
      { items: [item], onRefresh: value => updates.push(value) })
    assert.ok(html.includes(item.code) && html.includes(item.source_meeting_title))
    assert.match(html, /涉及 3 次修改/)
    assert.ok(html.includes(item.action_kind === 'created' ? '旧版纪要新建' : '旧版纪要推进'))
    assert.deepEqual(calls.at(-1), ['post', '/v1/projects/9/stale-items:resolve', { entity_type: item.entity_type, entity_id: 4, source_meeting_id: 18, decision, expected_event_ids: [91, 104, 97] }])
  }
  assert.deepEqual(updates, [{ stale_items: [] }, { stale_items: [] }])
  assert.doesNotMatch(await render('StaleItems', () => {}, { items: [] }), /待核对的过时项目条目/)
  const html = await render('ProjectEvents', () => {}, { events: ['keep', 'withdraw'].map((d, i) => ({
    ...event, id: i + 1, action: d + '_stale_item', source_kind: 'manual', before_snapshot: { status: 'done' }, after_snapshot: { status: i ? 'todo' : 'done' },
  })) })
  for (const label of ['确认保留旧条目', '撤回过时条目', '已完成', '未开始', '相关会议']) assert.ok(html.includes(label), label)
})

test('项目详情和会议归属处置旧条目时核对整组来源，冲突后手动刷新不重试、不丢草稿', async () => {
  const old = { id: 2, event_ids: [2, 5], entity_id: 4, entity_type: 'task', project_id: 2, source_meeting_id: 9,
    title: '旧名单', project_name: '交接', source_meeting_title: '例会', code: 'T-004', action_kind: 'created' }
  for (const [page, ids] of [['ProjectDetailView', [3, 5]], ['AllocationPanel', [2, 5, 8]], ['AllocationPanel', [2]], ['ProjectDetailView', []]]) {
    const shown = ids.length ? old : { ...old, event_ids: undefined }
    const failFirstRead = ids.length === 1
    let failed = false
    let parent, actions
    const writes = []
    respond = config => {
      if (config.method === 'post') {
        writes.push(JSON.parse(config.data))
        return versionConflict(config, 40903)
      }
      if (failFirstRead && writes.length && !failed && config.url.endsWith('/allocations')) {
        failed = true
        throw new Error('暂时无法连接')
      }
      const stale_items = !writes.length ? [shown] : ids.length ? [{ ...old, event_ids: ids, title: '新名单' }] : []
      if (config.url.endsWith('/allocations')) return { code: 0, data: { stale_items, minutes_revision: 1, allocation_revision: 2,
        allocations: [{ minutes_item_id: 6, content: '另一条结论', item_type: 'conclusion', source_refs: [] }] } }
      if (config.url.endsWith('/projects/2')) return { code: 0, data: { id: 2, name: '交接', meetings: [], stale_items } }
      return { code: 0, data: [] }
    }
    const html = await render(page, async (name, s) => {
      if (name === page) {
        parent = s
        await s.load()
        if (page === 'AllocationPanel') {
          s.changeDecision(s.rows[0], 'assign_new')
          s.choices[6].newProject.name = '保留手填草稿'
        }
      }
      if (name === 'StaleItems') {
        actions = s
        await s.resolve(shown, page === 'AllocationPanel' ? 'keep' : 'withdraw')
        await s.resolve(shown, 'withdraw')
      }
    }, { meetingId: 9 })
    assert.equal(html.match(/role="alert"/g)?.length, 1)
    assert.match(html, /来源.*重新核对.*读取最新条目/s)
    assert.doesNotMatch(html, /40903|event_ids/)
    assert.equal(writes.length, 1)
    assert.deepEqual(writes[0].expected_event_ids, shown.event_ids)
    actions.refresh()
    await new Promise(resolve => setImmediate(resolve))
    if (failFirstRead) {
      assert.ok(parent.conflict && parent.reloadNeeded)
      assert.equal(parent.choices[6].newProject.name, '保留手填草稿')
      await parent.load()
      assert.equal(parent.conflict, false)
    }
    const fresh = (parent.project ?? parent.data).stale_items
    assert.deepEqual(fresh.map(row => row.event_ids), ids.length ? [ids] : [])
    if (parent.data) assert.equal(parent.choices[6].newProject.name, '保留手填草稿')
    assert.equal(writes.length, 1)
  }
})

test('会议改期后逐条确认，原先已人工确认且未改字段也要保存，只解除该条提醒', async () => {
  const rows = [12, 13].map(id => ({ id, item_type: 'action_item', confirmation_source: 'manual_confirmed',
    confidence: id === 12 ? 100 : 94, evidence_status: 'manual', review_hint: null, source_refs: [], status: 'open',
    content: '复核工期' + id, owner: null, due_time_display: '明天下午' }))
  const warnings = rows.map(row => ({ item_id: row.id, content: row.content, suggested_due_display: '周五下午' }))
  const minutes = { ...savedCopy, action_items: rows, date_change_warnings: warnings }
  let page, editor
  const patches = []
  respond = ({ data }) => {
    const patch = JSON.parse(data)
    patches.push(patch)
    return { code: 0, data: { ...minutes, revision_no: 8, date_change_warnings: [warnings[1]] } }
  }
  await render('MeetingWorkbenchView', (name, s) => {
    if (name === 'MeetingWorkbenchView') {
      page = s; s.loading = false; s.meeting = textMeeting; s.acceptMinutes(minutes)
    }
    if (name === 'MinutesEditor') editor = s
  })
  editor.enter(12); editor.confirm(12)
  assert.equal(page.dirty, true)
  assert.equal(patches.length, 0)
  assert.equal(await page.save(), true)
  assert.deepEqual(patches, [{ revision_no: 7, items: [{ id: 12, confirm: true }] }])
  assert.deepEqual(page.minutes.date_change_warnings, [warnings[1]])
  assert.equal(page.dirty, false)
})

test('仅建会直接展示生成入口，修改会议日期显示建议，关闭提醒保留纪要草稿', async () => {
  const calls = []
  respond = ({ url }) => { calls.push(url); return { code: 0, data: url.endsWith('/document') ? originalDoc : { ...textMeeting, has_minutes: false } } }
  const empty = await render('MeetingWorkbenchView', (name, s) => name === 'MeetingWorkbenchView' && s.openWorkbench())
  assert.match(empty, /尚无已保存纪要/); assert.deepEqual(calls, ['/v1/meetings/2', '/v1/meetings/2/document'])
  const warning = { item_id: 12, content: '复查气压', due_date_raw: '明日下午', current_due_display: '12月5日下午', suggested_due_display: '12月7日下午' }
  const minutes = { id: 10, revision_no: 3, status: 'saved', document_id: 5, summary: '检修记录', summary_source_refs: [], conclusions: [], action_items: [], pending_items: [] }
  let view
  respond = ({ url, method }) => {
    calls.push(method + ' ' + url)
    return { code: 0, data: { ...minutes, date_change_warnings: url.endsWith(':dismiss-date-warnings') ? [] : [warning] } }
  }
  const html = await render('MeetingWorkbenchView', async (name, s) => {
    if (name !== 'MeetingWorkbenchView') return
    view = s; s.loading = false; s.meeting = textMeeting; s.acceptMinutes(minutes)
    await s.meetingSaved({ ...textMeeting, meeting_date: '2026-12-06' })
  })
  for (const value of [warning.content, warning.due_date_raw, warning.current_due_display, warning.suggested_due_display, '定位编辑']) assert.ok(html.includes(value), value)
  view.draft.summary = '手填检修结论'; await view.dismissWarnings()
  assert.equal(calls.at(-1), 'post /v1/meetings/2/minutes:dismiss-date-warnings')
  assert.deepEqual(view.minutes.date_change_warnings, []); assert.equal(view.draft.summary, '手填检修结论')
})

test('编辑冲突时保留手填字段，读取新版后合并他人修改，按新版本提交', async () => {
  const item = { id: 4, title: '切换主泵', owner: '张工', status: 'todo', revision_no: 2 }
  const latest = { ...item, status: 'in_progress', revision_no: 3 }, writes = []
  respond = ({ method, data }) => {
    if (method === 'get') return { code: 0, data: [latest] }
    writes.push(JSON.parse(data))
    return writes.length === 1 ? { code: 40901, message: '版本已更新' } : { code: 0, data: {} }
  }
  let dialog
  const html = await render('ProjectItemDialog', async (name, s) => {
    if (name !== 'ProjectItemDialog') return
    dialog = s; s.fields.owner = '何工'; assert.equal(await s.save(), false)
  }, { projectId: 9, kind: 'task', item })
  assert.match(html, /重新读取最新内容/); assert.equal(dialog.fields.owner, '何工')
  await dialog.reloadItem()
  assert.equal(dialog.fields.owner, '何工'); assert.equal(dialog.fields.status, 'in_progress')
  assert.equal(await dialog.save(), true)
  assert.deepEqual(writes, [{ owner: '何工', expected_revision: 2 }, { owner: '何工', expected_revision: 3 }])
})

test('项目和条目编辑共用离开保护，取消保留草稿，保存失败留在原页', async () => {
  const { decision, answer } = await vite.ssrLoadModule('/src/utils/decisions.ts')
  await render('ProjectDetailView', async (name, s) => {
    if (name !== 'ProjectDetailView') return
    for (const key of ['projectForm', 'itemForm']) {
      s[key] = { dirty: true, busy: false, save: async () => false }
      for (const [choice, allowed] of [['cancel', false], ['accept', false], ['discard', true]]) {
        const leaving = s.mayClose()
        assert.match(decision.value.title, /未保存/)
        answer(choice); assert.equal(await leaving, allowed)
      }
      s[key] = undefined
    }
  })
})

test('保存后离开时，跨页签显示归属缺项与纪要错误', async () => {
  let revealed, scrolled
  await render('MeetingWorkbenchView', async (name, s) => {
    if (name !== 'MeetingWorkbenchView') return
    s.allocation = { dirty: true, save: async () => false, revealError: () => { revealed = s.tab } }
    assert.equal(await s.saveBeforeLeave(), false)
    assert.equal(revealed, 'projects')
    s.allocation = undefined
    s.loading = false
    s.acceptMinutes({ id: 2, status: 'saved', revision_no: 1, summary: '原摘要', summary_source_refs: [], action_items: [], pending_items: [], conclusions: [] })
    s.draft.summary = ''
    s.errorBanner = { querySelector: () => null, focus() {}, scrollIntoView() { scrolled = s.tab } }
    assert.equal(await s.saveBeforeLeave(), false)
    assert.equal(scrolled, 'minutes')
    assert.match(s.error, /摘要不能为空/)
  }, {}, '/meetings/2')
})

test('归属提交已成功时，后续项目刷新失败仍可离开', async () => {
  const row = { minutes_item_id: 8, content: '复核泵房停机时间', item_type: 'conclusion', source_refs: [] }
  const result = { minutes_revision: 1, allocation_revision: 1, allocations: [row] }
  let confirmed = false, failRefresh
  respond = ({ url }) => {
    if (url.endsWith(':confirm')) { confirmed = true; return { code: 0, data: { ...result, allocation_revision: 2 } } }
    if (url.endsWith('/projects') && confirmed) { failRefresh = true; return { code: 50301, message: '稍后重试' } }
    if (url.endsWith('/projects')) return { code: 0, data: [] }
    return { code: 0, data: result }
  }
  await render('AllocationPanel', async (name, s) => {
    if (name !== 'AllocationPanel') return
    await s.load()
    s.changeDecision(row, 'assign_new'); s.choices[8].newProject.name = '机组维护'
    assert.equal(await s.confirm(true), true)
    assert.deepEqual(s.changed, [])
    await new Promise(resolve => setImmediate(resolve))
    assert.ok(failRefresh)
    assert.equal(s.reloadNeeded, true)
    assert.match(s.error, /归属已保存，列表刷新失败/)
  }, { meetingId: 2 })
})

test('队列导航取消时保留抽屉，成功到达或已经位于目标页时关闭', async () => {
  await render('TaskQueue', async (name, s) => {
    if (name !== 'TaskQueue') return
    s.open = true
    const allow = s.router.beforeEach(() => false)
    const task = ticket('minutes_generate')
    await s.visit(task)
    assert.equal(s.open, true)
    allow()
    await s.visit(task)
    assert.equal(s.open, false); assert.equal(s.router.currentRoute.value.path, '/meetings/2')
    s.open = true
    await s.visit(task)
    assert.equal(s.open, false)
  })
})

test('逐字稿读取失败和录音校验失败均清空选择器，可重选同名文件', async () => {
  const modelValue = { mode: 'file', file: null, text: '', fileError: '', fileText: '', reading: false }
  await render('TranscriptInput', async (name, s) => {
    if (name !== 'TranscriptInput') return
    const input = { value: '巡检.txt', files: [new File([Uint8Array.of(255)], '巡检.txt')] }
    await s.selectFile({ target: input }); assert.equal(input.value, ''); assert.match(s.form.fileError, /UTF-8/)
    input.files = [new File(['完成检查'], '巡检.txt')]
    await s.selectFile({ target: input }); assert.equal(s.form.fileText, '完成检查'); assert.equal(s.form.fileError, '')
  }, { modelValue })
  await render('AudioFileInput', async (name, s) => {
    if (name !== 'AudioFileInput') return
    const input = { value: '巡检.mp3', files: [new File([], '巡检.mp3')] }
    await s.select({ target: input }); assert.equal(input.value, ''); assert.match(s.error, /文件为空/)
    input.value = '巡检.mp3'; s.fileInput = input
    s.resetFileInput(); assert.equal(input.value, '')
  })
})

test('录音校对保存后回读失败，保留新版正文，只显示一次确认结果', async () => {
  globalThis.window = { clearTimeout }
  const job = { id: 9, raw_text: '设备交付。', raw_segments_json: [], status: 'pending_review' }
  respond = ({ url }) => url.endsWith(':confirm') ? { code: 0, data: { ...originalDoc, raw_text: job.raw_text } } : { code: 50301 }
  try {
    const html = await render('AudioProofreadPanel', async (name, s) => {
      if (name !== 'AudioProofreadPanel') return
      s.sync(job); s.loading = false
      assert.equal(await s.confirm(), true); assert.equal(s.message, '')
      assert.equal(s.job.confirmed_document_id, originalDoc.id)
    }, { meetingId: 2 })
    assert.equal(html.match(/role="alert"/g)?.length, 1)
    assert.equal(html.match(/校对稿已保存为原文第 1 版/g)?.length, 1)
  } finally { delete globalThis.window }
})

test('编辑主题或分钟时间后按回读版本保存草稿，发现并发修改时保留原基准', async () => {
  const base = { id: 4, status: 'saved', revision_no: 5, summary: '会议主题：例会\n会议时间：2026-12-03 09:00\n初稿',
    summary_source_refs: [], conclusions: [], action_items: [], pending_items: [] }
  for (const [change, concurrent, offline] of [[{ title: '交接会' }, false], [{ meeting_hour: '10:37' }, false],
    [{ title: '交接会' }, true], [{ meeting_hour: '10:56' }, false, true]]) {
    const meeting = { ...textMeeting, ...change }
    const fresh = { ...base, revision_no: concurrent ? 7 : 6,
      summary: '会议主题：' + meeting.title + '\n会议时间：' + meeting.meeting_date + ' ' + meeting.meeting_hour + '\n初稿' }
    let patch, reads = 0
    respond = ({ method, data }) => {
      if (method === 'get' && ++reads === 1 && offline) return { code: 50301 }
      if (method === 'patch') patch = JSON.parse(data)
      return { code: 0, data: fresh }
    }
    await render('MeetingWorkbenchView', async (name, s) => {
      if (name !== 'MeetingWorkbenchView') return
      s.loading = false; s.meeting = textMeeting; s.acceptMinutes({ ...base })
      s.draft.summary += '，保留这次编辑'
      await s.meetingSaved(meeting)
      assert.ok(s.draft.summary.endsWith('，保留这次编辑'))
      if (offline) assert.match(s.error, /暂时无法刷新纪要/)
      if (concurrent) { assert.equal(s.minutes.revision_no, 5); assert.equal(s.errorCode, 40901) }
      else {
        assert.equal(await s.save(), true)
        assert.deepEqual(patch, { revision_no: 6, summary: fresh.summary + '，保留这次编辑' })
      }
    })
  }
})

test('项目新建和改名在提交时遇到重名只提示一次，录音校对提示仍按会议场景显示', async () => {
  const { errorText, projectNameErrorText, ApiError } = await vite.ssrLoadModule('/src/api/client.ts')
  const conflict = new ApiError(409, 40905, '操作冲突')
  assert.match(projectNameErrorText(conflict), /同名项目/)
  assert.match(errorText(conflict), /录音校对/)
  respond = () => ({ code: 40905, message: '项目重名' })
  for (const project of [undefined, { id: 5, name: '原排期' }]) {
    const html = await render('ProjectEditDialog', async (name, s) => {
      if (name !== 'ProjectEditDialog') return
      s.name = '夜班排期'
      assert.equal(await s.save(), false)
    }, { projects: [], project })
    assert.equal(html.match(/role="alert"/g)?.length, 1)
    assert.match(html, /已有同名项目/)
    assert.doesNotMatch(html, /录音校对|40905/)
  }
})

test('保存后离开遇到处理中会提示，连续定位失败仅响应最后一次后退恢复', async () => {
  const { decision, answer } = await vite.ssrLoadModule('/src/utils/decisions.ts')
  await render('MeetingWorkbenchView', async (name, s) => {
    if (name !== 'MeetingWorkbenchView') return
    s.operation = 'save'; s.loading = false
    const result = s.saveBeforeLeave()
    assert.match(decision.value.title, /正在处理/); answer('accept')
    assert.equal(await result, false)
    s.operation = ''
    const events = new EventTarget(), signals = []
    window.history = { state: { current: '/projects/7' } }
    window.addEventListener = (type, fn, options) => {
      signals.push(options.signal)
      events.addEventListener(type, fn, options)
    }
    s.revealFailedTab('projects')
    s.revealFailedTab('minutes')
    assert.equal(signals[0].aborted, true); assert.equal(signals[1].aborted, false)
    events.dispatchEvent(new Event('popstate')); await nextTick()
    assert.equal(s.tab, 'minutes')
  }, {}, '/meetings/2')
})

const savedCopy = { status: 'saved', id: 3, document_id: 4, revision_no: 7, summary: '交接安排', summary_source_refs: [],
  action_items: [], pending_items: [], conclusions: [] }
const freshDoc = { ...originalDoc, id: 9, version: 3, raw_text: '周二交接' }
const freshCopy = { ...savedCopy, revision_no: 8, document_id: 9, summary: '交接日期改为周二' }

// 模拟另一窗口保存后的真实 HTTP 冲突，不能直接拿错误包中的编号覆盖本地依据。
function versionConflict(config, code = 40901, data = { document_id: 9, revision_no: 8 }) {
  throw new axios.AxiosError('Conflict', 'ERR_BAD_REQUEST', config, null, {
    status: 409, headers: {}, data: { code, message: '版本已更新', data },
  })
}

test('两个编辑窗口分别保存会议主题和参会人，只核对各自修改的字段', async () => {
  const writes = [], saved = [], dialogs = []
  let server = textMeeting
  respond = ({ method, url, data }) => {
    assert.equal(method, 'patch'); assert.equal(url, '/v1/meetings/2')
    const patch = JSON.parse(data)
    writes.push(patch)
    server = { ...server, title: patch.title ?? server.title, participants: patch.participants ?? server.participants }
    return { code: 0, data: server }
  }
  for (let i = 0; i < 2; i++) {
    await render('MeetingDialog', (name, s) => {
      if (name === 'MeetingDialog') dialogs.push(s)
    }, { meeting: textMeeting, onSaved: value => saved.push(value) })
  }
  dialogs[0].title = ' 交接会 '
  dialogs[1].participants = '张工、陈工, 张工'
  assert.equal(await dialogs[0].submit('close'), true)
  assert.equal(await dialogs[1].submit('close'), true)
  assert.deepEqual(writes, [
    { title: '交接会', expected_title: '例会' },
    { participants: ['张工', '陈工'], expected_participants: [] },
  ])
  assert.equal(saved[1].title, '交接会')
  assert.deepEqual(saved[1].participants, ['张工', '陈工'])
})

test('两个窗口同改参会人时保留手填名单，在原弹窗对照最新会议后合并保存', async () => {
  const original = { ...textMeeting, participants: ['张工'], projects: [] }
  const writes = []
  let server = original, first, dialog, page
  respond = config => {
    assert.equal(config.method, 'patch')
    const patch = JSON.parse(config.data)
    writes.push(patch)
    if (JSON.stringify(patch.expected_participants) !== JSON.stringify(server.participants)) {
      return versionConflict(config, 40901, { meeting: server })
    }
    server = { ...server, participants: patch.participants }
    return { code: 0, data: server }
  }
  await render('MeetingDialog', (name, s) => {
    if (name === 'MeetingDialog') first = s
  }, { meeting: original })
  const html = await render('MeetingWorkbenchView', async (name, s) => {
    if (name === 'MeetingWorkbenchView') {
      page = s; s.loading = false; s.meeting = original; s.editInfo = true
    }
    if (name !== 'MeetingDialog') return
    dialog = s
    first.participants = '张工、陈工'
    s.participants = '张工， 李工'
    assert.equal(await first.submit('close'), true)
    assert.equal(await s.submit('close'), false)
    assert.equal(s.participants, '张工， 李工')
    assert.ok(s.dirty && page.editInfo)
    assert.deepEqual(page.meeting.participants, ['张工', '陈工'])
  })
  assert.equal(html.match(/role="alert"/g)?.length, 1)
  assert.match(html, /最新会议信息.*例会.*2026-12-03 09:00.*张工、陈工/s)
  assert.equal(writes.length, 2)
  dialog.participants = '张工、陈工、李工'
  assert.equal(await dialog.submit('close'), true)
  assert.equal(page.editInfo, false)
  assert.deepEqual(writes, [
    { participants: ['张工', '陈工'], expected_participants: ['张工'] },
    { participants: ['张工', '李工'], expected_participants: ['张工'] },
    { participants: ['张工', '陈工', '李工'], expected_participants: ['张工', '陈工'] },
  ])
})

test('编辑会议冲突缺少最新内容时可重试，列表同步更新，日期和时分分别核对', async () => {
  const meeting = { ...textMeeting, meeting_datetime: '2026-12-03T09:00', projects: [] }
  const latest = { ...meeting, title: '新版主题', meeting_datetime: '2026-12-04T12:35', meeting_date: '2026-12-04', meeting_hour: '12:35' }
  const writes = []
  let reads = 0, list
  respond = config => {
    if (config.method === 'get') {
      if (config.url.endsWith('/meetings')) return { code: 0, data: [latest] }
      return ++reads === 1 ? { code: 50301 } : { code: 0, data: latest }
    }
    writes.push(JSON.parse(config.data))
    if (writes.length === 1) return versionConflict(config, 40901, {})
    return { code: 0, data: { ...latest, meeting_datetime: '2026-12-07T10:15', meeting_date: '2026-12-07', meeting_hour: '10:15' } }
  }
  await render('MeetingsView', async (name, s) => {
    if (name === 'MeetingsView') {
      list = s; s.loading = false; s.meetings = [meeting]; s.editing = meeting
    }
    if (name !== 'MeetingDialog') return
    s.hour = '10:15'
    assert.equal(await s.submit('close'), false)
    assert.equal(s.hour, '10:15')
    assert.match(s.failure, /重新读取/)
    assert.equal(await s.submit('close'), false)
    assert.equal(writes.length, 1)
    await s.reviewMeeting()
    assert.equal(list.meetings[0].title, '新版主题')
    assert.equal(list.editing.meeting_hour, '12:35')
    assert.deepEqual([s.title, s.date, s.hour], ['新版主题', '2026-12-04', '10:15'])
    s.date = '2026-12-07'
    assert.equal(await s.submit('close'), true)
  })
  assert.deepEqual(writes, [
    { meeting_hour: '10:15', expected_meeting_hour: '09:00' },
    { meeting_hour: '10:15', expected_meeting_hour: '12:35', meeting_date: '2026-12-07', expected_meeting_date: '2026-12-04' },
  ])
})

test('原文替换冲突只在弹窗提示，读取失败和重试都保留原文与纪要草稿', async () => {
  const { answer } = await vite.ssrLoadModule('/src/utils/decisions.ts')
  let view, review, offline = true
  const writes = []
  respond = config => {
    if (config.url.endsWith('/documents')) {
      writes.push(JSON.parse(config.data))
      if (writes.length === 1) versionConflict(config)
      return { code: 0, data: { ...freshDoc, id: 10 } }
    }
    if (config.url.endsWith('/minutes') && offline) return { code: 50301 }
    return { code: 0, data: config.url.endsWith('/document') ? freshDoc : freshCopy }
  }
  const html = await render('MeetingWorkbenchView', async (name, s) => {
    if (name === 'MeetingVersionReview') review = s
    if (name !== 'MeetingWorkbenchView') return
    view = s
    s.loading = false; s.meeting = { ...textMeeting }; s.latest = originalDoc; s.acceptMinutes({ ...savedCopy })
    s.draft.summary = '手改摘要'
    s.editDocument()
    s.docSource.text = '手改原文'
    const save = s.saveDocument()
    answer('accept')
    assert.equal(await save, false)
    assert.ok(s.docEditor && s.docConflict)
    assert.equal(s.error, ''); assert.equal(s.canSaveDocument, false)
  })
  assert.equal(html.match(/role="alert"/g)?.length, 1)
  assert.match(html, /手改原文.*读取最新原文和纪要/s)
  await review.read()
  assert.equal(review.readState, 'failed')
  assert.ok(view.docConflict)
  assert.equal(view.latest.id, 5)
  offline = false
  await review.read()
  assert.equal(view.latest.id, 9)
  assert.equal(view.minutes.revision_no, 7)
  assert.equal(view.draft.summary, '手改摘要')
  assert.equal(view.docSource.text, '手改原文')
  assert.equal(writes.length, 1)
  const retry = view.saveDocument()
  answer('accept')
  assert.equal(await retry, true)
  assert.deepEqual(writes, [[5, 7], [9, 8]].map(([expected_document_id, expected_revision_no]) =>
    ({ expected_document_id, expected_revision_no, raw_text: '手改原文', confirm_overwrite: true })))
})

test('录音重校覆盖仍校验生效原文，冲突保留校对稿和姓名，建会草稿不附版本', async () => {
  const { decision, answer } = await vite.ssrLoadModule('/src/utils/decisions.ts')
  const job = { id: 12, raw_text: '说话人 1：下周交接。', raw_segments_json: [], status: 'pending_review' }
  const writes = []
  let panel, review
  globalThis.window = { clearTimeout }
  try {
    respond = config => {
      if (config.url.endsWith(':confirm')) {
        writes.push(JSON.parse(config.data))
        if (writes.length === 1) return { code: 40908 }
        return versionConflict(config)
      }
      return { code: 0, data: config.url.endsWith('/document') ? freshDoc : freshCopy }
    }
    const html = await render('AudioProofreadPanel', async (name, s) => {
      if (name === 'MeetingVersionReview') review = s
      if (name !== 'AudioProofreadPanel') return
      panel = s
      s.sync(job); s.loading = false; s.names['说话人 1'] = '陈晨'
      s.finalText = '说话人 1：周五交接。'
      const save = s.confirm()
      await new Promise(resolve => setImmediate(resolve))
      assert.ok(decision.value); answer('accept')
      assert.equal(await save, false)
      assert.equal(s.finalText, '陈晨：周五交接。')
      assert.equal(s.names['说话人 1'], '陈晨')
    }, { meetingId: 2, latest: originalDoc })
    assert.equal(html.match(/role="alert"/g)?.length, 1)
    assert.match(html, /读取最新原文和纪要/)
    await review.read()
    assert.equal(panel.finalText, '陈晨：周五交接。')
    assert.equal(await panel.confirm(), false)
    assert.deepEqual(writes.map(w => [w.expected_document_id, w.expected_revision_no, w.confirm_overwrite]),
      [[5, 0, undefined], [5, 0, true], [9, 8, undefined]])
    await render('AudioProofreadPanel', (name, s) => {
      if (name !== 'AudioProofreadPanel') return
      s.sync(job)
      assert.ok(!('expected_document_id' in s.draftProof()))
      assert.ok(!('expected_revision_no' in s.draftProof()))
    })
  } finally { delete globalThis.window }
})

const unchangedDoc = { ...originalDoc, id: 1 }
const firstMinutes = { ...savedCopy, document_id: 1, revision_no: 1 }
const updatedSummary = { ...firstMinutes, revision_no: 2, summary: '其他窗口修改的摘要' }

test('另一窗口只保存摘要时，替换原文保留输入，核对后按纪要第 2 版重试', async () => {
  const { answer } = await vite.ssrLoadModule('/src/utils/decisions.ts')
  const writes = []
  let view, review
  respond = config => {
    if (config.url.endsWith('/documents')) {
      const body = JSON.parse(config.data)
      writes.push(body)
      if (body.expected_revision_no !== 2) return versionConflict(config, 40901, { revision_no: 2 })
      return { code: 0, data: freshDoc }
    }
    return { code: 0, data: config.url.endsWith('/document') ? unchangedDoc : updatedSummary }
  }
  const html = await render('MeetingWorkbenchView', async (name, s) => {
    if (name === 'MeetingVersionReview') review = s
    if (name !== 'MeetingWorkbenchView') return
    view = s
    s.loading = false; s.meeting = { ...textMeeting }; s.latest = unchangedDoc; s.acceptMinutes({ ...firstMinutes })
    s.editDocument(); s.docSource.text = '窗口一的原文草稿'
    const save = s.saveDocument()
    answer('accept')
    assert.equal(await save, false)
    assert.ok(s.docEditor && s.docConflict)
    assert.equal(s.minutes.revision_no, 1)
  })
  assert.equal(html.match(/role="alert"/g)?.length, 1)
  assert.deepEqual(writes.map(w => [w.expected_document_id, w.expected_revision_no]), [[1, 1]])
  await review.read()
  assert.equal(view.minutes.summary, updatedSummary.summary)
  assert.equal(view.docSource.text, '窗口一的原文草稿')
  assert.equal(writes.length, 1)
  const retry = view.saveDocument()
  answer('accept')
  assert.equal(await retry, true)
  assert.deepEqual(writes[1], { ...writes[0], expected_revision_no: 2 })
})

test('另一窗口只保存摘要时，录音覆盖校验纪要版本，核对后保留校对稿再确认', async () => {
  const { decision, answer } = await vite.ssrLoadModule('/src/utils/decisions.ts')
  const job = { id: 12, raw_text: '本周交接。', raw_segments_json: [], status: 'pending_review' }
  const writes = []
  let panel, review
  respond = config => {
    if (config.url.endsWith(':confirm')) {
      const body = JSON.parse(config.data)
      writes.push(body)
      if (!body.confirm_overwrite) return { code: 40908 }
      if (body.expected_revision_no !== 2) return versionConflict(config, 40901, { revision_no: 2 })
      return { code: 0, data: freshDoc }
    }
    if (config.url.endsWith('/12')) return { code: 0, data: { ...job, status: 'confirmed', final_text: '周二交接' } }
    return { code: 0, data: config.url.endsWith('/document') ? unchangedDoc : updatedSummary }
  }
  async function overwrite() {
    const request = panel.confirm()
    await new Promise(resolve => setImmediate(resolve))
    assert.ok(decision.value); answer('accept')
    return request
  }
  const html = await render('MeetingWorkbenchView', async (name, s) => {
    if (name === 'MeetingWorkbenchView') {
      s.loading = false; s.meeting = { ...textMeeting }; s.latest = unchangedDoc; s.acceptMinutes({ ...firstMinutes })
      s.audioOpened = true
    }
    if (name === 'MeetingVersionReview') review = s
    if (name !== 'AudioProofreadPanel') return
    panel = s
    s.sync(job); s.loading = false; s.finalText = '周二交接'
    assert.equal(await overwrite(), false)
    assert.ok(s.conflict)
    assert.equal(s.finalText, '周二交接')
  })
  assert.equal(html.match(/role="alert"/g)?.length, 1)
  assert.deepEqual(writes.map(w => [w.expected_document_id, w.expected_revision_no]), [[1, 1], [1, 1]])
  await review.read()
  assert.equal(review.copy.summary, updatedSummary.summary)
  assert.equal(panel.finalText, '周二交接')
  assert.equal(writes.length, 2)
  globalThis.window = { clearTimeout }
  try { assert.equal(await overwrite(), true) } finally { delete globalThis.window }
  assert.deepEqual(writes.slice(2), writes.slice(0, 2).map(body => ({ ...body, expected_revision_no: 2 })))
})

test('重生成三个范围均按生效原文和已保存纪要校验，冲突留在弹窗，核对后才按新版本提交', async () => {
  const { generateMinutes } = await vite.ssrLoadModule('/src/api/stage1.ts')
  for (const scope of ['all', 'summary', 'items']) {
    let view, review
    const requests = []
    respond = config => {
      if (config.url.endsWith(':generate')) {
        requests.push([config.params.background, JSON.parse(config.data)])
        return versionConflict(config)
      }
      return { code: 0, data: config.url.endsWith('/document') ? freshDoc : freshCopy }
    }
    const html = await render('MeetingWorkbenchView', async (name, s) => {
      if (name === 'MeetingVersionReview') review = s
      if (name !== 'MeetingWorkbenchView') return
      view = s
      s.loading = false; s.meeting = { ...textMeeting }; s.latest = originalDoc; s.acceptMinutes(savedCopy)
      if (scope === 'items') s.draft.summary = '未保存的手写摘要'
      await s.openRegenerate(scope)
      s.guidance = '  标出改期原因  '
      await s.confirmRegenerate()
      assert.ok(s.regenerateOpen && s.regenerateConflict)
      assert.equal(s.guidance, '  标出改期原因  ')
      assert.equal(s.regenerateScope, scope)
      assert.equal(s.error, '')
      await s.confirmRegenerate()
      assert.equal(requests.length, 1)
    })
    assert.equal(html.match(/role="alert"/g)?.length, 1)
    assert.match(html, /标出改期原因.*读取最新原文和纪要/s)
    await review.read()
    if (scope === 'items') {
      assert.equal(view.minutes.revision_no, savedCopy.revision_no)
      assert.equal(view.draft.summary, '未保存的手写摘要')
    } else assert.equal(view.minutes.summary, freshCopy.summary)
    assert.equal(view.guidance, '  标出改期原因  ')
    assert.equal(requests.length, 1)
    await view.confirmRegenerate()
    const before = { mode: 'regenerate', scope, confirm_overwrite: true, guidance: '标出改期原因', expected_document_id: 5, expected_revision_no: 7 }
    const after = { ...before, expected_document_id: 9, expected_revision_no: 8 }
    await assert.rejects(generateMinutes(2, after, false), { code: 40901 })
    assert.deepEqual(requests, [[true, before], [true, after], [false, after]])
  }
})

test('上传文件替换原文时携带原文和纪要版本，首次建会不带版本', async () => {
  const { createMeeting, replaceDocument } = await vite.ssrLoadModule('/src/api/stage1.ts')
  const source = { file: new File(['周二交接'], '交接.txt') }
  const forms = []
  respond = ({ data }) => { forms.push(data); return { code: 0, data: {} } }
  await createMeeting(source, { title: '交接', meeting_datetime: '2026-12-03T09:00' })
  await replaceDocument(2, source, true, { expected_document_id: 5, expected_revision_no: 7 })
  assert.equal(forms[0].has('expected_document_id'), false)
  assert.equal(forms[0].has('expected_revision_no'), false)
  assert.equal(forms[1].get('expected_document_id'), '5')
  assert.equal(forms[1].get('expected_revision_no'), '7')
  assert.equal(forms[1].get('file').name, '交接.txt')
})

test('更新任务与结论按各自版本提交，归属冲突重读后保留整批草稿、共建项目和手填字段', async () => {
  const rows = [1, 2, 3, 4].map(id => ({ minutes_item_id: id, item_type: id === 1 ? 'action_item' : 'conclusion',
    content: '交接事项' + id, source_refs: [], confirmed_at: null }))
  const task = { id: 15, revision_no: 4, task_code: 'T-015', title: '核对数量', owner: '张工', status: 'todo' }
  const conclusion = { id: 15, revision_no: 10, conclusion_code: 'C-015', content: '先发样件' }
  for (const code of [40901, 40903]) {
    let panel, failRead = false
    const writes = []
    respond = config => {
      const { url, data } = config
      const fresh = writes.length > 0
      if (url.endsWith(':confirm')) {
        writes.push(JSON.parse(data))
        if (!fresh) return versionConflict(config, code)
        return { code: 0, data: { allocations: rows.map(r => ({ ...r, confirmed_at: '2026-12-12T01:00:00Z' })) } }
      }
      if (url.endsWith('/projects')) return { code: 0, data: [{ id: 8, name: '仓库交接' }] }
      if (url.endsWith('/tasks')) return { code: 0, data: [fresh ? { ...task, revision_no: 5, owner: '李工', status: 'done' } : task] }
      if (url.endsWith('/conclusions')) return failRead ? { code: 50301 } : { code: 0, data: [
        fresh ? { ...conclusion, revision_no: 11, content: '本周发样件' } : conclusion] }
      return { code: 0, data: { minutes_revision: fresh ? 3 : 2, allocation_revision: fresh ? 9 : 8, allocations: rows } }
    }
    const html = await render('AllocationPanel', async (name, s) => {
      if (name !== 'AllocationPanel') return
      panel = s
      await s.load()
      await s.selectProject(rows[0], 8); s.selectTarget(rows[0], 'update_task', 15)
      await s.selectProject(rows[1], 8); s.selectTarget(rows[1], 'update_conclusion', 15)
      s.choices[1].fields.owner = '陈工'
      s.choices[2].fields.note = '保留一套'
      s.changeDecision(rows[2], 'assign_new')
      s.choices[3].newProject.name = '样件验收'
      await s.selectProject(rows[3], s.choices[3].newProject.draft_key)
      s.choices[4].fields.note = '交接说明'
      const snapshot = JSON.stringify(s.choices)
      assert.equal(await s.confirm(), false)
      assert.equal(JSON.stringify(s.choices), snapshot)
      assert.equal(await s.confirm(), false)
      assert.equal(writes.length, 1)
    }, { meetingId: 2 })
    assert.equal(html.match(/role="alert"/g)?.length, 1)
    assert.match(html, /归属草稿已保留.*读取最新归属和项目条目/s)
    assert.deepEqual(writes[0].allocations.map(row => row.expected_target_revision), [4, 10, undefined, undefined])
    failRead = true; await panel.load()
    assert.ok(panel.conflict)
    assert.equal(panel.items[8].tasks[0].revision_no, 4)
    assert.equal(panel.choices[4].fields.note, '交接说明')
    failRead = false; await panel.load()
    assert.equal(panel.conflict, false)
    assert.equal(writes.length, 1)
    assert.equal(panel.items[8].tasks[0].owner, '李工')
    assert.equal(panel.choices[1].fields.owner, '陈工')
    assert.equal(panel.choices[1].fields.status, 'done')
    assert.equal(panel.items[8].conclusions[0].content, '本周发样件')
    assert.equal(panel.choices[2].fields.note, '保留一套')
    assert.equal(panel.choices[2].fields.content, rows[1].content)
    assert.equal(panel.choices[3].newProject, panel.choices[4].newProject)
    assert.equal(panel.choices[4].newProject.name, '样件验收')
    assert.equal(await panel.confirm(), true)
    assert.notEqual(writes[1].request_id, writes[0].request_id)
    assert.deepEqual(writes[1].allocations.map(row => row.expected_target_revision), [5, 11, undefined, undefined])
    assert.deepEqual(writes[1].allocations[0].task_payload, { owner: '陈工' })
    assert.deepEqual(writes[1].allocations[1].conclusion_payload, { content: rows[1].content, note: '保留一套' })
    assert.deepEqual([writes[1].expected_minutes_revision, writes[1].expected_allocation_revision], [3, 9])
    assert.deepEqual(panel.confirmable, [])
  }
})

// 客户端挂载以执行归属面板的首次读取和后续表单、纪要版本监听。
async function mountAllocations(t, revision = ref(1)) {
  const { default: panel } = await vite.ssrLoadModule('/src/components/AllocationPanel.vue')
  const component = { ...panel, render: () => null }
  const app = createRenderer({ createComment: () => ({}), insert() {}, remove() {}, parentNode() {}, nextSibling() {} })
    .createApp({ render: () => h(component, { meetingId: 2, revision: revision.value }) })
  app.provide(ssrContextKey, {})
  const state = app.mount({}).$.subTree.component.setupState
  t.after(() => app.unmount())
  await new Promise(resolve => setImmediate(resolve))
  return state
}

test('确认归属后改选项目或编辑条目立即清除成功提示，改回原值也不再显示旧提示', async t => {
  const row = { minutes_item_id: 8, content: '复核工期', item_type: 'conclusion', source_refs: [], confirmed_at: null }
  let current = row, writes = 0
  respond = ({ url, data }) => {
    if (url.endsWith('/projects')) return { code: 0, data: [{ id: 7, name: '现场交接' }] }
    if (url.endsWith('/tasks') || url.endsWith('/conclusions')) return { code: 0, data: [] }
    if (url.endsWith(':confirm')) {
      const [entry] = JSON.parse(data).allocations
      current = { ...row, confirmed_at: '2026-12-12', applied_project_id: entry.project_id, target_action: entry.target_action }
      writes++
    }
    return { code: 0, data: { minutes_revision: 1, allocation_revision: writes, allocations: [current] } }
  }
  const revision = ref(1)
  const panel = await mountAllocations(t, revision)
  assert.equal(await panel.confirm(), true)
  assert.equal(panel.message, '事项归属已确认。')
  panel.changeDecision(current, 'assign_existing')
  assert.equal(panel.message, '')
  assert.deepEqual(panel.confirmable, [8])
  await panel.selectProject(current, 7)
  assert.equal(await panel.confirm(), true)
  assert.equal(panel.message, '事项归属已确认。')
  const fields = panel.choices[8].fields
  const previous = fields.content
  fields.content = '复核到场时间'
  assert.equal(panel.message, '')
  fields.content = previous
  await nextTick()
  assert.deepEqual(panel.confirmable, [])
  assert.equal(panel.message, '')
  // 纪要再次保存时，不能用新版归属覆盖仍在填写的项目名称。
  panel.changeDecision(current, 'assign_new')
  panel.choices[8].newProject.name = '施工安排'
  revision.value = 2
  await nextTick()
  assert.equal(panel.conflict, true)
  assert.equal(panel.choices[8].newProject.name, '施工安排')
  assert.equal(writes, 2)
})

test('纪要保存时旧归属仍在读取，完成后会按新版重新读取，不再显示旧项目关联', async t => {
  const revision = ref(1)
  let reads = 0
  respond = ({ url }) => {
    if (!url.endsWith('/allocations')) return { code: 0, data: [] }
    const old = ++reads <= 2
    return { code: 0, data: { minutes_revision: old ? 1 : 2, allocation_revision: old ? 4 : 5,
      allocations: old ? [{ minutes_item_id: 8, applied_project_id: 7, content: '复核工期', item_type: 'conclusion' }] : [],
      stale_items: old ? [] : [{ id: 4, title: '复核工期' }] } }
  }
  const panel = await mountAllocations(t, revision)
  assert.equal(panel.choices[8].projectId, 7)
  const inFlight = panel.load()
  revision.value = 2
  await inFlight
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(reads, 3)
  assert.equal(panel.choices[8], undefined)
  assert.deepEqual(panel.data.stale_items, [{ id: 4, title: '复核工期' }])
  assert.equal(panel.conflict, false)
})

test('已归属行动项退回待确认后保存，切到事项归属可保留或撤回旧任务', async () => {
  const task = { id: 8, item_type: 'action_item', content: '复核工期', confirmation_source: 'manual_confirmed',
    status: 'open', owner: null, due_time_display: null, source_refs: [], confidence: 100,
    project_sync: { entity_type: 'task', project_id: 7, project_name: '现场交接', task_code: 'T-004' } }
  const stale = { id: 91, event_ids: [91, 113], project_id: 7, project_name: '现场交接', entity_type: 'task', entity_id: 4, code: 'T-004',
    title: task.content, source_meeting_id: 2, source_meeting_title: '例会', action_kind: 'created' }
  const latest = { ...savedCopy, revision_no: 8, pending_items: [{ ...task, confirmation_source: 'unconfirmed', project_sync: null }] }
  for (const decision of ['keep', 'withdraw']) {
    let panel, actions, patch, resolution, reads = 0
    respond = ({ url, method, data }) => {
      if (method === 'patch') {
        assert.equal(url, '/v1/minutes/3')
        patch = JSON.parse(data)
        return { code: 0, data: latest }
      }
      if (method === 'post') {
        assert.equal(url, '/v1/projects/7/stale-items:resolve')
        resolution = JSON.parse(data)
        return { code: 0, data: { stale_items: [] } }
      }
      if (url.endsWith('/allocations')) {
        reads++
        return { code: 0, data: { minutes_revision: 8, allocation_revision: resolution ? 6 : 5,
          allocations: [], stale_items: resolution ? [] : [stale] } }
      }
      return { code: 0, data: url.endsWith('/projects') ? [] : url.endsWith('/minutes') ? latest : textMeeting }
    }
    const html = await render('MeetingWorkbenchView', async (name, s) => {
      if (name === 'MeetingWorkbenchView') {
        s.loading = false; s.meeting = textMeeting
        s.acceptMinutes({ ...savedCopy, action_items: [task] })
        await s.switchTab('minutes')
        let editor
        const edit = await render('MinutesEditor', (child, state) => {
          if (child === 'MinutesEditor') { editor = state; state.enter(8) }
        }, { modelValue: s.draft, savedSummary: savedCopy.summary, active: null, busy: false, canBind: false })
        assert.match(edit, />退回待确认<\/button>/)
        editor.confirm(8, true)
        assert.equal(s.dirty, true)
        assert.equal(patch, undefined)
        assert.equal(await s.save(), true)
        assert.deepEqual(patch, { revision_no: 7, items: [{ id: 8, confirmation_source: 'unconfirmed' }] })
        assert.equal(s.draft.rows[0].project_sync, null)
        await s.switchTab('projects')
      }
      if (name === 'AllocationPanel') { panel = s; await s.load() }
      if (name === 'StaleItems') actions = s
    }, {}, '/meetings/2?tab=projects')
    assert.match(html, /待核对的过时项目条目.*T-004 · 复核工期.*>保留<.*>撤回</s)
    assert.doesNotMatch(html, /当前关联：|项目同步 ·|>确认归属<\/button>/)
    assert.equal(resolution, undefined)
    await actions.resolve(stale, decision)
    await new Promise(resolve => setImmediate(resolve))
    assert.deepEqual(resolution, { entity_type: 'task', entity_id: 4, source_meeting_id: 2, decision, expected_event_ids: [91, 113] })
    assert.equal(reads, 2)
    assert.deepEqual(panel.data.stale_items, [])
  }
})

test('来源有变化时逐行勾选核对，空修改保留项目进度，其他未核对的修改留在草稿中', async () => {
  const task = { id: 4, task_code: 'T-004', revision_no: 12, title: '已更新的进度', status: 'done', owner: '陈工' }
  const rows = [1, 2, 3].map(id => ({ minutes_item_id: id, item_type: 'action_item', content: '交接' + id,
    confirmed_at: '2026-12-10', needs_resync: id !== 3, source_refs: [], applied_project_id: 8,
    target_action: 'update_task', applied_task_id: 4, applied_payload: task }))
  let panel
  const writes = []
  respond = ({ url, data }) => {
    if (url.endsWith('/projects')) return { code: 0, data: [{ id: 8, name: '交接' }] }
    if (url.endsWith('/tasks')) return { code: 0, data: [task] }
    if (url.endsWith('/conclusions')) return { code: 0, data: [] }
    if (url.endsWith(':confirm')) {
      const body = JSON.parse(data)
      writes.push(body.allocations)
      for (const entry of body.allocations) rows[entry.minutes_item_id - 1].needs_resync = false
    }
    return { code: 0, data: { allocations: rows, minutes_revision: 4, allocation_revision: writes.length + 1 } }
  }
  const html = await render('AllocationPanel', async (name, s) => {
    if (name === 'AllocationPanel') { panel = s; await s.load() }
  }, { meetingId: 2 })
  assert.equal(html.match(/我已核对这条归属/g)?.length, 2)
  assert.deepEqual(panel.confirmable, [])
  assert.equal(panel.dirty, false)
  panel.choices[2].fields.owner = '张工'
  panel.reviewed.add(1)
  assert.deepEqual(panel.confirmable, [1])
  assert.equal(await panel.confirm(), true)
  assert.deepEqual(writes[0].map(a => [a.minutes_item_id, a.task_payload]), [[1, {}]])
  assert.equal(panel.choices[2].fields.owner, '张工')
  assert.equal(panel.dirty, true)
  assert.deepEqual(panel.confirmable, [])
  assert.notEqual(panel.message, '事项归属已确认。')
  panel.reviewed.add(2)
  assert.equal(await panel.confirm(), true)
  assert.deepEqual(writes[1].map(a => [a.minutes_item_id, a.task_payload]), [[2, { owner: '张工' }]])
  assert.equal(panel.dirty, false)
  assert.deepEqual(panel.confirmable, [])
})

test('共建项目分批核对只新建一次，未核对的行继续保留草稿，离开时不替用户确认', async () => {
  const rows = [1, 2].map(id => ({ minutes_item_id: id, content: '结论' + id, item_type: 'conclusion',
    confirmed_at: '2026-12-09', needs_resync: true, source_refs: [] }))
  const requests = []
  respond = ({ url, method, data }) => {
    if (url.endsWith('/projects')) return { code: 0, data: requests.length ? [{ id: 8, name: '现场交接' }] : [] }
    if (url.endsWith('/tasks') || url.endsWith('/conclusions')) return { code: 0, data: [] }
    if (method === 'post') requests.push(JSON.parse(data))
    return { code: 0, data: { minutes_revision: 4, allocation_revision: 3,
      allocations: rows.map(row => row.minutes_item_id > requests.length ? row : { ...row, needs_resync: false,
        target_action: 'create_conclusion', applied_project_id: 8, applied_payload: { content: row.content } }) } }
  }
  await render('AllocationPanel', async (name, s) => {
    if (name !== 'AllocationPanel') return
    await s.load()
    s.changeDecision(rows[0], 'assign_new')
    const project = s.choices[1].newProject
    project.name = '现场交接'
    await s.selectProject(rows[1], project.draft_key)
    s.choices[2].fields.note = '现场记录'
    s.reviewed.add(1)
    assert.equal(await s.confirm(true), false)
    assert.equal(requests.length, 0)
    assert.equal(await s.confirm(), true)
    assert.equal(requests[0].new_projects.length, 1)
    assert.deepEqual(requests[0].allocations.map(a => a.minutes_item_id), [1])
    assert.equal(s.choices[2].projectId, 8)
    assert.equal(s.choices[2].fields.note, '现场记录')
    assert.equal(s.newProjects.size, 0)
    s.reviewed.add(2)
    assert.equal(await s.confirm(), true)
    assert.deepEqual(requests[1].new_projects, [])
    assert.deepEqual(requests[1].allocations.map(a => [a.minutes_item_id, a.project_id]), [[2, 8]])
  }, { meetingId: 2 })
})

test('正式事项切换类型后按新类型归属，原条目仍单独等待保留或撤回', async () => {
  for (const [type, action, old] of [['conclusion', 'create_conclusion', 'task'], ['action_item', 'create_task', 'conclusion']]) {
    const row = { minutes_item_id: 9, content: '采用新安排', item_type: type, confirmed_at: null, source_refs: [] }
    const stale = { id: 21, event_ids: [21], entity_type: old, project_id: 7, entity_id: 4, source_meeting_id: 2, title: '原安排' }
    const writes = []
    respond = ({ url, method, data }) => {
      if (url.endsWith('/projects')) return { code: 0, data: [{ id: 7, name: '交接' }] }
      if (url.endsWith('/tasks') || url.endsWith('/conclusions')) return { code: 0, data: [] }
      if (method === 'post') writes.push(JSON.parse(data))
      return { code: 0, data: { allocations: [row], stale_items: [stale], minutes_revision: 2, allocation_revision: 4 } }
    }
    const html = await render('AllocationPanel', async (name, s) => {
      if (name !== 'AllocationPanel') return
      await s.load()
      await s.selectProject(row, 7)
      assert.equal(await s.confirm(), true)
    }, { meetingId: 2 })
    assert.match(html, /原安排.*>保留<.*>撤回</s)
    assert.equal(writes.length, 1)
    assert.equal(writes[0].allocations[0].target_action, action)
    assert.equal(type === 'conclusion' ? writes[0].allocations[0].conclusion_payload.content : writes[0].allocations[0].task_payload.title, row.content)
  }
})

test('改稿后保留旧条目，未确认的暂不归属可主动确认，已确认且无修改时禁用', async () => {
  const time = '2026-12-12T01:00:00Z'
  const rows = [1, 2, 3].map(id => ({ minutes_item_id: id, item_type: 'conclusion', content: '交接事项' + id,
    source_refs: [], confirmed_at: id === 3 ? time : null }))
  const writes = []
  let panel, kept = false
  respond = ({ url, method, data }) => {
    if (url.endsWith('/projects')) return { code: 0, data: [] }
    if (method === 'post') writes.push(JSON.parse(data))
    return { code: 0, data: { minutes_revision: 8, allocation_revision: kept ? 5 : 4,
      stale_items: kept ? [] : [{ id: 8, title: '旧条目' }],
      allocations: writes.length ? rows.map(row => ({ ...row, confirmed_at: time })) : rows } }
  }
  const before = await render('AllocationPanel', async (name, s) => {
    if (name !== 'AllocationPanel') return
    panel = s
    await s.load()
    kept = true; await s.refreshStale()
    assert.deepEqual(s.changed, [])
    assert.deepEqual(s.confirmable, [1, 2])
    s.changeDecision(rows[0], 'assign_existing'); s.changeDecision(rows[0], 'unassign')
    assert.deepEqual(s.changed, [])
    assert.deepEqual(s.confirmable, [1, 2])
    await s.confirm(true)
    assert.equal(writes.length, 0)
  }, { meetingId: 2 })
  assert.match(before, /<button class="primary">确认归属<\/button>/)
  assert.equal(await panel.confirm(), true)
  assert.deepEqual(writes[0].allocations, [1, 2].map(minutes_item_id => ({ minutes_item_id, decision: 'unassign' })))
  assert.equal(writes[0].expected_allocation_revision, 5)
  assert.deepEqual(panel.confirmable, [])
  await panel.confirm()
  const after = await render('AllocationPanel', async (name, s) => {
    if (name === 'AllocationPanel') await s.load()
  }, { meetingId: 2 })
  assert.equal(writes.length, 1)
  assert.match(after, /<button class="primary" disabled>确认归属<\/button>/)
})

test('归属草稿重建期间缺行不报错，不提交不完整的决定或缺少版本的更新', async () => {
  const row = { minutes_item_id: 8, item_type: 'action_item', content: '交接核对', confirmed_at: null, source_refs: [] }
  const writes = []
  respond = ({ method, url }) => {
    if (method === 'post') writes.push(url)
    return { code: 0, data: url.endsWith('/allocations') ? { allocations: [row] } : url.endsWith('/tasks') ? [{ id: 1, title: '核对' }] : [] }
  }
  const html = await render('AllocationPanel', async (name, s) => {
    if (name !== 'AllocationPanel') return
    await s.load()
    await s.selectProject(row, 2); s.selectTarget(row, 'update_task', 1)
    assert.equal(await s.confirm(), false)
    assert.match(s.error, /重新选择/)
    delete s.choices[8]
    s.changeDecision(row, 'unassign'); await s.selectProject(row, 2); s.selectTarget(row, 'update_task')
    assert.equal(await s.confirm(), false)
    assert.equal(s.projectIssue, undefined)
  }, { meetingId: 2 })
  assert.deepEqual(writes, [])
  assert.match(html, /<button class="primary" disabled>确认归属<\/button>/)
})

test('冲突后原事项已移除时可保留全部草稿，明确放弃后同组事项继续编辑项目名', async () => {
  const { decision, answer } = await vite.ssrLoadModule('/src/utils/decisions.ts')
  const rows = [1, 2].map(id => ({ minutes_item_id: id, item_type: 'conclusion', content: '交接事项' + id, source_refs: [], confirmed_at: null }))
  let stale = false
  respond = config => {
    if (config.method === 'post') { stale = true; return versionConflict(config, 40903) }
    return { code: 0, data: config.url.endsWith('/projects') ? [] : { allocations: stale ? rows.slice(1) : rows } }
  }
  await render('AllocationPanel', async (name, s) => {
    if (name !== 'AllocationPanel') return
    await s.load()
    s.changeDecision(rows[0], 'assign_new')
    s.choices[1].newProject.name = '仓库交接'
    await s.selectProject(rows[1], s.choices[1].newProject.draft_key)
    s.choices[2].fields.note = '周五转交'
    assert.equal(await s.confirm(), false)
    for (const choice of ['cancel', 'accept']) {
      const reload = s.load()
      await new Promise(resolve => setImmediate(resolve))
      assert.match(decision.value.title, /已移除/)
      answer(choice); await reload
      assert.deepEqual(s.changed, choice === 'cancel' ? [1, 2] : [2])
      assert.equal(s.choices[2].newProject.name, '仓库交接')
      assert.equal(s.choices[2].fields.note, '周五转交')
    }
    assert.equal(s.choices[2].decision, 'assign_new')
  }, { meetingId: 2 })
})
