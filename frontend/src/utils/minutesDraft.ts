import type { Item, Kind, Minutes, MinutesPatch, Ref, WritableItem } from '../types/stage1'

export type DraftItem = WritableItem & Pick<Item, 'id' | 'evidence_status' | 'review_hint'>
export interface MinutesDraft { summary: string; summary_source_refs: Ref[]; rows: DraftItem[] }

const fields = ['item_type', 'content', 'owner', 'owner_status', 'due_date', 'due_date_raw',
  'due_date_status', 'status', 'source_refs'] as const

export function allItems(minutes: Minutes) {
  return [...minutes.conclusions, ...minutes.questions, ...minutes.action_items, ...minutes.review_items]
}

export function draftFrom(minutes: Minutes): MinutesDraft {
  // 服务端快照与表单使用独立引用，冲突或保存失败时仍能比较并保留草稿。
  return JSON.parse(JSON.stringify({
    summary: minutes.summary, summary_source_refs: minutes.summary_source_refs, rows: allItems(minutes),
  }))
}

export function newItem(kind: Kind, localId: number): DraftItem {
  return {
    id: localId, item_type: kind, content: '', owner: null, owner_status: 'unmentioned',
    due_date: null, due_date_raw: null, due_date_status: 'unmentioned', status: 'open',
    source_refs: [], evidence_status: 'manual', review_hint: null,
  }
}

const equal = (left: unknown, right: unknown) => JSON.stringify(left) === JSON.stringify(right)

export function buildPatch(base: Minutes, draft: MinutesDraft): MinutesPatch {
  const patch: MinutesPatch = { revision_no: base.revision_no }
  if (draft.summary !== base.summary) patch.summary = draft.summary
  if (!equal(draft.summary_source_refs, base.summary_source_refs)) patch.summary_source_refs = draft.summary_source_refs
  const original = new Map(allItems(base).map(item => [item.id, item]))
  for (const row of draft.rows) {
    const prev = original.get(row.id)
    original.delete(row.id)
    const entries = fields.filter(key => !prev || !equal(prev[key], row[key])).map(key => [key, row[key]])
    if (!entries.length) continue
    const changes = Object.fromEntries(entries)
    const item = prev ? { id: row.id, ...changes } : { item_type: row.item_type, content: row.content, ...changes }
    patch.items ??= []
    patch.items.push(item)
  }
  if (original.size) patch.delete_item_ids = Array.from(original.keys())
  return patch
}
