import assert from 'node:assert/strict'
import test from 'node:test'
import { codepoints, highlightSegment, segmentRef, summaryFragments } from '../src/utils/codepoint.ts'
import { beginItemEdit, buildSubmission, confirmDraftEntry, draftFrom, emptyMessage, firstEmpty, groupedRows, meetingSummary, newItem, savedSource, serverTarget, syncSummaryHeaders, uniqueSentenceRefs } from '../src/utils/minutesDraft.ts'

import { isBackdropPointer } from '../src/utils/dialogPointer.ts'
import { exportFilename } from '../src/utils/exportFilename.ts'
import { answer, decision, useSavedMinutes } from '../src/utils/decisions.ts'
import { applyRegeneratedSection, documentVersions } from '../src/utils/workbench.ts'
import { auditChanges, draftChanges, historyEntries } from '../src/utils/auditChanges.ts'
import { userErrorText } from '../src/utils/errorText.ts'
import { calendarDate, currentMeetingTime, hours, localMinute, meetingTime, parseMeetingDate, parseMeetingHour, serverFieldErrors, validateMeeting } from '../src/utils/meetingForm.ts'

test('重复句以全文码点定位，emoji 与生僻字均只占一个偏移', () => {
  const doc = { id: 9, normalized_text: '😀𠮷。重复句。重复句。' }
  const points = codepoints(doc.normalized_text)
  const segment = { segment_index: 2, char_start: 7, char_end: 11 }
  const source = segmentRef(doc, segment, points)
  assert.deepEqual(source, {
    document_id: 9, segment_index: 2, char_start: 7, char_end: 11,
    quote: '重复句。', match_level: 'manual',
  })
  assert.deepEqual(highlightSegment(points, segment, { ...source, char_start: 8, char_end: 10 }), {
    speaker: null, before: '重', mark: '复句', after: '。',
  })
  assert.deepEqual(highlightSegment(points, { segment_index: 1, char_start: 3, char_end: 7 }, source), {
    speaker: null, before: '重复句。', mark: '', after: '',
  })
})

test('含前缀整句和局部引文按码点裁到正文，绑定仍取完整原句', () => {
  const doc = { id: 3, normalized_text: '😀。\n𠮷宁 \t：  😀先记着。下句。' }
  const points = codepoints(doc.normalized_text)
  const segment = { speaker: '𠮷宁', segment_index: 1, char_start: 3, char_end: 15 }
  const full = segmentRef(doc, segment, points)
  assert.deepEqual(full, { document_id: 3, segment_index: 1, char_start: 3, char_end: 15,
    quote: '𠮷宁 \t：  😀先记着。', match_level: 'manual' })
  const rendered = (start, end) => highlightSegment(points, segment, { ...full, char_start: start, char_end: end })
  assert.deepEqual(rendered(3, 15), { speaker: '𠮷宁', before: '', mark: '😀先记着。', after: '' })
  assert.deepEqual(rendered(5, 12), { speaker: '𠮷宁', before: '', mark: '😀先', after: '记着。' })
  assert.deepEqual(rendered(11, 13), { speaker: '𠮷宁', before: '😀', mark: '先记', after: '着。' })
  assert.deepEqual(rendered(3, 10), { speaker: '𠮷宁', before: '😀先记着。', mark: '', after: '' })
  assert.equal(rendered(11, 18).mark, '先记着。')
})

function fixture() {
  return {
    revision_no: 4, needs_regenerate: false, summary_needs_regenerate: false, summary: '筹备会', summary_source_refs: [],
    conclusions: [{ ...newItem('conclusion', 41), content: '采用草案' }],
    action_items: [{ ...newItem('action_item', 42), content: '发送草案', owner: '王悦', due_time_display: '2026-12-03 20:00' }],
    pending_items: [
      { ...newItem('question', 11), content: '讨论预算', confidence: 71, ordinal: 1 },
      { ...newItem('action_item', 12), content: '复核资金', confirmation_source: 'unconfirmed', confidence: 83, review_hint: '建议优先检查', ordinal: 2 },
      { ...newItem('conclusion', 13), content: '待定结论', confirmation_source: 'unconfirmed', confidence: 72, ordinal: 3 },
    ],
  }
}

