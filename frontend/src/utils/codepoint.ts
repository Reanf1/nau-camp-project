import type { Document, Ref, Segment } from '../types/stage1'

// 后端偏移为全文 Unicode 码点。每版原文只拆分一次，避免长稿逐句重复扫描。
export const codepoints = (text: string): string[] => Array.from(text)
export const slicePoints = (points: string[], start: number, end: number) => points.slice(start, end).join('')

// 旧文档可能把元数据标题存为发言人；保留这些标题作为可引用的正文。
const heading = /^(?:第.+(?:场|次|轮)会议(?:纪要|记录)?|(?:会议|活动)?(?:标题|主题|名称|日期|时间|地点|形式|议程|背景|参会人员?|摘要|备注))$/u

export function highlightSegment(points: string[], segment: Segment, source?: Ref | null) {
  const label = segment.speaker?.trim()
  const speaker = label && !heading.test(label) ? label : null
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
