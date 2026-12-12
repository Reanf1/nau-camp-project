import assert from 'node:assert/strict'
import test from 'node:test'
import { codepoints, highlightSegment, segmentRef, summaryFragments } from '../src/utils/codepoint.ts'
import { beginItemEdit, buildSubmission, confirmDraftEntry, draftFrom, firstEmpty, groupedRows, newItem, savedSource, serverTarget } from '../src/utils/minutesDraft.ts'
import { exportFilename } from '../src/utils/exportFilename.ts'
import { answer, useSavedMinutes } from '../src/utils/decisions.ts'
import { applyRegeneratedSection, documentVersions } from '../src/utils/workbench.ts'
import { draftChanges, historyEntries } from '../src/utils/auditChanges.ts'
import { userErrorText } from '../src/utils/errorText.ts'
import { currentMeetingTime, parseMeetingDate, parseMeetingHour, serverFieldErrors, validateMeeting } from '../src/utils/meetingForm.ts'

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

test('没有已保存纪要时用零校验版本，生成失败的旧稿不能作为依据', () => {
  assert.deepEqual(documentVersions(undefined, null), { expected_document_id: null, expected_revision_no: 0 })
  assert.deepEqual(documentVersions({ id: 3 }, { status: 'failed', revision_no: 4 }), { expected_document_id: 3, expected_revision_no: 0 })
})

test('生成摘要前保存失败要中止，选择使用已保存内容时不写草稿', async () => {
  const pending = useSavedMinutes('summary', true, async () => false)
  answer('accept')
  assert.equal(await pending, false)
  const saved = useSavedMinutes('summary', true, () => assert.fail('不应保存当前草稿'))
  answer('discard')
  assert.equal(await saved, true)
})

const source = { document_id: 3, segment_index: 0, char_start: 5, char_end: 8, quote: '甲与乙', match_level: 'exact' }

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
  assert.deepEqual(buildSubmission(items, draft).patch, { revision_no: 6, summary: '未保存的手写摘要', summary_source_refs: [] })
})

test('AI 确认和三类待确认卡只改草稿，保存时统一提交确认，议题归入正式结论', () => {
  const base = fixture()
  base.conclusions[0].confirmation_source = 'ai_confirmed'
  const draft = draftFrom(base)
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
})

test('单栏时间与负责人可分别编辑或显式清空，保留未改字段及快照', () => {
  const base = fixture(), draft = draftFrom(base)
  const row = draft.rows.find(row => row.id === 42)
  row.due_time_display = '周五午饭前'
  assert.deepEqual(buildSubmission(base, draft).patch.items, [{ id: 42, due_time_display: '周五午饭前' }])
  Object.assign(row, { owner: null, due_time_display: '   ' })
  assert.deepEqual(buildSubmission(base, draft).patch.items, [{ id: 42, owner: null, due_time_display: null }])
  assert.equal(base.action_items[0].owner, '王悦')
})

test('空项位置与可见栏目顺序一致，后端下标对应本次 PATCH 中的新草稿', () => {
  const base = fixture(), draft = draftFrom(base)
  draft.rows.push(newItem('conclusion', -1), newItem('question', -2))
  draft.rows.find(row => row.id === 11).content += '上限'
  assert.equal(firstEmpty(draft), -1)
  const { itemKeys } = buildSubmission(base, draft)
  assert.deepEqual(itemKeys, [11, -1, -2])
  assert.equal(serverTarget({ target: 'item', item_id: null, item_type: 'question', item_index: 2 }, itemKeys), -2)
  assert.equal(serverTarget({ target: 'item', item_id: 11, item_index: 1 }, itemKeys), 11)
  draft.summary = '  '
  assert.equal(firstEmpty(draft), 'summary')
})

test('必填项、午夜和日期边界校验，嵌套错误定位到参会人', () => {
  const fields = { title: '  ', meeting_date: '', meeting_hour: '' }
  assert.deepEqual(Object.keys(validateMeeting(fields)), ['title', 'meeting_date', 'meeting_hour'])
  const valid = { title: '筹备会', meeting_date: '2026-12-01', meeting_hour: '00:00' }
  assert.deepEqual(validateMeeting(valid), {})
  assert.equal(parseMeetingHour(' 9:00 '), '09:00')
  assert.equal(parseMeetingHour('12:60'), null)
  assert.equal(parseMeetingDate('2026-02-29'), null)
  assert.deepEqual(serverFieldErrors([{ field: 'body.meeting_hour', message: 'Field required' },
    { field: 'body.participants.1', message: '姓名过长' }]), { meeting_hour: '请输入有效的小时和分钟', participants: '姓名过长' })
})

test('新建会议按北京时间取当前分钟，跨日时同步更新日期', () => {
  assert.deepEqual(currentMeetingTime(new Date('2026-11-30T16:59:59Z')), { meeting_date: '2026-12-01', meeting_hour: '00:59' })
})

test('摘要与卡片的出处按版本和原句去重，旧稿不会误报修改', () => {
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
  assert.deepEqual(buildSubmission(base, draft).patch, { revision_no: 4 })
})