test('替换原文和录音重校只取已保存的纪要版本，其余状态即使有旧稿也传 0', () => {
  const doc = { id: 3 }
  assert.deepEqual(documentVersions(undefined, null), { expected_document_id: null, expected_revision_no: 0 })
  for (const status of ['pending', 'generating', 'failed', 'saved']) {
    assert.deepEqual(documentVersions(doc, { status, revision_no: 4, document_id: 2 }),
      { expected_document_id: 3, expected_revision_no: status === 'saved' ? 4 : 0 })
  }
})

test('用已保存事项生成摘要时，先保存成功才可继续，也可保留草稿或返回编辑', async () => {
  for (const [choice, saved, proceed] of [['accept', true, true], ['accept', false, false], ['discard', false, true], ['cancel', false, false]]) {
    let saves = 0
    const pending = useSavedMinutes('summary', true, async () => { saves++; return saved })
    assert.deepEqual([decision.value.accept, decision.value.discard, decision.value.cancel],
      ['先保存再继续', '基于上次已保存内容继续', '继续编辑'])
    answer(choice)
    assert.equal(await pending, proceed)
    assert.equal(saves, choice === 'accept' ? 1 : 0)
  }
  assert.ok(await useSavedMinutes('summary', false, () => assert.fail('干净草稿无需保存')))
  assert.equal(decision.value, null)
})

test('多个新建事项获得正式编号后，出处仍指向先前选中的事项和原文切片', () => {
  const before = draftFrom(fixture())
  const first = { ...newItem('action_item', -1), content: '核对排班', source_refs: [source] }
  const second = { ...newItem('action_item', -2), content: '确认交接', source_refs: [source] }
  const after = draftFrom(fixture())
  before.rows.push(first, second)
  after.rows.push({ ...second, id: 84, ordinal: 5 }, { ...first, id: 83, ordinal: 4 })
  const link = { target: -2, index: 0, source }
  assert.deepEqual(savedSource(link, before, after), { ...link, target: 84 })
  after.rows.find(r => r.id === 84).source_refs = [{ ...source, char_end: source.char_end + 1 }]
  assert.equal(savedSource(link, before, after), null)
})

test('局部生成只替换所选草稿内容，后续保存只提交保留的编辑', () => {
  const base = fixture(), draft = draftFrom(base)
  draft.rows = draft.rows.filter(row => row.id !== 41)
  const summary = { ...base, revision_no: 5, summary: '重写的摘要', summary_source_refs: [source] }
  applyRegeneratedSection(draft, summary, 'summary')
  assert.equal(draft.summary, summary.summary)
  assert.deepEqual(draft.summary_source_refs, [source])
  assert.deepEqual(buildSubmission(summary, draft).patch, { revision_no: 5, delete_item_ids: [41] })

  draft.summary = '未保存的手写摘要'
  draft.summary_source_refs = []
  const items = { ...summary, revision_no: 6, action_items: [], summary_needs_regenerate: true }
  applyRegeneratedSection(draft, items, 'items')
  assert.deepEqual(draft.rows, draftFrom(items).rows)
  assert.deepEqual(buildSubmission(items, draft).patch, { revision_no: 6, summary: '未保存的手写摘要', summary_source_refs: [] })
})

test('AI 确认和三类待确认卡只改草稿，保存时统一提交确认，议题归入正式结论', () => {
  const base = fixture()
  base.conclusions[0].confirmation_source = 'ai_confirmed'
  const draft = draftFrom(base)
  assert.deepEqual(groupedRows(draft)[2].rows.map(row => row.id), [12, 11, 13])
  for (const id of [11, 12, 13, 41]) {
    assert.equal(confirmDraftEntry(draft, id), true)
    const row = draft.rows.find(item => item.id === id)
    assert.deepEqual([row.confirmation_source, row.confidence, row.review_hint], ['manual_confirmed', 100, null])
  }
  assert.deepEqual(groupedRows(draft).map(group => group.rows.map(row => row.id)), [[41, 11, 13], [42, 12], []])
  assert.equal(draft.rows.find(row => row.id === 11).item_type, 'conclusion')
  assert.deepEqual(buildSubmission(base, draft).patch, {
    revision_no: 4, items: [41, 11, 12, 13].map(id => ({ id, confirm: true })),
  })
  assert.equal(base.pending_items[0].item_type, 'question')
  assert.equal(base.conclusions[0].confirmation_source, 'ai_confirmed')
})

