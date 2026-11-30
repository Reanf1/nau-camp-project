import type { Meeting, MeetingFields } from '../types/stage1'

export type MeetingField = keyof MeetingFields | 'transcript'
export type FieldErrors = Partial<Record<MeetingField, string>>
export const hours = Array.from({ length: 24 }, (_, hour) => String(hour).padStart(2, '0') + ':00')
export const meetingTime = (meeting: Meeting) => meeting.meeting_date + ' ' + meeting.meeting_hour

export function validateMeeting(fields: MeetingFields): FieldErrors {
  const errors: FieldErrors = {}
  if (!fields.title.trim()) errors.title = '请填写会议主题'
  else if (Array.from(fields.title.trim()).length > 255) errors.title = '会议主题最多 255 个字符'
  if (!fields.meeting_date) errors.meeting_date = '请选择会议日期'
  if (!hours.includes(fields.meeting_hour)) errors.meeting_hour = '请选择会议整点时间'
  if (fields.participants?.some(name => Array.from(name).length > 128)) errors.participants = '每位参会人的姓名最多 128 个字符'
  return errors
}

export function serverFieldErrors(data: unknown): FieldErrors {
  const errors: FieldErrors = {}
  if (!Array.isArray(data)) return errors
  for (const problem of data) {
    if (typeof problem?.field !== 'string') continue
    const field = problem.field.replace(/^body\./, '').split('.')[0]
    const key = field === 'raw_text' || field === 'file' ? 'transcript' : field
    if (!['title', 'meeting_date', 'meeting_hour', 'participants', 'transcript'].includes(key)) continue
    const defaults = { title: '请检查会议主题', meeting_date: '请检查会议日期', meeting_hour: '请选择有效整点',
      participants: '请检查参会人姓名', transcript: '请检查会议原文' }
    errors[key as MeetingField] = /[\u3400-\u9fff]/.test(problem.message ?? '') ? problem.message : defaults[key as MeetingField]
  }
  return errors
}
