import type { Confirmation, Item, ItemPatch, Kind, MeetingFields, Minutes, MinutesPatch, Presence, Ref } from '../types/stage1'
import { meetingTime } from './meetingForm.ts'

export type Target = 'summary' | number
export type DraftItem = Pick<Item, 'id' | 'item_type' | 'content' | 'owner' | 'owner_status' | 'due_time_display' | 'due_date_status' | 'status' |
  'source_refs' | 'confidence' | 'confirmation_source' | 'review_hint' | 'project_sync' | 'evidence_status' | 'ordinal'> & {
    confirmRequested?: boolean
  }
export interface MinutesDraft { summary: string; summary_source_refs: Ref[]; rows: DraftItem[] }
export interface ActiveSource { target: Target; index: number; source: Ref }

export const confirmationNames: Record<Confirmation, string> = {
  ai_confirmed: 'AI确认', manual_confirmed: '人工确认', unconfirmed: '待确认',
}

const equal = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)
const fields = ['content', 'owner', 'due_time_display', 'status', 'source_refs'] as const
export const kindNames = { conclusion: '结论', question: '议题', action_item: '行动项' }
export const sections = [
  { key: 'conclusions', title: '已确定结论', add: ['conclusion'] },
  { key: 'action_items', title: '行动项清单', add: ['action_item'] },
  { key: 'pending_items', title: '待确认事项', add: ['question', 'action_item', 'conclusion'] },
] as const

function allItems(minutes: Minutes) {
  return [...minutes.conclusions, ...minutes.action_items, ...minutes.pending_items]
}
export const sourceKey = (ref: Ref) => [ref.document_id, ref.segment_index].join('/')

// 一句只显示一个入口；旧稿没有完整原文时保留第一处有效切片，合并它支持的摘要子句。
export function uniqueSentenceRefs(refs: Ref[]) {
  const merged = new Map<string, Ref>()
  for (const ref of refs) {
    const key = sourceKey(ref)
    const prev = merged.get(key)
    const value = { ...(prev ?? ref) }
    if (prev?.anchor_texts || ref.anchor_texts) {
      value.anchor_texts = [...new Set([...(prev?.anchor_texts ?? []), ...(ref.anchor_texts ?? [])].filter(text => text.trim()))]
    }
    merged.set(key, value)
  }
  return [...merged.values()]
}

export function draftFrom(minutes: Minutes): MinutesDraft {
  // 表单与服务端快照分别保存引用数组，允许取消编辑并计算最小 PATCH。
  return JSON.parse(JSON.stringify({
    summary: minutes.summary, summary_source_refs: uniqueSentenceRefs(minutes.summary_source_refs),
    rows: allItems(minutes).map(row => ({ ...row, source_refs: uniqueSentenceRefs(row.source_refs) })),
  }))
}

type MeetingHeader = Pick<MeetingFields, 'title' | 'meeting_date' | 'meeting_hour'>
export function meetingSummary(summary: string, meeting: MeetingHeader) {
  // 和服务端同步相同的一对系统标题，旧稿里的过期值也能更新。
  return summary.replace(/^会议主题：[^\r\n]*(\r?\n)会议时间：[^\r\n]*/u,
    (_, newline) => '会议主题：' + meeting.title + newline + '会议时间：' + meetingTime(meeting))
}
export function syncSummaryHeaders(summary: string, before: string, after: string) {
  // 只合入已保存快照中变化的头两行，保留正在编辑的标题、正文以及原换行符。
  if (before === after) return summary
  const lines = summary.split(/(\r?\n)/)
  const old = before.split(/\r?\n/, 2), next = after.split(/\r?\n/, 2)
  if (lines[0] === old[0]) lines[0] = next[0]
  if (lines[2] !== undefined && lines[2] === old[1]) lines[2] = next[1]
  return lines.join('')
}

export function newItem(kind: Kind, localId: number, pending = kind === 'question'): DraftItem {
  return {
    project_sync: null, id: localId, item_type: kind, content: '', owner: null, owner_status: 'unmentioned',
    due_time_display: null, due_date_status: 'unmentioned', status: 'open',
    confidence: 100, confirmation_source: pending ? 'unconfirmed' : 'manual_confirmed',
    source_refs: [], evidence_status: 'manual', review_hint: null, ordinal: Number.MAX_SAFE_INTEGER,
  }
}

// 记录这次编辑的取消操作。首次填写可以丢弃整张卡，之后只撤销本次编辑。
export function beginItemEdit(draft: MinutesDraft, row: DraftItem, fresh: Set<number>) {
  if (fresh.has(row.id)) return () => {
    fresh.delete(row.id)
    draft.rows = draft.rows.filter(item => item.id !== row.id)
  }
  const before = { ...row, source_refs: [...row.source_refs] }
  return () => Object.assign(row, before)
}

const statusNames: Record<string, string> = { open: '未完成', todo: '未完成', in_progress: '进行中', done: '已完成', cancelled: '已取消' }
export const actionStatusLabel = (status: string) => statusNames[status] ?? '未记录'

export function actionFieldText(text: string | null, status: Presence) {
  return text || (status === 'tbd' ? '待确认' : '未提及')
}

export const itemLabel = (row: DraftItem) =>
  (row.confirmation_source === 'unconfirmed' ? '待确认' : '') + kindNames[row.item_type]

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

