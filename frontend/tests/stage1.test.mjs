import assert from 'node:assert/strict'
import test from 'node:test'
import { codepoints, highlightSegment, segmentRef } from '../src/utils/codepoint.ts'
import { buildSubmission, confirmItem, draftFrom, emptyMessage, firstEmpty, groupedRows, newItem, serverTarget } from '../src/utils/minutesDraft.ts'

import { hours, meetingTime, serverFieldErrors, validateMeeting } from '../src/utils/meetingForm.ts'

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

test('只隐藏句首与标签完全相同的说话人及冒号，保留正文中的人名', () => {
  for (const prefix of ['陈晨：', '陈晨 \t:  ']) {
    const points = codepoints(prefix + '先记着，陈晨：今天不定抽奖。')
    const segment = { speaker: '陈晨', segment_index: 0, char_start: 0, char_end: points.length }
    assert.deepEqual(highlightSegment(points, segment), {
      speaker: '陈晨', before: '先记着，陈晨：今天不定抽奖。', mark: '', after: '',
    })
  }
  for (const text of ['赵宁：我来确认。', '陈晨今天记录。', '转述陈晨：我来确认。']) {
    const points = codepoints(text)
    const line = highlightSegment(points, { speaker: '陈晨', segment_index: 0, char_start: 0, char_end: points.length })
    assert.equal(line.speaker, '陈晨')
    assert.equal(line.before, text)
  }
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

test('旧文档的标题不显示发言人标签，标题文字仍可整句高亮', () => {
  for (const title of ['第一场会议', '会议形式', '会议时间']) {
    const text = title + '：筹备讨论。'
    const points = codepoints(text)
    const segment = { speaker: title, segment_index: 0, char_start: 0, char_end: points.length }
    assert.deepEqual(highlightSegment(points, segment), { speaker: null, before: text, mark: '', after: '' })
    assert.equal(highlightSegment(points, segment, segmentRef({ id: 4 }, segment, points)).mark, text)
  }
})

function fixture() {
  return {
    revision_no: 4, summary: '筹备会', summary_source_refs: [],
    conclusions: [{ ...newItem('conclusion', 41), content: '采用草案' }],
    action_items: [{ ...newItem('action_item', 42), content: '发送草案', owner: '王悦', due_time_display: '2026-12-03 20:00' }],
    pending_items: [
      { ...newItem('question', 11), content: '讨论预算', confidence: 71, ordinal: 1 },
      { ...newItem('action_item', 12), content: '复核资金', confirmation_source: 'unconfirmed', confidence: 83, review_hint: '建议优先检查', ordinal: 2 },
      { ...newItem('conclusion', 13), content: '待定结论', confirmation_source: 'unconfirmed', confidence: 72, ordinal: 3 },
    ],
  }
}

test('待确认事项优先提示置顶，三类确认均保留 ID 并发出一次 confirm', () => {
  const base = fixture(), draft = draftFrom(base)
  const pending = groupedRows(draft)[2].rows
  assert.deepEqual(pending.map(row => row.id), [12, 11, 13])
  pending.forEach(confirmItem)
  const groups = groupedRows(draft)
  assert.deepEqual(groups.map(group => group.rows.map(row => row.id)), [[41, 11, 13], [42, 12], []])
  for (const row of pending) {
    assert.equal(row.confirmation_source, 'manual_confirmed')
    assert.equal(row.confidence, 100)
    assert.equal(row.review_hint, null)
  }
  assert.deepEqual(buildSubmission(base, draft).patch, {
    revision_no: 4, items: [11, 12, 13].map(id => ({ id, confirm: true })),
  })
  assert.equal(base.pending_items[0].item_type, 'question')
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
  assert.equal(hours.at(-1), '23:00')
  const valid = { title: '筹备会', meeting_date: '2026-12-01', meeting_hour: '00:00' }
  assert.deepEqual(validateMeeting(valid), {})
  assert.equal(meetingTime(valid), '2026-12-01 00:00')
  assert.deepEqual(serverFieldErrors([{ field: 'body.meeting_hour', message: 'Field required' },
    { field: 'body.participants.1', message: '姓名过长' }]), { meeting_hour: '请选择有效整点', participants: '姓名过长' })
})
