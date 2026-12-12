import assert from 'node:assert/strict'
import test from 'node:test'
import { nextSpeakerLabel, proofState, replaceSpeakers, speakerLabels, timeLabel, validateAudio } from '../src/utils/audio.ts'
import { actionStatusLabel, buildSubmission, draftFrom } from '../src/utils/minutesDraft.ts'
import { codepoints, highlightSegment } from '../src/utils/codepoint.ts'
import { querySource, sourceLocation, statusOptions } from '../src/utils/project.ts'
import { allocationDraft, applySuggestion, buildAllocations, chooseTarget } from '../src/utils/allocations.ts'
import { itemFields, itemPatch, snapshotDiff } from '../src/utils/projectFields.ts'

test('识别中英文声学标签与自定义标签，同一人只出现一次', () => {
  assert.deepEqual(speakerLabels('说话人 1：甲\n说话人 2：乙\nSpeaker 1: 丙\n说话人 3：丁\n说话人 4：戊\n说话人 1：己\n备注：结束', ['访谈员', null]),
    ['访谈员', '说话人 1', '说话人 2', 'Speaker 1', '说话人 3', '说话人 4'])
})
test('批量替换只触及行首署名，保留正文、重复发言与特殊字符', () => {
  const text = '说话人 1：问说话人 2。\n  说话人 2: 说话人 1：已确认。\nSpeaker 1: ok\n嘉宾(甲)：收到。'
  assert.equal(replaceSpeakers(text, { '说话人 1': '张岚', '说话人 2': '李华', 'Speaker 1': '吴越', '嘉宾(甲)': '田丰' }),
    '张岚：问说话人 2。\n  李华: 说话人 1：已确认。\n吴越: ok\n田丰：收到。')
})
test('按已有最大声学编号新增说话人，改名与清空只更新对应的行首', () => {
  assert.equal(nextSpeakerLabel([]), '说话人 1')
  assert.equal(nextSpeakerLabel(['说话人 1', '说话人 4', 'Speaker 2']), '说话人 5')
  const raw = '说话人 1：问张三。\n说话人 2：收到。'
  const first = { '说话人 1': '张三', '说话人 2': '张三' }
  const second = { '说话人 1': '陈晨', '说话人 2': '' }
  const renamed = replaceSpeakers(replaceSpeakers(raw, first), second, first, raw)
  assert.equal(renamed, '陈晨：问张三。\n说话人 2：收到。')
  assert.equal(replaceSpeakers(renamed, { '说话人 1': '' }, { '说话人 1': '陈晨' }, raw), raw)
})
test('确认接口返回的原文可立即恢复存疑段号，再次确认与重开一致', () => {
  const job = { confirmed_document_id: 22, final_text: '甲：好。\n乙：再议。', raw_text: '初稿', speaker_map_json: { '说话人 1': '甲' } }
  const old = { id: 21, segments: [] }, doc = { id: 22, segments: [{ segment_index: 0, uncertain: false }, { segment_index: 1, uncertain: true }] }
  assert.deepEqual(proofState(job, old).uncertain, [])
  const confirmed = proofState(job, doc)
  assert.deepEqual(confirmed, { text: job.final_text, map: job.speaker_map_json, uncertain: [1] })
  assert.deepEqual(proofState({ ...job, confirmed_document_id: 23 }, { ...doc, id: 23 }).uncertain, confirmed.uncertain)
})
const limits = { audio_formats: ['mp3', 'wav'], max_audio_upload_mb: 1, max_audio_duration_seconds: 60 }
test('录音后缀不区分大小写，大小和时长按服务实际限制校验', () => {
  assert.doesNotThrow(() => validateAudio({ name: '会议.WAV', size: 1024 ** 2 }, limits, 60))
  assert.doesNotThrow(() => validateAudio({ name: '会议.mp3', size: 2 }, limits))
  assert.throws(() => validateAudio({ name: '会议.mp3.txt', size: 1 }, limits), /格式/)
  assert.throws(() => validateAudio({ name: '会议.wav', size: 0 }, limits), /为空/)
  assert.throws(() => validateAudio({ name: '会议.wav', size: 1024 ** 2 + 1 }, limits), /大小/)
  assert.throws(() => validateAudio({ name: '会议.wav', size: 1 }, limits, 60.01), /时长/)
  assert.equal(timeLabel(62123), '01:02')
})
test('四种行动项状态与旧稿兼容，同步信息可读且不会进纪要保存补丁', () => {
  assert.deepEqual(['open', 'todo', 'in_progress', 'done', 'cancelled'].map(actionStatusLabel), ['未完成', '未完成', '进行中', '已完成', '已取消'])
  const sync = { project_name: '训练营', task_code: 'T-001', progress_note: '名单已核对' }
  const base = { revision_no: 2, summary: '纪要', summary_source_refs: [], conclusions: [], pending_items: [],
    action_items: [{ id: 3, item_type: 'action_item', status: 'in_progress', project_sync: sync, source_refs: [], owner: null, due_time_display: null }] }
  const draft = draftFrom(base)
  assert.deepEqual(draft.rows[0].project_sync, sync)
  draft.rows[0].status = 'cancelled'
  assert.deepEqual(buildSubmission(base, draft).patch, { revision_no: 2, items: [{ id: 3, status: 'cancelled' }] })
})
test('跨会议的每条出处优先使用自己的会议，旧引文可用当前会议补全', () => {
  const ref = { meeting_id: 7, document_id: 5, segment_index: 1, char_start: 3, char_end: 5 }
  const link = sourceLocation(ref, 8)
  assert.equal(link.path, '/meetings/7')
  assert.equal(sourceLocation({ ...ref, meeting_id: null }, 8).path, '/meetings/8')
  assert.equal(sourceLocation({ ...ref, meeting_id: undefined }), null)
  assert.equal(highlightSegment(codepoints('开场。𠮷😀。'), { segment_index: 1, char_start: 3, char_end: 6 }, querySource(link.query)).mark, '𠮷😀')
  assert.equal(querySource({ ...link.query, end: '1' }), null)
  assert.equal(querySource({ ...link.query, segment: ['1'] }), null)
})

