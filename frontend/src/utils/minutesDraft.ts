import type { Item, Kind, Minutes, MinutesPatch, Ref } from '../types/stage1'

export type Target = 'summary' | number
export type DraftItem = Pick<Item, 'id' | 'item_type' | 'content' | 'owner' | 'due_time_display' | 'status' |
  'source_refs' | 'confidence' | 'confirmation_source' | 'review_hint' | 'evidence_status' | 'ordinal'> & { confirm?: true }
export interface MinutesDraft { summary: string; summary_source_refs: Ref[]; rows: DraftItem[] }
export interface ActiveSource { target: Target; index: number; source: Ref }

const fields = ['content', 'owner', 'due_time_display', 'status', 'source_refs'] as const
const kinds = { conclusion: '结论', question: '议题', action_item: '行动项' }
export const sections = [
  { key: 'conclusions', title: '已确定结论', add: 'conclusion' },
  { key: 'action_items', title: '行动项清单', add: 'action_item' },
  { key: 'pending_items', title: '待确认事项', add: 'question' },
] as const

function allItems(minutes: Minutes) {
  return [...minutes.conclusions, ...minutes.action_items, ...minutes.pending_items]
}
export function draftFrom(minutes: Minutes): MinutesDraft {
  // 表单与服务端快照分别保存引用数组，允许取消编辑并计算最小 PATCH。
  return JSON.parse(JSON.stringify({
    summary: minutes.summary, summary_source_refs: minutes.summary_source_refs, rows: allItems(minutes),
  }))
}

export function newItem(kind: Kind, localId: number): DraftItem {
  return {
    id: localId, item_type: kind, content: '', owner: null, due_time_display: null, status: 'open',
    confidence: 100, confirmation_source: kind === 'question' ? 'unconfirmed' : 'manual_confirmed',
    source_refs: [], evidence_status: 'manual', review_hint: null, ordinal: Number.MAX_SAFE_INTEGER,
  }
}

export function confirmItem(row: DraftItem) {
  if (row.item_type === 'question') row.item_type = 'conclusion'
  row.confirm = true
  row.confirmation_source = 'manual_confirmed'
  row.confidence = 100
  row.review_hint = null
  row.evidence_status = row.source_refs.length ? 'verified' : 'manual'
}

export const itemLabel = (row: DraftItem) =>
  (row.confirmation_source === 'unconfirmed' ? '待确认' : '') + kinds[row.item_type]

export function groupedRows(draft: MinutesDraft) {
  const groups: Record<typeof sections[number]['key'], DraftItem[]> = { conclusions: [], action_items: [], pending_items: [] }
  for (const row of draft.rows) {
    if (row.confirmation_source === 'unconfirmed') groups.pending_items.push(row)
    else if (row.item_type === 'action_item') groups.action_items.push(row)
    else groups.conclusions.push(row)
  }
  groups.pending_items.sort((a, b) => Number(Boolean(b.review_hint)) - Number(Boolean(a.review_hint)) ||
    a.confidence - b.confidence || a.ordinal - b.ordinal)
  return sections.map(section => ({ ...section, rows: groups[section.key] }))
}

export function emptyMessage(draft: MinutesDraft, target: Target) {
  if (target === 'summary') return '会议摘要不能为空'
  for (const group of groupedRows(draft)) {
    const index = group.rows.findIndex(row => row.id === target)
    if (index >= 0) return group.title + ' · ' + itemLabel(group.rows[index]) + ' ' + (index + 1) + ' 内容不能为空'
  }
  return ''
}
export function firstEmpty(draft: MinutesDraft): Target | undefined {
  if (!draft.summary.trim()) return 'summary'
  for (const group of groupedRows(draft)) {
    const row = group.rows.find(item => !item.content.trim())
    if (row) return row.id
  }
}

export function buildSubmission(base: Minutes, draft: MinutesDraft) {
  const patch: MinutesPatch = { revision_no: base.revision_no }
  const itemKeys: number[] = []
  if (draft.summary !== base.summary) patch.summary = draft.summary
  const equal = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)
  if (!equal(draft.summary_source_refs, base.summary_source_refs)) patch.summary_source_refs = draft.summary_source_refs
  const original = new Map(allItems(base).map(item => [item.id, item]))
  for (const row of draft.rows) {
    const prev = original.get(row.id)
    original.delete(row.id)
    // 直接点工具栏保存也按单栏输入的语义处理空白，显式清空可空字段。
    const values = { ...row, owner: row.owner?.trim() || null, due_time_display: row.due_time_display?.trim() || null }
    const entries = fields.filter(key => !prev || !equal(prev[key], values[key])).map(key => [key, values[key]])
    if (!entries.length && !row.confirm) continue
    const changes = Object.fromEntries(entries)
    // confirm 由后端负责转换议题、计分与落库；显示用的置信度不回写。
    if (row.confirm) changes.confirm = true
    const item = prev ? { id: row.id, ...changes } : { item_type: row.item_type, content: row.content, ...changes }
    patch.items ??= []
    patch.items.push(item)
    itemKeys.push(row.id)
  }
  if (original.size) patch.delete_item_ids = Array.from(original.keys())
  return { patch, itemKeys }
}

export function serverTarget(data: unknown, itemKeys: number[]): Target | undefined {
  if (!data || typeof data !== 'object' || !('target' in data)) return
  if (data.target === 'summary') return 'summary'
  if (data.target !== 'item') return
  if ('item_id' in data && typeof data.item_id === 'number') return data.item_id
  // 新条目没有服务端 ID，索引对应本次请求的 items，而非界面的分组顺序。
  if ('item_index' in data && typeof data.item_index === 'number') return itemKeys[data.item_index]
}
