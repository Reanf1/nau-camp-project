import assert from 'node:assert/strict'
import test from 'node:test'
import { nextSpeakerLabel, proofState, replaceSpeakers, speakerLabels, validateAudio } from '../src/utils/audio.ts'
import { buildSubmission, draftFrom } from '../src/utils/minutesDraft.ts'
import { querySource, sourceLocation } from '../src/utils/project.ts'
import { allocationDraft, applySuggestion, buildAllocations, chooseTarget } from '../src/utils/allocations.ts'

test('识别说话人后按最大编号新增，多次改名只替换行首，合并同名后仍能分别恢复', () => {
  const raw = '说话人 1：问张三。\nSpeaker 4：收到。\n说话人 1：问 Speaker 4。'
  const labels = speakerLabels(raw, ['访谈员', null])
  assert.deepEqual(labels, ['访谈员', '说话人 1', 'Speaker 4'])
  assert.equal(nextSpeakerLabel(labels), '说话人 5')
  const first = { '说话人 1': '张三', 'Speaker 4': '张三' }
  const second = { '说话人 1': '陈晨', 'Speaker 4': '' }
  const renamed = replaceSpeakers(replaceSpeakers(raw, first), second, first, raw)
  assert.equal(renamed, '陈晨：问张三。\nSpeaker 4：收到。\n陈晨：问 Speaker 4。')
})

test('重开录音时只从已确认的原文版本恢复存疑段号', () => {
  const job = { confirmed_document_id: 22, final_text: '甲：好。\n乙：再议。', raw_text: '初稿', speaker_map_json: { '说话人 1': '甲' } }
  const doc = { id: 22, segments: [{ segment_index: 1, uncertain: true }] }
  assert.deepEqual(proofState(job, { ...doc, id: 21 }).uncertain, [])
  const confirmed = proofState(job, doc)
  assert.deepEqual(confirmed, { text: job.final_text, map: job.speaker_map_json, uncertain: [1] })
})

test('录音后缀不区分大小写，大小和时长按服务实际限制校验', () => {
  const limits = { audio_formats: ['mp3', 'wav'], max_audio_upload_mb: 1, max_audio_duration_seconds: 60 }
  assert.doesNotThrow(() => validateAudio({ name: '会议.WAV', size: 1024 ** 2 }, limits, 60))
  assert.throws(() => validateAudio({ name: '会议.mp3.txt', size: 1 }, limits), /格式/)
  assert.throws(() => validateAudio({ name: '会议.wav', size: 1024 ** 2 + 1 }, limits), /大小/)
  assert.throws(() => validateAudio({ name: '会议.wav', size: 1 }, limits, 60.01), /时长/)
})

test('修改行动项状态不会将项目同步信息写回纪要', () => {
  const sync = { project_name: '训练营', task_code: 'T-001', progress_note: '名单已核对' }
  const base = { revision_no: 2, summary: '纪要', summary_source_refs: [], conclusions: [], pending_items: [],
    action_items: [{ id: 3, item_type: 'action_item', status: 'in_progress', project_sync: sync, source_refs: [], owner: null, due_time_display: null }] }
  const draft = draftFrom(base)
  assert.deepEqual(draft.rows[0].project_sync, sync)
  draft.rows[0].status = 'cancelled'
  assert.deepEqual(buildSubmission(base, draft).patch, { revision_no: 2, items: [{ id: 3, status: 'cancelled' }] })
})

const row = (id, type = 'conclusion', more = {}) => ({ minutes_item_id: id, item_type: type, content: '回滚镜像已验证', item_status: 'open', ...more })
const data = { minutes_revision: 3, allocation_revision: 7 }
const task = { id: 4, revision_no: 12, title: '验证灰度集群', status: 'in_progress', owner: '王悦', due_date: '2026-12-07', progress_note: '等待压测结果' }
const items = { 8: { tasks: [task], conclusions: [{ id: 6, revision_no: 4, content: '旧结论', note: '确认过' }] } }
const rec = (extra = {}) => ({ project_id: 8, target_action: 'update_task', target_task_id: 4, proposed_payload: { status: 'done' }, ...extra })

test('结论推进任务时回显推荐字段，内容不覆盖任务名称，只提交推荐和人工修改', () => {
  const r = row(5), draft = allocationDraft(r)
  applySuggestion(r, draft, rec(), items[8])
  assert.deepEqual([draft.action, draft.targetId, draft.fields.title, draft.fields.status, draft.fields.owner], ['update_task', 4, '验证灰度集群', 'done', '王悦'])
  draft.fields.progress_note = '主备流量已切换'
  assert.deepEqual(buildAllocations(data, { 5: draft }, [5], items).allocations, [{ minutes_item_id: 5, decision: 'assign_existing', project_id: 8,
    target_action: 'update_task', target_task_id: 4, expected_target_revision: 12, task_payload: { status: 'done', progress_note: '主备流量已切换' } }])
})