test('人工确认过的行动项可单独复核改期提醒，完整状态重复确认不影响摘要或其他事项', () => {
  const base = fixture(), action = base.action_items[0]
  const draft = draftFrom(base)
  assert.equal(confirmDraftEntry(draft, action.id), true)
  assert.deepEqual(buildSubmission(base, draft).patch, { revision_no: 4 })
  base.date_change_warnings = [{ item_id: 42, content: action.content }]
  const review = draftFrom(base)
  review.summary = '保留摘要改动'
  assert.deepEqual(buildSubmission(base, review).patch, { revision_no: 4, summary: review.summary })
  confirmDraftEntry(review, action.id)
  assert.deepEqual(buildSubmission(base, review).patch, { revision_no: 4, summary: review.summary, items: [{ id: 42, confirm: true }] })
  assert.deepEqual(draftChanges(base, review).at(-1), { title: '行动项 1', items: ['已核对改期后的截止时间'] })
  Object.assign(action, { confidence: 94, source_refs: [source], review_hint: '复核期限' })
  const updated = draftFrom(base)
  const row = updated.rows.find(item => item.id === 42)
  confirmDraftEntry(updated, row.id)
  assert.deepEqual([row.confidence, row.evidence_status, row.review_hint], [100, 'verified', null])
  assert.deepEqual(buildSubmission(base, updated).patch.items, [{ id: 42, confirm: true }])
  confirmDraftEntry(updated, row.id, undefined, true)
  assert.deepEqual(buildSubmission(base, updated).patch.items, [{ id: 42, confirmation_source: 'unconfirmed' }])
})

test('单栏时间与负责人可分别编辑或显式清空，保留未改字段及快照', () => {
  const base = fixture(), draft = draftFrom(base)
  assert.deepEqual(buildSubmission(base, draft).patch, { revision_no: 4 })
  const row = draft.rows.find(row => row.id === 42)
  row.due_time_display = '周五午饭前'
  assert.deepEqual(buildSubmission(base, draft).patch.items, [{ id: 42, due_time_display: '周五午饭前' }])
  Object.assign(row, { owner: null, due_time_display: '   ' })
  draft.rows = draft.rows.filter(row => row.id !== 41)
  const patch = buildSubmission(base, draft).patch
  assert.deepEqual(patch.items, [{ id: 42, owner: null, due_time_display: null }])
  assert.deepEqual(patch.delete_item_ids, [41])
  assert.equal(base.action_items[0].owner, '王悦')
})

test('空项位置与可见栏目顺序一致，后端下标对应本次 PATCH 中的新草稿', () => {
  const base = fixture(), draft = draftFrom(base)
  draft.rows.push(newItem('conclusion', -1), newItem('question', -2))
  draft.rows.find(row => row.id === 11).content += '上限'
  assert.equal(firstEmpty(draft), -1)
  assert.equal(emptyMessage(draft, -1), '已确定结论 · 结论 2 内容不能为空')
  assert.equal(emptyMessage(draft, 12), '待确认事项 · 待确认行动项 1 内容不能为空')
  const { patch, itemKeys } = buildSubmission(base, draft)
  assert.deepEqual(itemKeys, [11, -1, -2])
  assert.equal(Object.hasOwn(patch.items[2], 'id'), false)
  assert.equal(serverTarget({ target: 'item', item_id: null, item_type: 'question', item_index: 2 }, itemKeys), -2)
  assert.equal(serverTarget({ target: 'item', item_id: 11, item_index: 1 }, itemKeys), 11)
  draft.summary = '  '
  assert.equal(firstEmpty(draft), 'summary')
  assert.equal(serverTarget({ target: 'summary', item_id: null }, itemKeys), 'summary')
  assert.equal(emptyMessage(draft, 'summary'), '会议摘要不能为空')
})

test('会议主题日期小时必填，午夜可选，后端嵌套字段错误保留在对应输入旁', () => {
  const fields = { title: '  ', meeting_date: '', meeting_hour: '' }
  assert.deepEqual(Object.keys(validateMeeting(fields)), ['title', 'meeting_date', 'meeting_hour'])
  assert.equal(hours.length, 24)
  assert.equal(hours.at(-1), '23')
  const valid = { title: '筹备会', meeting_date: '2026-12-01', meeting_hour: '00:00' }
  assert.deepEqual(validateMeeting(valid), {})
  assert.equal(meetingTime(valid), '2026-12-01 00:00')
  assert.deepEqual(serverFieldErrors([{ field: 'body.meeting_hour', message: 'Field required' },
    { field: 'body.participants.1', message: '姓名过长' }]), { meeting_hour: '请输入有效的小时和分钟', participants: '姓名过长' })
})

