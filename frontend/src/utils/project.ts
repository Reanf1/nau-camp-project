import type { InjectionKey, Ref as VueRef } from 'vue'
import type { Ref } from '../types/stage1'
import type { ProjectRef } from '../types/stage2'

// 项目名称保留用户的原写法，比较时统一忽略首尾空白和大小写。
export const projectNameKey = (name: string) => name.trim().toLowerCase()

// 仅会议工作台提供原文侧栏。项目详情里的出处仍使用可分享的历史原文链接。
export const projectSourcePane: InjectionKey<{
  meetingId: number
  active: Readonly<VueRef<string | null>>
  clear: () => void
  show: (button: string, source: ProjectRef) => Promise<void>
}> = Symbol('会议原文侧栏')

export function meetingLinkLocation(meetingId: number, ref?: ProjectRef, itemId?: number | null) {
  const query: Record<string, string> = {}
  if (ref && (ref.meeting_id ?? meetingId) === meetingId) Object.assign(query, { doc: String(ref.document_id), segment: String(ref.segment_index), start: String(ref.char_start), end: String(ref.char_end) })
  // 引文可来自另一场会议，仅把事项编号交给它所属的会议。
  if (itemId) query.item = String(itemId)
  return { path: '/meetings/' + meetingId, query }
}
export function sourceLocation(ref: ProjectRef, meetingId?: number | null, itemId?: number | null) {
  const mid = ref.meeting_id ?? meetingId
  if (!mid) return null
  const location = meetingLinkLocation(mid, ref, mid === meetingId ? itemId : null)
  location.query.focus = 'source'
  return location
}
export function querySource(query: Record<string, unknown>): Ref | null {
  const values = [query.doc, query.segment ?? query.seg, query.start, query.end]
  if (!values.every(v => typeof v === 'string' && /^\d+$/.test(v))) return null
  const offsets = values.map(Number)
  if (!offsets.every(Number.isSafeInteger)) return null
  const [document_id, segment_index, char_start, char_end] = offsets
  if (!document_id || char_end <= char_start) return null
  return { document_id, segment_index, char_start, char_end, match_level: 'exact', quote: '' }
}

// 项目页的展示顺序同时用于表单、任务分组和会议进度。
export const taskStatuses = { in_progress: '进行中', done: '已完成', todo: '未开始', cancelled: '已取消' } as const
export type TaskStatus = keyof typeof taskStatuses
export const statusOptions = (Object.keys(taskStatuses) as TaskStatus[]).map(value => ({ value, label: taskStatuses[value] }))
export const taskLabel = (status?: string | null) => taskStatuses[status as TaskStatus] ?? '未记录'