test('编辑该事项新建的任务保持创建动作与原编号，不覆盖其余会议更新', () => {
  const r = row(7, 'action_item', { applied_project_id: 8, target_action: 'create_task', applied_task_id: 4, applied_payload: task })
  const draft = allocationDraft(r)
  draft.fields.owner = '陈晨'
  assert.deepEqual(buildAllocations(data, { 7: draft }, [7], items).allocations[0], {
    minutes_item_id: 7, decision: 'assign_existing', project_id: 8, target_action: 'create_task', task_payload: { owner: '陈晨' } })
})

test('退回后重新转正，默认新建任务按当前卡片提交，清空负责人和期限也不借用旧字段', () => {
  const r = row(7, 'action_item', { content: '提交新版分组名单', item_status: 'in_progress', owner: '张宁', owner_status: 'explicit',
    due_time_display: '2026-12-14 15:00', due_date: '2026-12-14', due_date_raw: '后天下午三点', due_date_status: 'explicit' })
  const stale_items = [{ id: 81, event_ids: [81], entity_id: 4, title: '提交旧版名单' }]
  const draft = allocationDraft(r)
  Object.assign(draft, { decision: 'assign_existing', projectId: 8 })
  chooseTarget(draft, r, 'create_task')
  const submit = () => buildAllocations({ ...data, stale_items }, { 7: draft }, [7], items).allocations[0].task_payload
  assert.deepEqual(submit(), { title: r.content, owner: '张宁', owner_status: 'explicit', status: 'in_progress',
    due_date: '2026-12-14', due_date_raw: '后天下午三点', due_time_display: '2026-12-14 15:00', due_date_status: 'explicit' })
  Object.assign(draft.fields, { title: '提交终稿', owner: '', deadline: '', description: '名单分两组', progress_note: '已核对' })
  assert.deepEqual(submit(), { title: '提交终稿', owner: null, owner_status: 'unmentioned', status: 'in_progress',
    due_date: null, due_date_raw: null, due_time_display: null, due_date_status: 'unmentioned', description: '名单分两组', progress_note: '已核对' })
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

test('更新结论可保留原文，显式清空备注时只提交该字段', () => {
  const r = row(3), d = allocationDraft(r)
  Object.assign(d, { decision: 'assign_existing', projectId: 8 })
  const submission = () => buildAllocations(data, { 3: d }, [3], items).allocations[0]
  chooseTarget(d, r, 'update_conclusion', 6, items[8])
  assert.deepEqual(submission().conclusion_payload, { content: r.content })
  d.fields.content = '旧结论'
  assert.deepEqual(submission().conclusion_payload, {})
  d.fields.note = ''
  assert.deepEqual(submission().conclusion_payload, { note: null })
})

test('人工将建议改回原状态，提交时以屏幕上的最终值为准', () => {
  const r = row(5), draft = allocationDraft(r)
  applySuggestion(r, draft, rec({ proposed_payload: { status: 'done', due_date: '2026-12-21' } }), items[8])
  assert.equal(draft.fields.deadline, '2026-12-21')
  draft.fields.status = 'in_progress'
  const body = buildAllocations(data, { 5: draft }, [5], items)
  assert.deepEqual(body.allocations[0].task_payload, { due_time_display: '2026-12-21', due_date_raw: '2026-12-21', due_date: '2026-12-21' })
  draft.fields.deadline = task.due_date
  assert.deepEqual(buildAllocations(data, { 5: draft }, [5], items).allocations[0].task_payload, {})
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
  form.file = new File(['😀𠮷。'], '会议.txt')
  form.fileText = await readTranscriptFile(form.file, local, 1)
  assert.deepEqual(validatedSource(form, 3, 1), { raw_text: '😀𠮷。' })
  assert.throws(() => validatedSource(form, 2, 1), /字数上限/)
})

test('兼容旧段号链接，跨会出处不能错用当前会议的事项编号', async () => {
  const { citedMinute } = await import('../src/utils/minutesDraft.ts')
  const { meetingLinkLocation } = await import('../src/utils/project.ts')
  const ref = { meeting_id: 2, document_id: 8, segment_index: 0, char_start: 12, char_end: 21 }
  const adjacent = { ...ref, char_start: 0, char_end: 9 }
  const draft = { rows: [{ id: 3, source_refs: [adjacent] }, { id: 4, source_refs: [ref] }], summary_source_refs: [ref] }
  assert.equal(citedMinute(draft, null, querySource({ doc: '8', seg: '0', start: '12', end: '21' })).target, 4)
  assert.equal(citedMinute(draft, '999', null), undefined)
  assert.deepEqual(meetingLinkLocation(5, ref, 9), { path: '/meetings/5', query: { item: '9' } })
  assert.equal(sourceLocation(ref, 5, 9).query.item, undefined)
  assert.equal(querySource({ doc: '8', segment: '0', start: '12', end: '1' }), null)
})