test('可手输小时和分钟，拒绝越界和秒，日期检查闰年和溢出', () => {
  for (const [input, expected] of [['0', '00:00'], ['09', '09:00'], [' 9:00 ', '09:00'], ['23:34', '23:34'], ['0:59', '00:59']]) {
    assert.equal(parseMeetingHour(input), expected)
  }
  for (const input of ['', '24', '-1', '12:60', '23:5', '15:00:00']) assert.equal(parseMeetingHour(input), null)
  assert.equal(calendarDate(parseMeetingDate('2024-02-29')), '2024-02-29')
  for (const input of ['2026-02-29', '2026-00-06', '2026-12-32', '0000-01-01', '2026-2-1']) {
    assert.equal(parseMeetingDate(input), null)
    assert.ok(validateMeeting({ title: '例会', meeting_date: input, meeting_hour: '00:00' }).meeting_date)
  }
})

test('此刻按北京时间取当前分钟，导入时间用查看者时区保留到分钟', () => {
  assert.deepEqual(currentMeetingTime(new Date('2026-11-30T16:59:59Z')), { meeting_date: '2026-12-01', meeting_hour: '00:59' })
  const instant = new Date(2026, 11, 1, 15, 7, 56)
  assert.equal(localMinute(instant.toISOString()), '2026-12-01 15:07')
})

const source = { document_id: 3, segment_index: 0, char_start: 5, char_end: 8, quote: '甲与乙', match_level: 'exact' }

test('更新会议主题和整点只替换匹配的头两行，保留草稿、换行符和正文中的旧主题', () => {
  const next = { title: '例会 $&', meeting_date: '2026-12-03', meeting_hour: '00:00' }
  const header = '会议主题：筹备会\r\n会议时间：2026-12-01 08:00'
  const newHeader = '会议主题：例会 $&\r\n会议时间：2026-12-03 00:00'
  const body = '\r\n正文：筹备会\r\n会议主题：筹备会\r\n'
  const base = { ...fixture(), summary: header + body }, draft = draftFrom(base)
  const previous = base.summary
  base.summary = meetingSummary(base.summary, next)
  draft.summary = syncSummaryHeaders(draft.summary, previous, base.summary)
  assert.equal(draft.summary, newHeader + body)
  assert.deepEqual(buildSubmission(base, draft).patch, { revision_no: 4 })
  for (const [edited, expected] of [
    ['会议主题：手写主题\r\n会议时间：2026-12-01 08:00', '会议主题：手写主题\r\n会议时间：2026-12-03 00:00'],
    ['会议主题：筹备会\r\n会议时间：另行通知', '会议主题：例会 $&\r\n会议时间：另行通知'],
    ['完全手写的摘要', '完全手写的摘要'],
  ]) {
    draft.summary = syncSummaryHeaders(edited + body, previous, base.summary)
    assert.equal(buildSubmission(base, draft).patch.summary, expected + body)
  }
  assert.equal(meetingSummary('会议主题：独立的手写标题\n预算另议', next), '会议主题：独立的手写标题\n预算另议')
  assert.equal(meetingSummary('会议主题：过期标题\n会议时间：上周\n备注', next), newHeader.replace('\r\n', '\n') + '\n备注')
})

test('摘要和卡片按原文版本及句号去重，保留精确切片和摘要锚点，旧稿不会误报修改', () => {
  const refs = [
    { ...source, anchor_texts: ['甲', '甲'] }, { ...source, anchor_texts: ['乙', '甲', ' '] },
    { ...source, document_id: 4 }, { ...source, segment_index: 1 }, { ...source, char_start: 4 }, { ...source, char_end: 9 },
  ]
  const base = { ...fixture(), summary_source_refs: refs }
  base.action_items[0].source_refs = refs
  const draft = draftFrom(base)
  assert.equal(draft.summary_source_refs.length, 3)
  assert.deepEqual(draft.rows.find(row => row.id === 42).source_refs, draft.summary_source_refs)
  assert.equal(draft.summary_source_refs[0].char_start, 5)
  assert.deepEqual(draft.summary_source_refs[0].anchor_texts, ['甲', '乙'])
  assert.deepEqual(uniqueSentenceRefs(draft.summary_source_refs), draft.summary_source_refs)
  assert.deepEqual(buildSubmission(base, draft).patch, { revision_no: 4 })
  draft.summary_source_refs[0].anchor_texts.pop()
  assert.deepEqual(refs[0].anchor_texts, ['甲', '甲'])
  assert.equal(buildSubmission(base, draft).patch.summary_source_refs.length, 3)
})