const row = (id, type = 'conclusion', more = {}) => ({ minutes_item_id: id, item_type: type, content: '回滚镜像已验证', item_status: 'open', ...more })
const data = { minutes_revision: 3, allocation_revision: 7 }
const task = { id: 4, revision_no: 12, title: '验证灰度集群', status: 'in_progress', owner: '王悦', due_date: '2026-12-07', progress_note: '等待压测结果' }
const items = { 8: { tasks: [task], conclusions: [{ id: 6, revision_no: 4 }, { id: 9, revision_no: 5 }] } }
const rec = (extra = {}) => ({ project_id: 8, target_action: 'update_task', target_task_id: 4, proposed_payload: { status: 'done' }, ...extra })

test('结论推进任务时回显推荐字段，内容不覆盖任务名称，只提交推荐和人工修改', () => {
  const r = row(5), draft = allocationDraft(r)
  applySuggestion(r, draft, rec(), { tasks: [task], conclusions: [] })
  assert.deepEqual([draft.action, draft.targetId, draft.fields.title, draft.fields.status, draft.fields.owner], ['update_task', 4, '验证灰度集群', 'done', '王悦'])
  draft.fields.progress_note = '主备流量已切换'
  assert.deepEqual(buildAllocations(data, { 5: draft }, [5], items).allocations, [{ minutes_item_id: 5, decision: 'assign_existing', project_id: 8,
    target_action: 'update_task', target_task_id: 4, expected_target_revision: 12, task_payload: { status: 'done', progress_note: '主备流量已切换' } }])
})
test('已归属事项刷新后读取当前项目条目，重新编辑与取消归属使用原编号', () => {
  const r = row(6, 'conclusion', { applied_project_id: 8, target_action: 'update_conclusion', applied_conclusion_id: 9, applied_payload: { content: '更新后的结论', note: '已复核' } })
  const draft = allocationDraft(r)
  assert.deepEqual([draft.projectId, draft.action, draft.targetId, draft.fields.content, draft.fields.note], [8, 'update_conclusion', 9, '更新后的结论', '已复核'])
  draft.fields.note = ''
  const submit = () => buildAllocations(data, { 6: draft }, [6], items).allocations[0]
  assert.deepEqual(submit().conclusion_payload, { note: null })
  assert.equal(submit().target_conclusion_id, 9)
  assert.equal(submit().expected_target_revision, 5)
  draft.decision = 'unassign'
  assert.deepEqual(submit(), { minutes_item_id: 6, decision: 'unassign' })
})
test('编辑该事项新建的任务保持创建动作与原编号，不覆盖其余会议更新', () => {
  const r = row(7, 'action_item', { applied_project_id: 8, target_action: 'create_task', applied_task_id: 4, applied_payload: task })
  const draft = allocationDraft(r)
  assert.equal(draft.action, 'create_task')
  draft.fields.owner = '陈晨'
  assert.deepEqual(buildAllocations(data, { 7: draft }, [7], items).allocations[0], {
    minutes_item_id: 7, decision: 'assign_existing', project_id: 8, target_action: 'create_task', task_payload: { owner: '陈晨' } })
})
test('退回后重新转正，默认新建任务按当前卡片提交，保留旧贡献或尚未处置都不借用旧字段', () => {
  const r = row(7, 'action_item', { content: '提交新版分组名单', item_status: 'in_progress', owner: '张宁', owner_status: 'explicit',
    due_time_display: '2026-12-14 15:00', due_date: '2026-12-14', due_date_raw: '后天下午三点', due_date_status: 'explicit' })
  for (const stale_items of [[], [{ id: 81, event_ids: [81], entity_id: 4, title: '提交旧版名单' }]]) {
    const draft = allocationDraft(r)
    Object.assign(draft, { decision: 'assign_existing', projectId: 8 })
    chooseTarget(draft, r, 'create_task')
    const submit = () => buildAllocations({ ...data, stale_items }, { 7: draft }, [7], items).allocations[0].task_payload
    assert.deepEqual(submit(), { title: r.content, owner: '张宁', owner_status: 'explicit', status: 'in_progress',
      due_date: '2026-12-14', due_date_raw: '后天下午三点', due_time_display: '2026-12-14 15:00', due_date_status: 'explicit' })
    Object.assign(draft.fields, { title: '提交终稿', owner: '', deadline: '', description: '名单分两组', progress_note: '已核对' })
    assert.deepEqual(submit(), { title: '提交终稿', owner: null, owner_status: 'unmentioned', status: 'in_progress',
      due_date: null, due_date_raw: null, due_time_display: null, due_date_status: 'unmentioned', description: '名单分两组', progress_note: '已核对' })
  }
})

