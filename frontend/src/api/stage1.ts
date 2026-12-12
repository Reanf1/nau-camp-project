import { ApiError, download, get, request } from './client'
import { exportFilename } from '../utils/exportFilename'
import type {
  Audit, Capabilities, Document, DocumentCreate, DocumentVersions, ExportFormat, Generate, Meeting, MeetingFields, MeetingTimeInput, MetadataExtractOut, Minutes, MinutesEdit, Transcript,
} from '../types/stage1'

import type { BackgroundTaskOut } from '../types/stage2'

const meetings = '/v1/meetings'
const meetingUrl = (id: number) => meetings + '/' + id
type Replacement = DocumentVersions & { confirm_overwrite: boolean }
type DocumentSource = Transcript | Omit<DocumentCreate, keyof Replacement>

// JSON 保留数组和布尔值，multipart 中的元数据按契约转为文本字段。
function transcriptBody(source: Transcript, fields?: (Pick<MeetingFields, 'title' | 'participants'> & MeetingTimeInput) | Replacement) {
  if ('raw_text' in source) return { ...source, ...fields }
  const body = new FormData()
  body.append('file', source.file)
  for (const [key, value] of Object.entries(fields ?? {})) {
    if (value != null) body.append(key, Array.isArray(value) ? JSON.stringify(value) : String(value))
  }
  return body
}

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
export const replaceDocument = (id: number, source: DocumentSource, confirm: boolean, versions: DocumentVersions) =>
  request<Document>({ method: 'POST', url: meetingUrl(id) + '/documents',
    data: transcriptBody(source, { confirm_overwrite: confirm, ...versions }) })
export const getAuditLogs = (id: number) =>
  request<Audit[]>({ url: meetingUrl(id) + '/audit-logs', headers: { 'Cache-Control': 'no-cache' } })
export const getMinutes = (id: number) => get<Minutes>(meetingUrl(id) + '/minutes')
export async function getMinutesOrNull(id: number) {
  try {
    return await getMinutes(id)
  } catch (cause) {
    if (cause instanceof ApiError && cause.httpStatus === 404 && cause.code === 40401) return null
    throw cause
  }
}
// 接口兼容省略版本的请求，工作台重新生成时必须明确提供两项依据。
type GenerationRequest = Generate & ({ mode: 'ensure' } | ({ mode: 'regenerate' } & DocumentVersions))
export function generateMinutes(id: number, data: GenerationRequest, background?: true): Promise<BackgroundTaskOut>
export function generateMinutes(id: number, data: GenerationRequest, background: false): Promise<Minutes>
export function generateMinutes(id: number, data: GenerationRequest, background = true) {
  return request<BackgroundTaskOut | Minutes>({ method: 'POST', url: meetingUrl(id) + '/minutes:generate',
    params: { background }, data, timeout: background ? 15_000 : 620_000 })
}
export const dismissDateWarnings = (id: number) => request<Minutes>({ method: 'POST', url: meetingUrl(id) + '/minutes:dismiss-date-warnings' })
export const patchMinutes = (id: number, data: MinutesEdit) =>
  request<Minutes>({ method: 'PATCH', url: '/v1/minutes/' + id, data })
export async function exportMinutes(minutesId: number, format: ExportFormat, meeting: Meeting) {
  const { blob, disposition } = await download('/v1/minutes/' + minutesId + '/export', format)
  return { blob, filename: exportFilename(meeting, format, disposition) }
}
