import { download, get, request } from './client'
import { exportFilename } from '../utils/exportFilename'
import type {
  Audit, Capabilities, Document, ExportFormat, Meeting, MeetingFields, MeetingTimeInput, MetadataExtractOut, Minutes, MinutesPatch, RegenerateScope, Transcript,
} from '../types/stage1'

import type { BackgroundTaskOut } from '../types/stage2'

const meetings = '/v1/meetings'
const meetingUrl = (id: number) => meetings + '/' + id
type DocumentSource = Transcript | {
  raw_text: string
  speech_job_id: number
  speaker_map?: Record<string, string>
  uncertain_segments?: number[]
}

// JSON 保留数组和布尔值，multipart 中的元数据按契约转为文本字段。
function transcriptBody(source: Transcript, fields?: (Pick<MeetingFields, 'title' | 'participants'> & MeetingTimeInput) | { confirm_overwrite: boolean }) {
  if ('raw_text' in source) return { ...source, ...fields }
  const body = new FormData()
  body.append('file', source.file)
  for (const [key, value] of Object.entries(fields ?? {})) {
    if (value !== undefined) body.append(key, Array.isArray(value) ? JSON.stringify(value) : String(value))
  }
  return body
}

export const getHealth = () => request<{ status: string; database: string }>({ baseURL: '', url: '/health' })
export const getCapabilities = () => get<Capabilities>('/v1/system/capabilities')
export const listMeetings = (q = '', project_id?: number, include_candidates?: boolean) => request<Meeting[]>({ url: meetings, params: { q: q || undefined, project_id, include_candidates } })
export const getMeeting = (id: number) => get<Meeting>(meetingUrl(id))
export async function parseDocument(file: File) {
  const result = await request<{ raw_text: string; char_count: number; filename: string }>({
    method: 'POST', url: meetings + '/parse-document', data: transcriptBody({ file }),
  })
  return result.raw_text
}
export const extractMeetingMetadata = (source: Transcript) =>
  request<MetadataExtractOut>({ method: 'POST', url: meetings + '/extract-metadata', data: transcriptBody(source), timeout: 120_000 })
export const createMeeting = (source: DocumentSource, fields: Pick<MeetingFields, 'title' | 'participants'> & MeetingTimeInput & { project_id?: number }) =>
  request<Meeting>({ method: 'POST', url: meetings, data: transcriptBody(source, fields) })
export const updateMeeting = (id: number, data: Partial<MeetingFields & { meeting_datetime: string }>) =>
  request<Meeting>({ method: 'PATCH', url: meetingUrl(id), data })
export const deleteMeeting = (id: number) => request<Meeting>({ method: 'DELETE', url: meetingUrl(id) })
export const getLatestDocument = (id: number) => get<Document>(meetingUrl(id) + '/document')
export const getDocument = (id: number, docId: number) => get<Document>(meetingUrl(id) + '/documents/' + docId)
export const replaceDocument = (id: number, source: DocumentSource, confirm = false) =>
  request<Document>({ method: 'POST', url: meetingUrl(id) + '/documents', data: transcriptBody(source, { confirm_overwrite: confirm }) })
export const getAuditLogs = (id: number) =>
  request<Audit[]>({ url: meetingUrl(id) + '/audit-logs', headers: { 'Cache-Control': 'no-cache' } })
export const getMinutes = (id: number) => get<Minutes>(meetingUrl(id) + '/minutes')
export const generateMinutes = (id: number, mode: 'ensure' | 'regenerate', confirm = false, guidance?: string, scope?: RegenerateScope) =>
  request<BackgroundTaskOut>({ method: 'POST', url: meetingUrl(id) + '/minutes:generate', params: { background: true },
    data: { mode, confirm_overwrite: confirm, guidance: guidance?.trim() || undefined, scope } })
export const dismissDateWarnings = (id: number) => request<Minutes>({ method: 'POST', url: meetingUrl(id) + '/minutes:dismiss-date-warnings' })
export const patchMinutes = (id: number, data: MinutesPatch) =>
  request<Minutes>({ method: 'PATCH', url: '/v1/minutes/' + id, data })
export async function exportMinutes(minutesId: number, format: ExportFormat, meeting: Meeting) {
  const { blob, disposition } = await download('/v1/minutes/' + minutesId + '/export', format)
  return { blob, filename: exportFilename(meeting, format, disposition) }
}
