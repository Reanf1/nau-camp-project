import type { Audit, Confirmation, Kind, Minutes, Ref } from '../types/stage1'
import { actionFieldText, confirmationNames, groupedRows, sourceKey, uniqueSentenceRefs, type MinutesDraft } from './minutesDraft.ts'

type Snapshot = NonNullable<Audit['before_json']>
type Group = 'conclusions' | 'action_items' | 'pending_items'
const groups: Record<Group, string> = { conclusions: '已确定结论', action_items: '行动项清单', pending_items: '待确认事项' }
const kinds: Record<Kind, string> = { conclusion: '结论', question: '议题', action_item: '行动项' }
function value(text: unknown) { return text === null || text === undefined || text === '' ? '未提及' : String(text) }
function people(names: unknown) { return Array.isArray(names) ? value(names.join('、')) : '未提及' }
function time(data: Snapshot) { return value([data.meeting_date, data.meeting_hour].filter(Boolean).join(' ')) }

function summaryLines(text: string) {
  return text.split(/\r?\n/).map(raw => raw.trim()).filter(Boolean).map((raw, index) => {
    const parts = /^([^：:]+?)(（共[^）]+）)?[：:](.*)$/u.exec(raw)
    return { raw, index, label: parts?.[1].trim() ?? '', body: parts ? ((parts[2] ?? '') + parts[3]).trim() : raw, block: -1 }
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
    if (!prior) return '会议摘要 · 新增：' + line.raw
    remaining.delete(prior)
    const heading = line.label || (old.length > 1 || next.length > 1 ? '第 ' + (line.index + 1) + ' 行' : '')
    return '会议摘要' + (heading ? ' · ' + heading : '') + '：' + prior.body + ' → ' + line.body
  })
  for (const line of remaining) changes.push('会议摘要 · 删除：' + line.raw)
  return changes.length ? changes : ['会议摘要 · 调整了行序或排版']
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

// 同一句里的不同片段可能有相同的文字，仍按原文位置辨别出处变化。
function compareRefs(changes: string[], label: string, before: unknown, after: unknown) {
  const refs = (raw: unknown): Ref[] => Array.isArray(raw) ? uniqueSentenceRefs(raw) : []
  const old = refs(before), next = refs(after)
  const keys = (list: Ref[]) => list.map(ref => [sourceKey(ref), ref.char_start, ref.char_end, ref.anchor_texts ?? []])
  if (JSON.stringify(keys(old)) === JSON.stringify(keys(next))) return
  const describe = (list: Ref[]) => list.map(ref => '第 ' + (ref.segment_index + 1) + ' 句「' + ref.quote + '」').join('、') || '无'
  const from = describe(old), to = describe(next)
  changes.push(from === to ? label + '：已调整引用位置或对应子句' : label + '：' + from + ' → ' + to)
}

export function auditChanges(log: Pick<Audit, 'action' | 'before_json' | 'after_json'>): string[] {
  const before = log.before_json ?? {}, after = log.after_json ?? {}
  const changes: string[] = []
  const compare = (label: string, old: string, next: string) => {
    if (old !== next) changes.push(label + '：' + old + ' → ' + next)
  }
  if (log.action === 'delete') return ['会议已从会议列表中移除']
  if (log.action === 'replace_document') return ['已替换会议原文，之前导入的原文已保留']
  if (log.action === 'regenerate_overwrite') {
    const count = (group: Group) => Array.isArray(after[group]) ? after[group].length : 0
    return ['已根据最新原文重新生成并保存纪要', '已确定结论 ' + count('conclusions') + ' 项，行动项 ' +
      count('action_items') + ' 项，待确认事项 ' + count('pending_items') + ' 项']
  }
  if (log.action === 'update_meeting') {
    compare('会议主题', value(before.title), value(after.title))
    compare('会议时间', time(before), time(after))
    compare('参会人', people(before.participants), people(after.participants))
    return changes.length ? changes : ['会议信息与之前相同']
  }
  changes.push(...summaryChanges(String(before.summary ?? ''), String(after.summary ?? '')))
  compareRefs(changes, '摘要出处', before.summary_source_refs, after.summary_source_refs)
  // 卡片移动或删除会改变显示序号，配对必须使用稳定的条目 ID。
  const previous = cards(before)
  for (const [id, card] of cards(after)) {
    const { row, label } = card, old = previous.get(id)
    if (!old) { changes.push('新增' + label + '：' + value(row.content)); continue }
    previous.delete(id)
    const confirmation = (r: Snapshot) => confirmationNames[r.confirmation_source as Confirmation] ?? '未记录'
    if (old.group !== card.group) {
      changes.push(label + ' · ' + old.name + ' → ' + groups[card.group] + '（' + confirmation(row) + '）')
    } else if (confirmation(old.row) !== confirmation(row)) {
      changes.push(label + ' · ' + confirmation(old.row) + ' → ' + confirmation(row))
    } else if (old.name !== card.name) {
      changes.push(label + ' · ' + old.name + ' → ' + card.name)
    }
    compare(label + ' · 内容', value(old.row.content), value(row.content))
    for (const [key, state, title] of [['owner', 'owner_status', '负责人'], ['due_time_display', 'due_date_status', '截止时间']]) {
      const display = (r: Snapshot) => actionFieldText(String(r[key] ?? ''), r[state] === 'tbd' ? 'tbd' : 'unmentioned')
      compare(label + ' · ' + title, display(old.row), display(row))
    }
    const status = (r: Snapshot) => r.status === 'done' ? '已完成' : '未完成'
    compare(label + ' · 任务状态', status(old.row), status(row))
    if (old.row.confidence !== row.confidence) {
      const score = (r: Snapshot) => typeof r.confidence === 'number' ? r.confidence + '%' : '未记录'
      compare(label + ' · 置信度', score(old.row), score(row))
    }
    compare(label + ' · 核对提醒', String(old.row.review_hint || '无'), String(row.review_hint || '无'))
    compareRefs(changes, label + ' · 出处', old.row.source_refs, row.source_refs)
  }
  for (const { label, row } of previous.values()) changes.push('删除' + label + '：' + value(row.content))
  return changes
}

// 本次修改和已落库记录使用同一套逐行、逐卡对比，临时 ID 可区分正文相同的新卡。
export function draftChanges(base: Minutes, draft: MinutesDraft) {
  const after: Snapshot = { summary: draft.summary, summary_source_refs: draft.summary_source_refs }
  for (const group of groupedRows(draft)) {
    after[group.key] = group.rows.map(row => ({ ...row, owner: row.owner?.trim() || null, due_time_display: row.due_time_display?.trim() || null }))
  }
  return auditChanges({ action: 'edit', before_json: { ...base }, after_json: after })
}
