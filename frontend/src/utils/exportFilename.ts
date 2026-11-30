import type { ExportFormat, Meeting } from '../types/stage1'

export function exportFilename(meeting: Pick<Meeting, 'meeting_date' | 'title'>, format: ExportFormat, disposition = '') {
  let date = meeting.meeting_date, title = meeting.title
  // 新接口可返回服务端保存的中文文件名；旧接口或编码异常时使用当前会议资料。
  const encoded = /(?:^|;)\s*filename\*\s*=\s*"?UTF-8'[^']*'([^";]+)/i.exec(disposition)?.[1]
  if (encoded) {
    try {
      const name = decodeURIComponent(encoded.trim())
      const match = /^(\d{4}-\d{2}-\d{2})_(.+)\.(docx|xlsx|md)$/u.exec(name)
      if (match && match[3] === format) { date = match[1]; title = match[2] }
    } catch { /* 编码不完整时仍可正常下载。 */ }
  }
  const words = title.replace(/[<>:"/\\|?*\u0000-\u001f\u007f-\u009f]/gu, ' ').trim().replace(/\s+/gu, ' ')
  // 与导出接口一致，主题最多 220 个 UTF-8 字节，解码时只取完整字符。
  const bytes = new TextEncoder().encode(words).subarray(0, 220)
  const cleaned = new TextDecoder().decode(bytes, { stream: true }).replace(/^[ .]+|[ .]+$/gu, '')
  return date + '_' + (cleaned || '会议纪要') + '.' + format
}
