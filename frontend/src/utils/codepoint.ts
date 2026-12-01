import type { Document, Ref, Segment } from '../types/stage1'

// 后端偏移为全文 Unicode 码点。每版原文只拆分一次，避免长稿逐句重复扫描。
export const codepoints = (text: string): string[] => Array.from(text)
export const slicePoints = (points: string[], start: number, end: number) => points.slice(start, end).join('')

// 旧文档可能把元数据标题存为发言人；保留这些标题作为可引用的正文。
const headings = new Set(['标题', '主题', '名称', '日期', '时间', '地点', '形式', '议程', '背景', '参会人', '参会人员', '摘要', '备注'])
function isHeading(label: string) {
  return headings.has(label.replace(/^(会议|活动)/u, '')) || /^第.+[场次轮]会议(?:纪要|记录)?$/u.test(label)
}

export function highlightSegment(points: string[], segment: Segment, source?: Ref | null) {
  const label = segment.speaker?.trim()
  const speaker = label && !isHeading(label) ? label : null
  const end = segment.char_end
  const text = slicePoints(points, segment.char_start, end)
  const prefix = speaker && /^([^:：]+)[:：]\s*/u.exec(text)
  const prefixLen = prefix && prefix[1].trimEnd() === speaker ? codepoints(prefix[0]).length : 0
  const start = segment.char_start + prefixLen

  // 高亮只取引文与可见正文的交集。手动绑定仍使用 segmentRef 的完整原文区间。
  if (source && source.segment_index === segment.segment_index) {
    const from = Math.max(start, source.char_start)
    const to = Math.min(end, source.char_end)
    if (from < to) {
      return {
        speaker, before: slicePoints(points, start, from),
        mark: slicePoints(points, from, to), after: slicePoints(points, to, end),
      }
    }
  }
  return { speaker, before: prefixLen ? slicePoints(points, start, end) : text, mark: '', after: '' }
}

export function segmentRef(doc: Document, segment: Segment, points: string[]): Ref {
  return {
    document_id: doc.id, segment_index: segment.segment_index,
    char_start: segment.char_start, char_end: segment.char_end,
    quote: slicePoints(points, segment.char_start, segment.char_end), match_level: 'manual',
  }
}

// 锚点是摘要的精确子串。合并相交区间后只返回纯文本，模板负责转义。
export function summaryFragments(summary: string, anchors?: string[] | null) {
  const ranges: { start: number; end: number }[] = []
  for (const anchor of new Set(anchors)) {
    if (!anchor.trim()) continue
    let start = summary.indexOf(anchor)
    while (start >= 0) {
      ranges.push({ start, end: start + anchor.length })
      start = summary.indexOf(anchor, start + 1)
    }
  }
  ranges.sort((a, b) => a.start - b.start)
  const merged: typeof ranges = []
  for (const range of ranges) {
    const last = merged.at(-1)
    if (last && range.start <= last.end) last.end = Math.max(last.end, range.end)
    else merged.push(range)
  }
  const parts: { text: string; marked: boolean }[] = []
  let cursor = 0
  for (const { start, end } of merged) {
    if (cursor < start) parts.push({ text: summary.slice(cursor, start), marked: false })
    parts.push({ text: summary.slice(start, end), marked: true })
    cursor = end
  }
  if (cursor < summary.length) parts.push({ text: summary.slice(cursor), marked: false })
  return parts
}
