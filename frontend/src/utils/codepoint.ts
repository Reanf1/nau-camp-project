import type { Document, Ref, Segment } from '../types/stage1'

// 后端偏移为全文 Unicode 码点。每版原文只拆分一次，避免长稿逐句重复扫描。
export const codepoints = (text: string): string[] => Array.from(text)
export const slicePoints = (points: string[], start: number, end: number) => points.slice(start, end).join('')

export function highlightSegment(points: string[], segment: Segment, source?: Ref | null) {
  const start = segment.char_start
  const end = segment.char_end
  if (!source || source.segment_index !== segment.segment_index) {
    return { before: slicePoints(points, start, end), mark: '', after: '' }
  }
  return {
    before: slicePoints(points, start, source.char_start),
    mark: slicePoints(points, source.char_start, source.char_end),
    after: slicePoints(points, source.char_end, end),
  }
}

export function segmentRef(doc: Document, segment: Segment, points: string[]): Ref {
  return {
    document_id: doc.id, segment_index: segment.segment_index,
    char_start: segment.char_start, char_end: segment.char_end,
    quote: slicePoints(points, segment.char_start, segment.char_end), match_level: 'manual',
  }
}