test('摘要多个锚点、重复和重叠子句均可高亮，标签字符始终保留为纯文本', () => {
  const summary = '😀甲乙丙、甲乙\n<script>原文</script>'
  const parts = summaryFragments(summary, ['甲乙', '乙丙', '<script>', '甲乙', '', '无匹配'])
  assert.deepEqual(parts.filter(p => p.marked).map(p => p.text), ['甲乙丙', '甲乙', '<script>'])
  assert.equal(parts.map(p => p.text).join(''), summary)
  for (const anchors of [undefined, null, [], ['已删除的锚点']]) {
    assert.deepEqual(summaryFragments(summary, anchors), [{ text: summary, marked: false }])
  }
})

test('初次填写点取消仅丢弃该新卡，再次编辑点取消还原正文、行动字段和出处', () => {
  const base = fixture(), draft = draftFrom(base)
  const row = newItem('action_item', -1, true), other = newItem('question', -2), fresh = new Set([-1, -2])
  draft.rows.push(row, other)
  const cancelFirst = beginItemEdit(draft, other, fresh)
  assert.equal(confirmDraftEntry(draft, other.id, fresh), false)
  cancelFirst()
  assert.equal(draft.rows.includes(other), false)
  assert.deepEqual([...fresh], [-1])
  Object.assign(row, { content: '核对预算', owner: '李航', due_time_display: '周五', source_refs: [source] })
  assert.equal(confirmDraftEntry(draft, row.id, fresh), true)
  const cancelAgain = beginItemEdit(draft, row, fresh)
  Object.assign(row, { content: '', owner: '王悦', due_time_display: null, status: 'done' })
  row.source_refs.pop()
  cancelAgain()
  assert.ok(draft.rows.includes(row))
  assert.deepEqual([row.content, row.owner, row.due_time_display, row.status, row.source_refs, row.confirmation_source],
    ['核对预算', '李航', '周五', 'open', [source], 'unconfirmed'])
  const savedRow = draft.rows.find(item => item.id === 42)
  const cancelSaved = beginItemEdit(draft, savedRow, fresh)
  savedRow.content = '已改'
  cancelSaved()
  draft.rows = draft.rows.filter(item => item !== row)
  assert.deepEqual(buildSubmission(base, draft).patch, { revision_no: 4 })
})

test('错误提示不带业务码、排查编号或英文异常，保留有意义的长度限制', () => {
  assert.equal(userErrorText('会议原文不能为空 · 42210 · 排查编号 abcd', 42210), '会议原文不能为空')
  assert.equal(userErrorText('会议主题最多 255 个字符'), '会议主题最多 255 个字符')
  assert.equal(userErrorText('Request failed with status code 502'), '操作未成功，请重试')
  assert.doesNotMatch(userErrorText('请求参数错误 · 42200', 42200), /42200|参数/)
  assert.deepEqual(serverFieldErrors([{ field: 'body.title', message: '请填写主题 · 42200' }]), { title: '请填写主题' })
})

test('服务不可用只解释已知配置和授权原因，未知内容不回显，其他错误仍按原业务处理', () => {
  assert.match(userErrorText('尚未配置模型密钥', 50301), /模型.*配置.*重试/)
  assert.match(userErrorText('模型密钥无效或没有访问权限', 50301), /模型.*授权.*重试/)
  for (const reason of ['尚未配置语音转写服务', '未配置支持的转写提供方']) {
    assert.match(userErrorText(reason, 50301), /语音转写.*配置.*粘贴文本/)
  }
  assert.match(userErrorText('语音转写服务授权不可用', 50301), /语音转写.*授权.*粘贴/)
  for (const reason of ['', '数据库暂时不可用', '尚未配置模型密钥 key=私密内容', '授权失败\n内部日志', 'constructor']) {
    assert.equal(userErrorText(reason, 50301), '服务暂时不可用，请稍后再试')
  }
  assert.equal(userErrorText('尚未配置模型密钥', 42901), '使用人数较多，请稍后再试')
  assert.equal(userErrorText('尚未配置语音转写服务', 40905), '请先确认最新的录音校对稿')
})

