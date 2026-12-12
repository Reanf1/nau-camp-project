import type { Audit, Confirmation, Kind, Minutes, Ref } from '../types/stage1'
import { actionStatusLabel, actionFieldText, confirmationNames, groupedRows, sourceKey, uniqueSentenceRefs, type MinutesDraft } from './minutesDraft.ts'

type Snapshot = NonNullable<Audit['before_json']>
type Group = 'conclusions' | 'action_items' | 'pending_items'
export interface AuditChangeGroup { title: string; items: string[] }
const groups: Record<Group, string> = { conclusions: '已确定结论', action_items: '行动项清单', pending_items: '待确认事项' }
const kinds: Record<Kind, string> = { conclusion: '结论', question: '议题', action_item: '行动项' }
function value(text: unknown) { return text === null || text === undefined || text === '' ? '未提及' : String(text) }
function people(names: unknown) { return Array.isArray(names) ? value(names.join('、')) : '未提及' }
function time(data: Snapshot) { return value([data.meeting_date, data.meeting_hour].filter(Boolean).join(' ')) }

function summaryLines(text: string) {
  return text.split('\n').map(raw => raw.trim()).filter(Boolean).map((raw, index) => {
    const colon = raw.search(/[：:]/)
    return { raw, index, label: colon > 0 ? raw.slice(0, colon).trim() : '', body: colon > 0 ? raw.slice(colon + 1).trim() : raw, block: -1 }
  })
}

function summaryChanges(before: string, after: string): string[] {
  if (before === after) return []
  const old = summaryLines(before), next = summaryLines(after)
  type Line = typeof old[number]
  function indexBy(lines: Line[], keyOf: (line: Line) => string | number) {
    const byKey = new Map<string | number, Line[]>()
    for (const line of [...lines].reverse()) {
      const key = keyOf(line), bucket = byKey.get(key)
      if (bucket) bucket.push(line)
      else byKey.set(key, [line])
    }
    return byKey
  }
  // 先逐个配对内容相同的行，即使中间插行或有重复句，也不会重复展示未改内容。
  const byText = indexBy(old, line => line.raw), remaining = new Set(old)
  let block = -1
  const changed = next.filter(line => {
    const match = byText.get(line.raw)?.pop()
    if (match) { remaining.delete(match); block = match.index; return false }
    line.block = block
    return true
  })
  // 带标题的行按标题配对，自由文本则在相邻未改行之间按顺序配对。
  block = -1
  for (const line of old) {
    if (remaining.has(line)) line.block = block
    else block = line.index
  }
  const byField = indexBy([...remaining], line => line.label || line.block)
  const changes = changed.map(line => {
    const prior = byField.get(line.label || line.block)?.pop()
    if (!prior) return '新增：' + line.raw
    remaining.delete(prior)
    const heading = line.label || (old.length > 1 || next.length > 1 ? '第 ' + (line.index + 1) + ' 行' : '正文')
    return heading + '：' + prior.body + ' → ' + line.body
  })
  for (const line of remaining) changes.push('删除：' + line.raw)
  return changes.length ? changes : ['调整了行序或排版']
}

function cards(data: Snapshot) {
  const result = new Map<number, { row: Snapshot; group: Group; name: string; label: string }>()
  for (const group of Object.keys(groups) as Group[]) {
    const rows = data[group]
    if (!Array.isArray(rows)) continue
    rows.forEach((row, index) => {
      if (typeof row?.id !== 'number') return
      const kind = kinds[row.item_type as Kind] ?? '事项'
      const name = group === 'pending_items' ? '待确认' + kind : group === 'conclusions' ? groups.conclusions : kind
      result.set(row.id, { row, group, name, label: name + ' ' + (index + 1) })
    })
  }
  return result
}

// 段号从一开始展示，同一位置在不同版本的原文中仍是不同的出处。
function refChanges(before: unknown, after: unknown): string[] {
  const bySentence = (raw: unknown) => new Map(uniqueSentenceRefs(Array.isArray(raw) ? raw : []).map(ref => [sourceKey(ref), ref]))
  const old = bySentence(before), next = bySentence(after)
  const anchors = (ref: Ref) => JSON.stringify([...(ref.anchor_texts ?? [])].sort())
  const added: Ref[] = [], moved: Ref[] = [], reanchored: Ref[] = []
  const removed = [...old.values()].filter(ref => !next.has(sourceKey(ref)))
  for (const [key, ref] of next) {
    const previous = old.get(key)
    if (!previous) {
      added.push(ref)
      continue
    }
    if (previous.char_start !== ref.char_start || previous.char_end !== ref.char_end) moved.push(ref)
    if (anchors(ref) !== anchors(previous)) reanchored.push(ref)
  }
  const sentences = (refs: Ref[]) => '第 ' + [...new Set(refs.map(ref => ref.segment_index + 1))].sort((a, b) => a - b).join('、') + ' 段'
  const changes: string[] = []
  if (added.length && removed.length) {
    const from = sentences(removed), to = sentences(added)
    changes.push('出处变更：新增' + to + '，移除' + from + (from === to ? '（来自不同原文）' : ''))
  } else if (added.length) changes.push('新增出处：' + sentences(added))
  else if (removed.length) changes.push('移除出处：' + sentences(removed))
  if (moved.length) changes.push('调整出处定位：' + sentences(moved))
  if (reanchored.length) changes.push('调整对应的摘要子句：' + sentences(reanchored))
  return changes
}