test('新建结论提交所见内容和补充说明，任务未确定的负责人和期限保持待确认', () => {
  const conclusion = row(1), action = row(2, 'action_item', { owner_status: 'tbd', due_date_status: 'tbd' })
  const drafts = { 1: allocationDraft(conclusion), 2: allocationDraft(action) }
  for (const draft of Object.values(drafts)) Object.assign(draft, { decision: 'assign_existing', projectId: 8 })
  drafts[1].fields.note = '  按新名单执行  '
  const result = buildAllocations(data, drafts, [1, 2], items)
  assert.deepEqual(result.allocations[0].conclusion_payload, { content: conclusion.content, note: '按新名单执行' })
  assert.deepEqual(result.allocations[1].task_payload, { title: action.content, status: 'todo', owner: null, owner_status: 'tbd',
    due_date: null, due_date_raw: null, due_time_display: null, due_date_status: 'tbd' })
})

test('原有任务可用空修改确认，更新结论优先采用本场内容且可保留旧值', () => {
  const r = row(3), d = allocationDraft(r)
  Object.assign(d, { decision: 'assign_existing', projectId: 8 })
  chooseTarget(d, r, 'update_task', 4, { tasks: [task], conclusions: [] })
  assert.equal(d.fields.deadline, task.due_date)
  const submission = () => buildAllocations(data, { 3: d }, [3], items).allocations[0]
  assert.deepEqual(submission().task_payload, {})
  chooseTarget(d, r, 'update_conclusion', 6, { tasks: [], conclusions: [{ id: 6, content: '旧结论', note: '确认过' }] })
  assert.deepEqual([d.fields.title, d.fields.content, d.fields.note], ['', r.content, '确认过'])
  assert.deepEqual(submission().conclusion_payload, { content: r.content })
  d.fields.content = '旧结论'
  assert.deepEqual(submission().conclusion_payload, {})
  chooseTarget(d, r, 'update_conclusion', 6, { tasks: [], conclusions: [{ id: 6, content: '旧结论' }] }, { content: '建议复核新版', note: '待查验' })
  assert.equal(d.fields.content, '建议复核新版')
  assert.deepEqual(submission().conclusion_payload, { content: '建议复核新版', note: '待查验' })
})
test('项目任务状态按固定顺序和中文显示，修改期限能同步清空旧日期', () => {
  assert.deepEqual(statusOptions.map(s => s.label), ['进行中', '已完成', '未开始', '已取消'])
  const base = itemFields(task)
  assert.deepEqual(itemPatch('task', { ...base, deadline: '下周一' }, base), { due_time_display: '下周一', due_date: null, due_date_raw: '下周一' })
  assert.deepEqual(itemPatch('task', { ...base, deadline: '' }, base), { due_time_display: null, due_date: null, due_date_raw: null })
})
test('项目事件前后快照只显示业务变化，状态和撤回结果使用中文', () => {
  assert.deepEqual(snapshotDiff({ status: 'in_progress', owner: '陈晨' }, { status: 'done', owner: '陈晨' }),
    [{ key: 'status', label: '任务状态', before: '进行中', after: '已完成' }])
  assert.deepEqual(snapshotDiff({ content: '原结论', deleted: false }, { content: '原结论', deleted: true }),
    [{ key: 'content', label: '结论内容', before: '原结论', after: '已删除' }])
})