const audit = (action, before_json, after_json) => auditChanges({ action, before_json, after_json })

test('增删事项只记录卡片变化，摘要待同步标记和原有出处不产生摘要记录', () => {
  const empty = { ...fixture(), summary: '核心结论（共 0 项）：暂无已确认结论。', conclusions: [], summary_source_refs: [source] }
  const filled = { ...empty, conclusions: [{ ...newItem('conclusion', 40), content: '采用草案', source_refs: [source] }],
    summary_needs_regenerate: true }
  for (const [before, after, change] of [[empty, filled, '新增卡片：采用草案'], [filled, empty, '删除卡片：采用草案']]) {
    const draft = draftFrom(before)
    draft.rows = draftFrom(after).rows
    const expected = [{ title: '已确定结论 1', items: [change] }]
    assert.deepEqual(draftChanges(before, draft), expected)
    assert.deepEqual(audit('edit', before, after), expected)
  }
})

test('同一卡片的确认、字段与出处合在一组，两种人工确认都省略自动满分及清空提醒', () => {
  const before = fixture()
  Object.assign(before.conclusions[0], { confirmation_source: 'ai_confirmed', confidence: 95, review_hint: '建议优先检查' })
  const after = structuredClone(before)
  Object.assign(after.conclusions[0], { confirmation_source: 'manual_confirmed', confidence: 100, review_hint: null })
  after.summary = '新摘要'
  after.summary_source_refs = [source]
  const moved = after.pending_items.splice(1, 1)[0]
  Object.assign(moved, { owner: '李航', due_time_display: '2026-12-04 12:00', confirmation_source: 'manual_confirmed',
    confidence: 100, review_hint: null, source_refs: [source] })
  after.action_items.push(moved)
  after.conclusions.push({ ...newItem('conclusion', 90), content: '定在周一' })
  after.pending_items.shift()
  assert.deepEqual(audit('edit', before, after), [
    { title: '会议摘要', items: ['正文：筹备会 → 新摘要', '新增出处：第 1 段'] },
    { title: '已确定结论 1', items: ['转为人工确认'] },
    { title: '已确定结论 2', items: ['新增卡片：定在周一'] },
    { title: '行动项 2', items: ['从待确认行动项移入行动项清单，并转为人工确认', '负责人：未提及 → 李航',
      '截止时间：未提及 → 2026-12-04 12:00', '新增出处：第 1 段'] },
    { title: '待确认议题 1', items: ['删除卡片：讨论预算'] },
  ])
})

test('新增议题、行动项和结论均可先保存为待确认，再确认转正', () => {
  for (const [kind, formalGroup] of [['question', 'conclusions'], ['action_item', 'action_items'], ['conclusion', 'conclusions']]) {
    const base = fixture(), draft = draftFrom(base), row = newItem(kind, -1, true), fresh = new Set([row.id])
    draft.rows.push(row)
    assert.deepEqual(groupedRows(draft)[2].add, ['question', 'action_item', 'conclusion'])
    row.content = '核对预算'
    if (kind === 'action_item') Object.assign(row, { owner: ' 李航 ', due_time_display: ' 周五 ', status: 'done' })
    assert.equal(confirmDraftEntry(draft, row.id, fresh), true)
    assert.equal(row.confirmation_source, 'unconfirmed')
    assert.ok(groupedRows(draft)[2].rows.includes(row))
    const pendingPatch = buildSubmission(base, draft).patch.items[0]
    if (kind === 'action_item') {
      assert.deepEqual(pendingPatch, { item_type: kind, content: row.content, owner: '李航', due_time_display: '周五',
        status: 'done', source_refs: [], confirmation_source: 'unconfirmed' })
    } else {
      assert.equal(pendingPatch.item_type, kind)
      if (kind === 'conclusion') assert.equal(pendingPatch.confirmation_source, 'unconfirmed')
    }
    assert.equal(confirmDraftEntry(draft, row.id, fresh), true)
    assert.ok(groupedRows(draft).find(group => group.key === formalGroup).rows.includes(row))
    assert.equal(row.confirmation_source, 'manual_confirmed')
    assert.equal(row.confidence, 100)
    const formal = buildSubmission(base, draft).patch.items
    assert.equal(formal.length, 1)
    assert.equal(formal[0].item_type, formalGroup === 'conclusions' ? 'conclusion' : 'action_item')
    assert.equal(Object.hasOwn(formal[0], 'id'), false)
    assert.equal(Object.hasOwn(formal[0], 'confirmation_source'), false)
  }
})

