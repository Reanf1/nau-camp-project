import assert from 'node:assert/strict'
import test from 'node:test'
import { codepoints, highlightSegment, segmentRef } from '../src/utils/codepoint.ts'
import { buildPatch, draftFrom, newItem } from '../src/utils/minutesDraft.ts'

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
    before: '重', mark: '复句', after: '。',
  })
  assert.deepEqual(highlightSegment(points, { segment_index: 1, char_start: 3, char_end: 7 }, source), {
    before: '重复句。', mark: '', after: '',
  })
})

test('PATCH 区分清空、未修改、新增和删除，保留保存前的快照', () => {
  const row = { ...newItem('action_item', 1), content: '整理议程', owner: '王悦', owner_status: 'explicit' }
  const base = {
    revision_no: 4, summary: '摘要', summary_source_refs: [], questions: [], review_items: [],
    conclusions: [{ ...newItem('conclusion', 2), content: '已确认' }], action_items: [row],
  }
  const draft = draftFrom(base)
  assert.deepEqual(buildPatch(base, draft), { revision_no: 4 })
  draft.rows = draft.rows.filter(item => item.id !== 2)
  Object.assign(draft.rows[0], { owner: null, owner_status: 'tbd' })
  draft.rows.push({ ...newItem('question', -1), content: '确认日期' })
  const patch = buildPatch(base, draft)
  assert.equal(patch.revision_no, 4)
  assert.deepEqual(patch.items[0], { id: 1, owner: null, owner_status: 'tbd' })
  assert.equal(patch.items[1].item_type, 'question')
  assert.equal(Object.hasOwn(patch.items[1], 'id'), false)
  assert.deepEqual(patch.delete_item_ids, [2])
  assert.equal(Object.hasOwn(patch, 'summary'), false)
  assert.equal(row.owner, '王悦')
})
