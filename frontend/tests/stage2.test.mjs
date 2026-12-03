import assert from 'node:assert/strict'
import test from 'node:test'
import { proofSegments, proofState, savedProofSegments, replaceSpeakers, speakerLabels, timeLabel, validateAudio } from '../src/utils/audio.ts'
import { actionStatusLabel, buildSubmission, draftFrom } from '../src/utils/minutesDraft.ts'
import { codepoints, highlightSegment } from '../src/utils/codepoint.ts'
import { metricLabel, proposedSnapshot, querySource, snapshotDiff, sourceLocation, suggestedGroup } from '../src/utils/project.ts'
import { requestNumber } from '../src/utils/requestId.ts'
import { allocationChoice, buildAllocations, buildDecisions, rowKey } from '../src/utils/projectReview.ts'

test('识别中英文声学标签与自定义标签，同一人只出现一次', () => {
  assert.deepEqual(speakerLabels('说话人 1：甲\n说话人 2：乙\nSpeaker 1: 丙\n说话人 3：丁\n说话人 4：戊\n说话人 1：己\n备注：结束', ['访谈员', null]),
    ['访谈员', '说话人 1', '说话人 2', 'Speaker 1', '说话人 3', '说话人 4'])
})
test('批量替换只触及行首署名，保留正文、重复发言与特殊字符', () => {
  const text = '说话人 1：问说话人 2。\n  说话人 2: 说话人 1：已确认。\nSpeaker 1: ok\n嘉宾(甲)：收到。'
  assert.equal(replaceSpeakers(text, { '说话人 1': '张岚', '说话人 2': '李华', 'Speaker 1': '吴越', '嘉宾(甲)': '田丰' }),
    '张岚：问说话人 2。\n  李华: 说话人 1：已确认。\n吴越: ok\n田丰：收到。')
})
test('换名后同人发言合段，匿名逐句和元数据独立编号', () => {
  const text = '会议主题：筹备\n说话人 1：好。收到！\n说话人 2：再议。\nSpeaker 1: 下次确认'
  const spans = proofSegments(replaceSpeakers(text, { '说话人 1': '王悦', '说话人 2': '王悦' }))
  assert.deepEqual(spans.map(s => [s.first, s.last, s.speaker]), [[0, 0, null], [1, 2, '王悦'], [3, 3, 'Speaker 1']])
  assert.deepEqual(proofSegments('准备。出发！').map(s => s.text), ['准备。', '出发！'])
})
test('确认接口返回的原文可立即恢复存疑段号，再次确认与重开一致', () => {
  const job = { confirmed_document_id: 22, final_text: '甲：好。\n乙：再议。', raw_text: '初稿', speaker_map_json: { '说话人 1': '甲' } }
  const old = { id: 21, segments: [] }, doc = { id: 22, segments: [{ segment_index: 0, uncertain: false }, { segment_index: 1, uncertain: true }] }
  const stored = savedProofSegments({ normalized_text: '😀：好。\n小李：再议。\n小李：记录。', segments: [
    { char_start: 0, char_end: 4, text: '😀：好。', speaker: null },
    { char_start: 5, char_end: 18, text: '小李：再议。\n小李：记录。', speaker: '小李' },
  ] })
  assert.deepEqual(stored.map(s => [s.first, s.last]), [[0, 0], [1, 2]])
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
  assert.equal(querySource({ ...link.query, seg: ['1'] }), null)
})
test('五种统计口径显示中文，其他口径用事实标题', () => {
  assert.deepEqual(['planned_count','venue_capacity','registered_count','intent_count','total_budget','custom_count'].map(k => metricLabel(k, '实际到场人数')),
    ['计划人数','场地容量','正式报名人数','意向人数','活动总预算','实际到场人数'])
})
test('建议只作为提示，创建成功后同组事项以已有项目编号提交', () => {
  const rows = [1, 2, 3, 4].map(minutes_item_id => ({ minutes_item_id,
    ...(minutes_item_id < 3 ? { draft_key: 'g', proposed_new_project_name: '活动' } : minutes_item_id === 3 ? { project_id: 9 } : {}) }))
  const data = { minutes_revision: 4, allocation_revision: 2, allocations: rows }
  const choices = Object.fromEntries(rows.map(r => [r.minutes_item_id, allocationChoice(r)]))
  assert.deepEqual(choices[1], { decision: 'unassign' })
  const group = suggestedGroup(rows, rows[0])
  assert.deepEqual(group, [1, 2])
  for (const id of group) choices[id] = allocationChoice({ project_id: 12 })
  assert.deepEqual(buildAllocations(data, choices), { expected_minutes_revision: 4, expected_allocation_revision: 2,
    allocations: [{ minutes_item_id: 1, decision: 'assign_existing', project_id: 12 }, { minutes_item_id: 2, decision: 'assign_existing', project_id: 12 },
      { minutes_item_id: 3, decision: 'assign_existing', project_id: 9 }, { minutes_item_id: 4, decision: 'unassign' }] })
  choices[4] = { decision: 'assign_existing' }
  assert.throws(() => buildAllocations(data, choices), /请选择/)
})
test('同名不同组的建议分别处理，无分组标识时按建议名称归入', () => {
  const rows = ['a', 'b', null, null].map((draft_key, minutes_item_id) =>
    ({ minutes_item_id, draft_key, proposed_new_project_name: '社团物资借还工具' }))
  assert.deepEqual(suggestedGroup(rows, rows[0]), [0])
  assert.deepEqual(suggestedGroup(rows, rows[2]), [2, 3])
})
test('重发同参数复用标准小写请求编号，新版本使用新编号', () => {
  const next = requestNumber(), first = next({ revision: 2, items: [3] })
  assert.match(first, /^[0-9a-f-]{36}$/)
  assert.equal(next({ revision: 2, items: [3] }), first)
  assert.notEqual(next({ revision: 3, items: [3] }), first)
})
function change(id, kind, rest = {}) {
  return { id, entity_type: kind, status: 'pending', change_type: 'create', candidates_json: [], proposed_payload: {}, ...rest }
}
const select = (decision, target, override = {}) => ({ decision, target, override })
test('分次审批允许只处理一行，任务与事实同号互不影响，纯拒绝不携带目标或补丁', () => {
  const task = change(1, 'task'), fact = change(1, 'fact')
  const review = { task_changes: [task], fact_changes: [fact] }
  assert.deepEqual(buildDecisions(review, { [rowKey(task)]: select('create_new', undefined, { progress_note: '已核准' }) }),
    { task_decisions: [{ change_id: 1, decision: 'create_new', payload_override: { progress_note: '已核准' } }], fact_decisions: [] })
  task.status = 'applied'
  assert.deepEqual(buildDecisions(review, { [rowKey(task)]: select('create_new'), [rowKey(fact)]: select('reject', 2, { title: '不写入' }) }),
    { task_decisions: [], fact_decisions: [{ change_id: 1, decision: 'reject' }] })
})
test('有多个候选时仅能选择候选中的目标，也能明确转为新建', () => {
  const c = change(5, 'task', { change_type: 'modify', needs_target_selection: true, candidates_json: [{ id: 7 }, { id: 10 }] })
  const review = { task_changes: [c], fact_changes: [] }
  for (const target of [undefined, 99]) assert.throws(() => buildDecisions(review, { 'task-5': select('apply_existing', target) }), /候选/)
  assert.deepEqual(buildDecisions(review, { 'task-5': select('apply_existing', 10) }).task_decisions, [{ change_id: 5, decision: 'apply_existing', target_task_id: 10 }])
  assert.deepEqual(buildDecisions(review, { 'task-5': select('create_new') }).task_decisions, [{ change_id: 5, decision: 'create_new' }])
})
test('同目标的本次选择和前一批已生效行均能检测冲突', () => {
  const a = change(1, 'task', { target_task_id: 7 }), b = change(2, 'task', { target_task_id: 7 })
  const review = { task_changes: [a, b], fact_changes: [] }, choices = { 'task-1': select('apply_existing'), 'task-2': select('apply_existing') }
  assert.throws(() => buildDecisions(review, choices), /同一个目标/)
  a.status = 'applied'
  assert.throws(() => buildDecisions(review, choices), /同一个目标/)
})
test('同统计口径冲突按最终补丁计算，已有归档统计可恢复', () => {
  const a = change(1, 'fact', { proposed_payload: { metric_key: 'planned_count' } }), b = change(2, 'fact')
  const review = { task_changes: [], fact_changes: [a, b] }
  assert.throws(() => buildDecisions(review, { 'fact-1': select('create_new'), 'fact-2': select('create_new', undefined, { metric_key: 'planned_count' }) }), /统计口径/)
  const choice = { 'fact-1': select('create_new') }
  assert.throws(() => buildDecisions(review, choice, [{ metric_key: 'planned_count', status: 'active' }]), /统计口径/)
  assert.equal(buildDecisions(review, choice, [{ metric_key: 'planned_count', status: 'archived' }]).fact_decisions.length, 1)
})
test('快照差异仅展示变化业务字段、四态中文及中文统计口径', () => {
  const changes = snapshotDiff('task', { status: 'todo', title: '布置', revision_no: 1 }, { status: 'in_progress', title: '布置', revision_no: 2 })
  assert.deepEqual(changes, [{ key: 'status', label: '状态', before: '未完成', after: '进行中' }])
  const fact = snapshotDiff('fact', null, { title: '活动计划', fact_type: 'metric', metric_key: 'planned_count', status: 'active' })
  assert.deepEqual(fact.map(f => f.after), ['活动计划', '统计数字', '计划人数', '有效'])
})
test('拟变更体现完成动作及冲突保留原值，快照不被修改', () => {
  const before = { current_value: '60人', status: 'active' }
  const c = change(1, 'fact', { change_type: 'mark_conflict', proposed_payload: { current_value: '65人' }, change_reason: '数字有出入' })
  assert.deepEqual(proposedSnapshot(c, before), { current_value: '60人', status: 'conflict', conflict_notes: '65人' })
  assert.deepEqual(before, { current_value: '60人', status: 'active' })
  assert.equal(proposedSnapshot(change(1, 'task', { change_type: 'complete' }), { status: 'todo' }).status, 'done')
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

test('纪要模板保留结论原文，分别显示项目事实冲突、行动项进展和项目链接', async () => {
  const { readFileSync } = await import('node:fs')
  const { createSSRApp } = await import('vue')
  const { parse } = await import('vue/compiler-sfc')
  const { renderToString } = await import('vue/server-renderer')
  const template = parse(readFileSync(new URL('../src/components/MinutesEditor.vue', import.meta.url), 'utf8')).descriptor.template.ast
  function walk(node) { return [node, ...(node.children ?? []).filter(n => n.tag).flatMap(walk)] }
  const nodes = walk(template)
  const strip = nodes.find(n => n.props?.some(p => p.value?.content === 'sync-strip'))
  const content = nodes.find(n => n.tag === 'p' && n.loc.source.includes('{{ row.content }}'))
  const render = (sync) => renderToString(createSSRApp({
    template: '<section>' + content.loc.source + strip.loc.source + '</section>',
    components: { RouterLink: { props: ['to'], template: '<a :href="to"><slot/></a>' } },
    setup: () => ({ row: { content: '会议决定按四十人筹备。', project_sync: { project_id: 8, project_name: '筹备组', ...sync } } }),
  }))
  const fact = await render({ entity_type: 'fact', fact_code: 'F-003', current_value: '45 人', conflict_notes: '与签到表不符' })
  for (const text of ['会议决定按四十人筹备。', '项目最新状态 · 来自「筹备组」（F-003）：45 人', '存在冲突：与签到表不符', 'href="/projects/8"']) assert.ok(fact.includes(text), fact)
  const task = await render({ entity_type: 'task', task_code: 'T-001', progress_note: '名单已复核' })
  for (const text of ['项目同步 · 来自「筹备组」（T-001）', '最新进展：名单已复核', 'href="/projects/8"']) assert.ok(task.includes(text), task)
})