test('按每次保存的时间倒序展示并独立计数，同一时刻的记录也不合并', () => {
  const first = { id: 1, action: 'update_meeting', created_at: '2026-12-01T16:00:00+08:00', before_json: { title: '例会' }, after_json: { title: '例会' } }
  const second = { ...first, id: 2, created_at: '2026-12-02T10:00:00+08:00', after_json: { title: '项目例会', participants: ['王悦'] } }
  const third = { ...second, id: 3, action: 'edit', before_json: { summary: '讨论会' }, after_json: { summary: '已决定' } }
  const logs = [second, first, third]
  const entries = historyEntries(logs)
  assert.deepEqual(entries.map(({ log, count }) => [log.id, count]), [[3, 1], [2, 2], [1, 0]])
  assert.deepEqual(entries[0].changes, [{ title: '会议摘要', items: ['正文：讨论会 → 已决定'] }])
  assert.deepEqual(logs.map(log => log.id), [2, 1, 3])
})

test('自定义摘要在相邻未改行间比对，重复行按出现次数处理', () => {
  const changes = (a, b) => audit('edit', { summary: a }, { summary: b })
  const summary = (...items) => [{ title: '会议摘要', items }]
  assert.deepEqual(changes('旧开头\n共同句\n共同句\n旧结尾', '新开头\n共同句\n共同句\n新结尾'), summary(
    '第 1 行：旧开头 → 新开头', '第 4 行：旧结尾 → 新结尾'))
  assert.deepEqual(changes('甲\n甲\n乙', '甲\n乙'), summary('删除：甲'))
  assert.deepEqual(changes('甲\n乙', '新增\n甲\n乙'), summary('新增：新增'))
  assert.deepEqual(changes('甲\n乙', '乙\n甲'), summary('调整了行序或排版'))
})

test('导出名保留会议日期、中文主题和正确扩展名，清理 Windows 非法字符', () => {
  const meeting = { meeting_date: '2026-12-01', title: 'AI 应用实践分享会筹备讨论' }
  for (const format of ['docx', 'xlsx', 'md']) {
    assert.equal(exportFilename(meeting, format), '2026-12-01_AI 应用实践分享会筹备讨论.' + format)
  }
  assert.equal(exportFilename({ ...meeting, title: '  筹备/宣\\传:排*期?"<>|方案. ' }, 'md'), '2026-12-01_筹备 宣 传 排 期 方案.md')
  assert.equal(exportFilename({ ...meeting, title: '  ' }, 'xlsx'), '2026-12-01_会议纪要.xlsx')
  assert.equal(exportFilename({ ...meeting, title: '会'.repeat(100) }, 'md'), '2026-12-01_' + '会'.repeat(73) + '.md')
  const serverName = '2026-12-02_新会议主题.docx'
  assert.equal(exportFilename(meeting, 'docx', "attachment; filename*=UTF-8''" + encodeURIComponent(serverName)), serverName)
  for (const header of ["attachment; filename*=UTF-8''%ZZ", 'attachment; filename="minutes-2.docx"',
    "attachment; filename*=UTF-8''unexpected.exe"]) {
    assert.equal(exportFilename(meeting, 'docx', header), '2026-12-01_AI 应用实践分享会筹备讨论.docx')
  }
})

test('遮罩命中排除对话框内空白、子元素及伸出弹窗的已打开小时面板', () => {
  const picker = { getBoundingClientRect: () => ({ left: 30, right: 130, top: 50, bottom: 110 }) }
  const dialog = { getBoundingClientRect: () => ({ left: 10, right: 100, top: 10, bottom: 70 }),
    querySelector: selector => selector === '.hour-panel:popover-open' ? picker : null }
  const press = (target, clientX, clientY) => isBackdropPointer(dialog, { target, clientX, clientY })
  assert.equal(press(dialog, 15, 20), false)
  assert.equal(press(picker, 110, 90), false)
  assert.equal(press(dialog, 110, 90), false)
  assert.equal(press(dialog, 135, 90), true)
  dialog.querySelector = () => null
  assert.equal(press(dialog, 110, 90), true)
})