function compare(items: string[], label: string, old: string, next: string) {
  if (old !== next) items.push(label + '：' + old + ' → ' + next)
}

export function auditChanges(log: Pick<Audit, 'action' | 'before_json' | 'after_json'>): AuditChangeGroup[] {
  const before = log.before_json ?? {}, after = log.after_json ?? {}
  if (log.action === 'allocation_update') return [{ title: '项目归属', items: ['已确认会议事项的项目归属'] }]
  if (log.action === 'delete') return [{ title: '会议信息', items: ['会议已从会议列表中移除'] }]
  if (log.action === 'replace_document') return [{ title: '会议原文', items: ['已替换会议原文，之前导入的原文已保留'] }]
  if (log.action === 'regenerate_summary') return [{ title: '会议摘要', items: ['结合当前事项重新生成了会议摘要'] }]
  if (log.action === 'regenerate_items') return [{ title: '会议事项', items: ['基于最新原文重新生成了结论、行动项和待确认事项'] }]
  if (log.action === 'regenerate_overwrite') {
    const count = (group: Group) => Array.isArray(after[group]) ? after[group].length : 0
    return [{ title: '会议纪要', items: ['已根据最新原文重新生成并保存纪要', '已确定结论 ' + count('conclusions') + ' 项，行动项 ' +
      count('action_items') + ' 项，待确认事项 ' + count('pending_items') + ' 项'] }]
  }
  if (log.action === 'update_meeting') {
    const items: string[] = []
    compare(items, '会议主题', value(before.title), value(after.title))
    compare(items, '会议时间', time(before), time(after))
    compare(items, '参会人', people(before.participants), people(after.participants))
    return items.length ? [{ title: '会议信息', items }] : []
  }
  const changes: AuditChangeGroup[] = []
  const summary = [
    ...summaryChanges(String(before.summary ?? ''), String(after.summary ?? '')),
    ...refChanges(before.summary_source_refs, after.summary_source_refs),
  ]
  if (summary.length) changes.push({ title: '会议摘要', items: summary })
  // 卡片移动或删除会改变显示序号，配对必须使用稳定的条目 ID。
  const previous = cards(before)
  const warnings = new Set(Array.isArray(before.date_change_warnings) ? before.date_change_warnings.map(row => row.item_id) : [])
  for (const [id, card] of cards(after)) {
    const { row, label } = card, old = previous.get(id)
    if (!old) { changes.push({ title: label, items: ['新增卡片：' + value(row.content)] }); continue }
    previous.delete(id)
    const items: string[] = []
    const confirmed = old.row.confirmation_source !== 'manual_confirmed' && row.confirmation_source === 'manual_confirmed'
    const confirmation = (r: Snapshot) => confirmationNames[r.confirmation_source as Confirmation] ?? '未记录'
    if (old.group !== card.group) {
      items.push('从' + old.name + '移入' + groups[card.group] + (confirmed ? '，并转为人工确认' : '（' + confirmation(row) + '）'))
    } else if (confirmed) {
      items.push('转为人工确认')
    } else if (confirmation(old.row) !== confirmation(row)) {
      items.push(confirmation(old.row) + ' → ' + confirmation(row))
    } else if (old.name !== card.name) {
      items.push(old.name + ' → ' + card.name)
    }
    if (row.confirmRequested && warnings.has(id)) items.push('已核对改期后的截止时间')
    compare(items, '内容', value(old.row.content), value(row.content))
    for (const [key, state, title] of [['owner', 'owner_status', '负责人'], ['due_time_display', 'due_date_status', '截止时间']] as const) {
      const display = (r: Snapshot) => actionFieldText(String(r[key] ?? ''), r[state] === 'tbd' ? 'tbd' : 'unmentioned')
      compare(items, title, display(old.row), display(row))
    }
    const status = (r: Snapshot) => actionStatusLabel(String(r.status ?? 'open'))
    compare(items, '任务状态', status(old.row), status(row))
    // 人工确认会自动设为满分并清空提醒，确认的那一句已经说明这次操作。
    if (!confirmed) {
      const score = (r: Snapshot) => typeof r.confidence === 'number' ? r.confidence + '%' : '未记录'
      compare(items, '置信度', score(old.row), score(row))
      compare(items, '核对提醒', String(old.row.review_hint || '无'), String(row.review_hint || '无'))
    }
    items.push(...refChanges(old.row.source_refs, row.source_refs))
    if (items.length) changes.push({ title: label, items })
  }
  for (const { label, row } of previous.values()) changes.push({ title: label, items: ['删除卡片：' + value(row.content)] })
  return changes
}

// 每次保存单独计数；同一时刻的多次记录以记录编号较大的在前。
export function historyEntries(logs: Audit[]) {
  return [...logs].sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at) || b.id - a.id)
    .map(log => {
      const changes = auditChanges(log)
      return { log, changes, count: changes.reduce((sum, group) => sum + group.items.length, 0) }
    })
}

// 本次修改和已落库记录使用同一套逐行、逐卡对比，临时 ID 可区分正文相同的新卡。
export function draftChanges(base: Minutes, draft: MinutesDraft) {
  const after: Snapshot = { summary: draft.summary, summary_source_refs: draft.summary_source_refs }
  for (const group of groupedRows(draft)) {
    after[group.key] = group.rows.map(row => ({ ...row, owner: row.owner?.trim() || null, due_time_display: row.due_time_display?.trim() || null }))
  }
  return auditChanges({ action: 'edit', before_json: { ...base }, after_json: after })
}
