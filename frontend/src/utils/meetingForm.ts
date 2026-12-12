import type { Meeting, MeetingEdit, MeetingFields } from '../types/stage1'
import { userErrorText } from './errorText.ts'

export type MeetingField = keyof MeetingFields | 'transcript'
export type FieldErrors = Partial<Record<MeetingField, string>>
export const hours = Array.from({ length: 24 }, (_, i) => String(i).padStart(2, '0'))
export const minutes = Array.from({ length: 60 }, (_, i) => String(i).padStart(2, '0'))

// 会议时间是当地墙上时钟时间，组合字段优先，不能按 UTC 再转换一次。
export function meetingParts(meeting?: { meeting_datetime?: string; meeting_date?: string | null; meeting_hour?: string | null }) {
  const [date, time] = meeting?.meeting_datetime?.split('T') ?? []
  return { meeting_date: date || meeting?.meeting_date || '', meeting_hour: time?.slice(0, 5) || meeting?.meeting_hour || '' }
}
export const meetingTime = (meeting: Parameters<typeof meetingParts>[0]) =>
  Object.values(meetingParts(meeting)).filter(Boolean).join(' ')

export const participantNames = (names: string[]) => [...new Set(names.map(name => name.trim()).filter(Boolean))]

// 修改值和原值成对提交，日期、时分独立比较，不锁定未改动的字段。
export function meetingChanges(base: Meeting, fields: Required<MeetingFields>): MeetingEdit {
  const before = { title: base.title.trim(), ...meetingParts(base), participants: participantNames(base.participants) }
  const changes: MeetingEdit = {}
  for (const key of Object.keys(before) as (keyof MeetingFields)[]) {
    if (JSON.stringify(before[key]) !== JSON.stringify(fields[key])) {
      Object.assign(changes, { [key]: fields[key], ['expected_' + key]: before[key] })
    }
  }
  return changes
}

const pad = (value: number) => String(value).padStart(2, '0')
export const calendarDate = (date: Date) =>
  [String(date.getFullYear()).padStart(4, '0'), pad(date.getMonth() + 1), pad(date.getDate())].join('-')

export function parseMeetingDate(value: string) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith('0000')) return null
  const date = new Date(value + 'T12:00:00')
  return calendarDate(date) === value ? date : null
}

export function parseMeetingHour(value: string) {
  const match = /^(\d{1,2})(?::([0-5]\d))?$/.exec(value.trim())
  return match && Number(match[1]) < 24 ? pad(Number(match[1])) + ':' + (match[2] ?? '00') : null
}

// 月历从周日开始，补齐前后月份，始终显示完整的六周。
export function calendarDays(month: Date) {
  const first = new Date(month)
  first.setDate(1)
  const start = 1 - first.getDay()
  return Array.from({ length: 42 }, (_, i) => {
    const day = new Date(first)
    day.setDate(start + i)
    return { value: calendarDate(day), day: day.getDate(), inMonth: day.getMonth() === first.getMonth() }
  })
}

export function localMinute(timestamp: string) {
  const date = new Date(timestamp)
  return Number.isNaN(date.getTime()) ? '未记录' : calendarDate(date) + ' ' + pad(date.getHours()) + ':' + pad(date.getMinutes())
}

// 会议日期和时分按北京时间填写，导入与修改时间则按查看者本地时间显示。
export function currentMeetingTime(now = new Date()) {
  const parts = new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Shanghai', year: 'numeric',
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).formatToParts(now)
  const get = (type: Intl.DateTimeFormatPartTypes) => parts.find(part => part.type === type)!.value
  return { meeting_date: [get('year'), get('month'), get('day')].join('-'), meeting_hour: get('hour') + ':' + get('minute') }
}

export function validateMeeting(fields: MeetingFields): FieldErrors {
  const errors: FieldErrors = {}
  if (!fields.title.trim()) errors.title = '请填写会议主题'
  else if (Array.from(fields.title.trim()).length > 255) errors.title = '会议主题最多 255 个字符'
  if (!parseMeetingDate(fields.meeting_date)) errors.meeting_date = '请选择会议日期'
  if (!/^\d{2}:\d{2}$/.test(fields.meeting_hour) || !parseMeetingHour(fields.meeting_hour)) errors.meeting_hour = '请输入有效的小时和分钟'
  if (fields.participants?.some(name => Array.from(name).length > 128)) errors.participants = '每位参会人的姓名最多 128 个字符'
  return errors
}

export function serverFieldErrors(data: unknown): FieldErrors {
  const errors: FieldErrors = {}
  if (!Array.isArray(data)) return errors
  for (const problem of data) {
    if (typeof problem?.field !== 'string') continue
    const field = problem.field.replace(/^body\./, '').split('.')[0]
    const key = field === 'meeting_datetime' ? 'meeting_hour' : field === 'raw_text' || field === 'file' ? 'transcript' : field
    if (!['title', 'meeting_date', 'meeting_hour', 'participants', 'transcript'].includes(key)) continue
    const defaults = { title: '请检查会议主题', meeting_date: '请检查会议日期', meeting_hour: '请输入有效的小时和分钟',
      participants: '请检查参会人姓名', transcript: '请检查会议原文' }
    errors[key as MeetingField] = userErrorText(problem.message ?? '', 0, defaults[key as MeetingField])
  }
  return errors
}
export const meetingModelLabel = (name: string | null | undefined) => name === 'mock' ? '模拟模型' : name
