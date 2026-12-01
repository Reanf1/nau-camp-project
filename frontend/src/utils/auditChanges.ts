import type { Audit, Confirmation, Kind, Minutes, Ref } from '../types/stage1'
import { actionFieldText, confirmationNames, groupedRows, sourceKey, uniqueSentenceRefs, type MinutesDraft } from './minutesDraft.ts'

type Snapshot = NonNullable<Audit['before_json']>
type Group = 'conclusions' | 'action_items' | 'pending_items'
export interface AuditChangeGroup { title: string; items: string[] }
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
  // 只忽略系统栏目标题里的统计，用户在正文和自定义栏目中写的数量仍参与比较。
  const counts = /^([ \t]*(?:核心结论|行动待办))[ \t]*[（(]\s*共\s*\d+\s*项(?:\s*[，,]\s*另有\s*\d+\s*项\s*待确认)?\s*[）)](?=[ \t]*[：:])/gmu
  before = before.replace(counts, '$1')
  after = after.replace(counts, '$1')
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
function refChanges(before: unknown, after: unknown, automatic?: Map<string, Ref>): string[] {
  const bySentence = (raw: unknown) => new Map(uniqueSentenceRefs(Array.isArray(raw) ? raw : []).map(ref => [sourceKey(ref), ref]))
  const old = bySentence(before), next = bySentence(after)
  const anchors = (ref: Ref) => JSON.stringify([...(ref.anchor_texts ?? [])].sort())
  const sameRange = (a: Ref | undefined, b: Ref) => a?.char_start === b.char_start && a?.char_end === b.char_end
  const added: Ref[] = [], removed = [...old.values()].filter(ref => !next.has(sourceKey(ref)) && (!automatic || automatic.has(sourceKey(ref))))
  const moved: Ref[] = [], reanchored: Ref[] = []
  for (const [key, ref] of next) {
    const previous = old.get(key), auto = automatic?.get(key)
    // 同一段也可同时发生自动更新子句和手动改定位，分别对比两者。
    const autoRange = sameRange(auto, ref), autoAnchors = auto && anchors(auto) === anchors(ref)
    if (!previous) {
      if (!(autoRange && autoAnchors)) added.push(ref)
      continue
    }
    if (!sameRange(previous, ref) && !autoRange) moved.push(ref)
    if (anchors(ref) !== anchors(previous) && !autoAnchors) reanchored.push(ref)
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

function summaryAudit(before: Snapshot, after: Snapshot, preview: boolean) {
  const old = String(before.summary ?? ''), next = String(after.summary ?? '')
  const oldRefs = before.summary_source_refs, newRefs = after.summary_source_refs
  const detailed = () => [...summaryChanges(old, next), ...refChanges(oldRefs, newRefs)]
  const lines = old.split('\n'), updated = next.split('\n')
  // 只有生成的标准摘要会随卡片同步，自定义摘要及手动改写的行按原文对比。
  if (!lines[0]?.startsWith('会议主题：') || !lines[1]?.startsWith('会议时间：') || !lines[2]?.startsWith('本次会议主要讨论：') ||
      !/^核心结论（共 \d+ 项）：/.test(lines[3] ?? '') || !/^行动待办（共 \d+ 项，另有 \d+ 项待确认）：/.test(lines[4] ?? '') ||
      (preview && old !== next)) return detailed()

  const notes: string[] = [], appended: Ref[] = []
  for (const [index, group, label, empty] of [[3, 'conclusions', '核心结论', '暂无已确认结论。'], [4, 'action_items', '行动待办', '暂无已确认行动项。']] as const) {
    const previous = before[group], rows = after[group]
    if (!Array.isArray(previous) || !Array.isArray(rows) || Boolean(previous.length) === Boolean(rows.length)) continue
    const priorBody = lines[index].slice(lines[index].indexOf('：') + 1)
    if ((priorBody === empty) !== Boolean(rows.length)) continue
    if (!preview) {
      const line = updated[index]
      if (!line?.startsWith(label + '（共 ') || !line.includes('）：')) return detailed()
      const body = line.slice(line.indexOf('）：') + 2)
      const phrases = new Set<string>()
      for (const row of rows.slice(0, 4)) {
        if (typeof row?.content !== 'string') return detailed()
        const content = row.content.replace(/[。；;]+$/u, '')
        const forms = [content]
        if (group === 'action_items' && row.owner && row.owner_status === 'explicit') {
          forms.unshift(row.owner + content.replace(/^(我这边|我|由我|那你|你)/u, ''), content + '（负责人：' + row.owner + '）')
        }
        const phrase = forms.find(form => body.includes(form))
        if (!phrase) return detailed()
        phrases.add(phrase)
        for (const ref of row.source_refs ?? []) appended.push({ ...ref, anchor_texts: [phrase] })
      }
      if (body !== (rows.length ? [...phrases].join('；') + '。' : empty)) return detailed()
      lines[index] = line
    }
    notes.push('系统自动同步' + label + '摘要')
  }
  if (!notes.length || summaryChanges(lines.join('\n'), next).length) return detailed()
  if (preview) return [...notes, ...refChanges(oldRefs, newRefs)]

  // 系统会合并同段引用，并移除所支持的子句已经消失的引用。
  const expected = new Map<string, Ref>()
  for (const ref of [...(Array.isArray(oldRefs) ? oldRefs : []), ...appended] as Ref[]) {
    const anchors = (ref.anchor_texts ?? []).filter(anchor => next.includes(anchor))
    if (ref.anchor_texts?.length && !anchors.length) continue
    const key = sourceKey(ref), prior = expected.get(key)
    expected.set(key, { ...ref, char_start: Math.min(prior?.char_start ?? ref.char_start, ref.char_start),
      char_end: Math.max(prior?.char_end ?? ref.char_end, ref.char_end), anchor_texts: [...new Set([...(prior?.anchor_texts ?? []), ...anchors])] })
  }
  return [...notes, ...refChanges(oldRefs, newRefs, expected)]
}

export function auditChanges(log: Pick<Audit, 'action' | 'before_json' | 'after_json'>, preview = false): AuditChangeGroup[] {
  const before = log.before_json ?? {}, after = log.after_json ?? {}
  if (log.action === 'delete') return [{ title: '会议信息', items: ['会议已从会议列表中移除'] }]
  if (log.action === 'replace_document') return [{ title: '会议原文', items: ['已替换会议原文，之前导入的原文已保留'] }]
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
  const summary = summaryAudit(before, after, preview)
  if (summary.length) changes.push({ title: '会议摘要', items: summary })
  // 卡片移动或删除会改变显示序号，配对必须使用稳定的条目 ID。
  const previous = cards(before)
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
    compare(items, '内容', value(old.row.content), value(row.content))
    for (const [key, state, title] of [['owner', 'owner_status', '负责人'], ['due_time_display', 'due_date_status', '截止时间']]) {
      const display = (r: Snapshot) => actionFieldText(String(r[key] ?? ''), r[state] === 'tbd' ? 'tbd' : 'unmentioned')
      compare(items, title, display(old.row), display(row))
    }
    const status = (r: Snapshot) => r.status === 'done' ? '已完成' : '未完成'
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
  return auditChanges({ action: 'edit', before_json: { ...base }, after_json: after }, true)
}