test('Word 立即解析，提取和建会使用改过的全文，TXT 在本地校验编码和码点', async () => {
  const { newTranscript, readTranscriptFile, validatedSource } = await import('../src/utils/transcript.ts')
  const word = new File(['样例'], '会议.DOCX')
  const parseWord = async file => { assert.equal(file, word); return 'Word 原文' }
  const form = { ...newTranscript(), mode: 'file', file: word, fileText: await readTranscriptFile(word, parseWord, 1) }
  assert.equal(form.fileText, 'Word 原文')
  form.fileText = '手动校对'
  assert.deepEqual(validatedSource(form, 4, 1), { raw_text: '手动校对' })
  const local = () => assert.fail('TXT 和非法文件不应调用文档解析接口')
  await assert.rejects(readTranscriptFile({ name: '会议.docx', size: 1024 ** 2 + 1 }, local, 1), /上限/)
  await assert.rejects(readTranscriptFile({ name: '误选.pptx', size: 20 }, local, 1), /请选择/)
  await assert.rejects(readTranscriptFile(new File([Uint8Array.of(255)], '会议.txt'), local), /UTF-8/)
  form.file = new File(['😀𠮷。'], '会议.txt')
  form.fileText = await readTranscriptFile(form.file, local, 1)
  assert.deepEqual(validatedSource(form, 3, 1), { raw_text: '😀𠮷。' })
  assert.throws(() => validatedSource(form, 2, 1), /字数上限/)
  assert.throws(() => validatedSource({ ...form, fileText: '', fileError: '文档损坏' }), /文档损坏/)
})

test('人工将建议改回原状态，提交时以屏幕上的最终值为准', () => {
  const r = row(5), draft = allocationDraft(r)
  applySuggestion(r, draft, rec({ proposed_payload: { status: 'done', due_date: '2026-12-21' } }), { tasks: [task], conclusions: [] })
  assert.equal(draft.fields.deadline, '2026-12-21')
  draft.fields.status = 'in_progress'
  const body = buildAllocations(data, { 5: draft }, [5], items)
  assert.deepEqual(body.allocations[0].task_payload, { due_time_display: '2026-12-21', due_date_raw: '2026-12-21', due_date: '2026-12-21' })
  draft.fields.deadline = task.due_date
  assert.deepEqual(buildAllocations(data, { 5: draft }, [5], items).allocations[0].task_payload, {})
})

test('从来源链接同时找到纪要事项与引文，兼容只有段号或事项的老记录', async () => {
  const { citedMinute } = await import('../src/utils/minutesDraft.ts')
  const { meetingLinkLocation } = await import('../src/utils/project.ts')
  const ref = { meeting_id: 2, document_id: 8, segment_index: 0, char_start: 12, char_end: 21 }
  const adjacent = { ...ref, char_start: 0, char_end: 9 }
  const draft = { rows: [{ id: 3, source_refs: [adjacent] }, { id: 4, source_refs: [ref] }], summary_source_refs: [ref] }
  const { query } = meetingLinkLocation(2, ref, 4)
  assert.deepEqual(query, { doc: '8', segment: '0', start: '12', end: '21', item: '4' })
  assert.deepEqual(citedMinute(draft, query.item, querySource(query)), { target: 4, link: { target: 4, index: 0, source: ref } })
  assert.equal(citedMinute(draft, null, querySource({ ...query, segment: undefined, seg: '0' })).target, 4)
  assert.equal(citedMinute(draft, '3', null).link.source, adjacent)
  assert.equal(citedMinute(draft, '999', null), undefined)
  assert.deepEqual(meetingLinkLocation(5, ref, 9), { path: '/meetings/5', query: { item: '9' } })
  assert.equal(sourceLocation(ref, 5, 9).query.item, undefined)
})

test('详情返回原入口，直接打开详情则走所属列表并经过路由守卫', async t => {
  const { goBack } = await import('../src/utils/navigation.ts')
  const calls = [], router = { back: () => calls.push('后退'), push: path => calls.push(path) }
  globalThis.window = { history: { state: { back: '/projects/3' } } }
  t.after(() => { delete globalThis.window })
  goBack(router, '/meetings')
  window.history.state = null
  goBack(router, '/meetings')
  assert.deepEqual(calls, ['后退', '/meetings'])
})