test('摘要多个锚点、重复和重叠子句均可高亮，标签字符始终保留为纯文本', () => {
  const summary = '😀甲乙丙、甲乙\n<script>原文</script>'
  const parts = summaryFragments(summary, ['甲乙', '乙丙', '<script>', '甲乙', '', '无匹配'])
  assert.deepEqual(parts.filter(p => p.marked).map(p => p.text), ['甲乙丙', '甲乙', '<script>'])
  assert.equal(parts.map(p => p.text).join(''), summary)
})

test('初次填写点取消仅丢弃该新卡，再次编辑点取消还原正文、行动字段和出处', () => {
  const base = fixture(), draft = draftFrom(base)
  const row = newItem('action_item', -1, true), other = newItem('question', -2), fresh = new Set([-1, -2])
  draft.rows.push(row, other)
  const cancelFirst = beginItemEdit(draft, other, fresh)
  assert.equal(confirmDraftEntry(draft, other.id, fresh), false)
  cancelFirst()
  assert.equal(draft.rows.includes(other), false)
  Object.assign(row, { content: '核对预算', owner: '李航', due_time_display: '周五', source_refs: [source] })
  assert.equal(confirmDraftEntry(draft, row.id, fresh), true)
  const cancelAgain = beginItemEdit(draft, row, fresh)
  Object.assign(row, { content: '', owner: '王悦', due_time_display: null, status: 'done' })
  row.source_refs.pop()
  cancelAgain()
  assert.ok(draft.rows.includes(row))
  assert.deepEqual([row.content, row.owner, row.due_time_display, row.status, row.source_refs, row.confirmation_source],
    ['核对预算', '李航', '周五', 'open', [source], 'unconfirmed'])
})

test('未知配置错误不回显敏感内容，其他错误仍按业务编号处理', () => {
  assert.equal(userErrorText('会议原文不能为空 · 42210 · 排查编号 abcd', 42210), '会议原文不能为空')
  assert.equal(userErrorText('Request failed with status code 502'), '操作未成功，请重试')
  assert.match(userErrorText('未配置支持的转写提供方', 50301), /粘贴文本/)
  assert.equal(userErrorText('尚未配置模型密钥 key=私密内容', 50301), '服务暂时不可用，请稍后再试')
  assert.equal(userErrorText('尚未配置模型密钥', 42901), '使用人数较多，请稍后再试')
})

test('修改记录将转正、字段和出处归在同一卡片下，省略自动分数变化', () => {
  const before = fixture()
  const after = structuredClone(before)
  const moved = after.pending_items.splice(1, 1)[0]
  Object.assign(moved, { owner: '李航', due_time_display: '2026-12-04 12:00', confirmation_source: 'manual_confirmed',
    confidence: 100, review_hint: null, source_refs: [source] })
  after.action_items.push(moved)
  const created_at = '2026-12-01T08:00:00Z'
  const [{ changes, count }] = historyEntries([
    { id: 1, created_at, action: 'replace_document' },
    { id: 2, created_at, action: 'edit', before_json: before, after_json: after },
  ])
  assert.equal(count, 4)
  assert.deepEqual(changes, [
    { title: '行动项 2', items: ['从待确认行动项移入行动项清单，并转为人工确认', '负责人：未提及 → 李航',
      '截止时间：未提及 → 2026-12-04 12:00', '新增出处：第 1 段'] },
  ])
})

test('新增行动项首次确认仍待核对，再次确认才进入正式区', () => {
  const base = fixture(), draft = draftFrom(base)
  const row = newItem('action_item', -1, true), fresh = new Set([row.id])
  Object.assign(row, { content: '核对预算', owner: ' 李航 ', due_time_display: ' 周五 ', status: 'done' })
  draft.rows.push(row)
  confirmDraftEntry(draft, row.id, fresh)
  const fields = { item_type: 'action_item', content: row.content, owner: '李航', due_time_display: '周五', status: 'done', source_refs: [] }
  assert.deepEqual(buildSubmission(base, draft).patch.items, [{ ...fields, confirmation_source: 'unconfirmed' }])
  confirmDraftEntry(draft, row.id, fresh)
  assert.ok(groupedRows(draft).find(group => group.key === 'action_items').rows.includes(row))
  assert.deepEqual(buildSubmission(base, draft).patch.items, [fields])
})

test('导出名保留会议日期、中文主题和正确扩展名，清理 Windows 非法字符', () => {
  const meeting = { meeting_date: '2026-12-01', title: 'AI 应用实践分享会筹备讨论' }
  assert.equal(exportFilename({ ...meeting, title: '  筹备/宣\\传:排*期?"<>|方案. ' }, 'md'), '2026-12-01_筹备 宣 传 排 期 方案.md')
  const serverName = '2026-12-02_新会议主题.docx'
  assert.equal(exportFilename(meeting, 'docx', "attachment; filename*=UTF-8''" + encodeURIComponent(serverName)), serverName)
  assert.equal(exportFilename(meeting, 'docx', "attachment; filename*=UTF-8''unexpected.exe"), '2026-12-01_AI 应用实践分享会筹备讨论.docx')
})