// 首次确认接纳刚填写的卡片，保留用户所选栏目；再次确认才把待确认事项转正。
export function confirmDraftEntry(draft: MinutesDraft, key: Target, fresh?: Set<number>, asPending = false) {
  if (key === 'summary') return Boolean(draft.summary.trim())
  const row = draft.rows.find(item => item.id === key)
  if (!row?.content.trim()) return false
  row.owner = row.owner?.trim() || null
  row.due_time_display = row.due_time_display?.trim() || null
  if (fresh?.delete(row.id)) return true
  if (asPending) {
    row.confirmRequested = false
    row.confirmation_source = 'unconfirmed'
    return true
  }
  if (row.item_type === 'question') row.item_type = 'conclusion'
  row.confirmRequested = true
  row.confirmation_source = 'manual_confirmed'
  row.confidence = 100
  row.review_hint = null
  row.evidence_status = row.source_refs.length ? 'verified' : 'manual'
  return true
}

export function toggleSource(active: ActiveSource | null, link: ActiveSource) {
  return active?.target === link.target && active.index === link.index ? null : link
}

// 优先按事项编号定位。旧记录只有引文时，先匹配精确区间，再匹配同一原文段落。
export function citedMinute(draft: MinutesDraft, item: unknown, ref: Ref | null) {
  const row = typeof item === 'string' && /^\d+$/.test(item) ? draft.rows.find(r => r.id === Number(item)) : undefined
  const candidates = row ? [row] : [...draft.rows, { id: 'summary' as const, source_refs: draft.summary_source_refs }]
  if (ref) {
    for (const exact of [true, false]) {
      for (const candidate of candidates) {
        const index = candidate.source_refs.findIndex(s => sourceKey(s) === sourceKey(ref) &&
          (exact ? s.char_start === ref.char_start && s.char_end === ref.char_end : s.char_start < ref.char_end && s.char_end > ref.char_start))
        if (index >= 0) return { target: candidate.id, link: { target: candidate.id, index, source: candidate.source_refs[index] } }
      }
    }
  }
  if (row) return { target: row.id, link: !ref && row.source_refs.length ? { target: row.id, index: 0, source: row.source_refs[0] } : null }
}
export function savedSource(link: ActiveSource, before: MinutesDraft, after: MinutesDraft): ActiveSource | null {
  let target = link.target
  if (typeof target === 'number' && target < 0) {
    // 新条目在同类事项中按提交顺序获得序号，保存后换回服务端编号。
    const kind = before.rows.find(row => row.id === target)?.item_type
    const local = before.rows.filter(row => row.id < 0 && row.item_type === kind)
    const known = new Set(before.rows.map(row => row.id))
    const added = after.rows.filter(row => !known.has(row.id) && row.item_type === kind).sort((a, b) => a.ordinal - b.ordinal)
    const saved = added[local.findIndex(row => row.id === target)]
    if (!saved) return null
    target = saved.id
  }
  const refs = target === 'summary' ? after.summary_source_refs : after.rows.find(row => row.id === target)?.source_refs
  const index = refs?.findIndex(ref => sourceKey(ref) === sourceKey(link.source) &&
    ref.char_start === link.source.char_start && ref.char_end === link.source.char_end) ?? -1
  return refs && index >= 0 ? { target, index, source: refs[index] } : null
}

export function summarySource(active: ActiveSource | null, preview: Ref | null) {
  return preview ?? (active?.target === 'summary' ? active.source : null)
}

function itemPatch(row: DraftItem, original: Item | undefined, hasDateWarning: boolean): ItemPatch | undefined {
  const confirmationChanged = original && original.confirmation_source !== row.confirmation_source
  const values = { ...row, owner: row.owner?.trim() || null, due_time_display: row.due_time_display?.trim() || null }
  const keys = fields.filter(key => !original ||
    !equal(key === 'source_refs' ? uniqueSentenceRefs(original.source_refs) : original[key], values[key]))
  // 已人工确认的卡片也可单独核对改期提醒，普通无改动的确认不重复提交。
  const reconfirm = original && row.confirmRequested && (hasDateWarning || keys.length > 0 ||
    row.confidence !== original.confidence || row.evidence_status !== original.evidence_status || row.review_hint !== original.review_hint)
  if (!keys.length && !confirmationChanged && !reconfirm) return
  const changes = Object.fromEntries(keys.map(key => [key, values[key]]))
  if (!original) {
    const item: ItemPatch = { item_type: row.item_type, content: row.content, ...changes }
    // 议题默认待确认；新增的结论和行动项需要显式保留待确认状态。
    if (row.item_type !== 'question' && row.confirmation_source === 'unconfirmed') item.confirmation_source = 'unconfirmed'
    return item
  }
  // 退回待确认也沿用原编号，保存后由服务端列出需要核对的项目条目。
  const item: ItemPatch = { id: row.id, ...changes }
  if (confirmationChanged && row.confirmation_source === 'unconfirmed') item.confirmation_source = 'unconfirmed'
  if ((confirmationChanged || reconfirm) && row.confirmation_source === 'manual_confirmed') item.confirm = true
  return item
}

export function buildSubmission(base: Minutes, draft: MinutesDraft) {
  const patch: MinutesPatch = { revision_no: base.revision_no }
  const itemKeys: number[] = []
  if (draft.summary !== base.summary) patch.summary = draft.summary
  if (!equal(draft.summary_source_refs, uniqueSentenceRefs(base.summary_source_refs))) patch.summary_source_refs = draft.summary_source_refs
  const original = new Map(allItems(base).map(item => [item.id, item]))
  const warnings = new Set(base.date_change_warnings?.map(warning => warning.item_id))
  for (const row of draft.rows) {
    const prev = original.get(row.id)
    original.delete(row.id)
    const item = itemPatch(row, prev, warnings.has(row.id))
    if (!item) continue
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
