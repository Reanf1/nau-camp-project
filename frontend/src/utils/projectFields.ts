import type { ConclusionPayload, EventSnapshot, TaskPayload } from '../types/stage2'
import { taskLabel, type TaskStatus } from './project.ts'

export type ItemKind = 'task' | 'conclusion'
export type ItemFields = { title: string; description: string; status: TaskStatus; owner: string; deadline: string; progress_note: string; content: string; note: string }
export type ItemPayload = TaskPayload & ConclusionPayload

// 空值只用于输入框，提交时区分「未修改」和「清空」。
export function itemFields(value: ItemPayload = {}): ItemFields {
  return { title: value.title ?? '', description: value.description ?? '', status: value.status ?? 'todo', owner: value.owner ?? '',
    deadline: value.due_time_display ?? value.due_date ?? value.due_date_raw ?? '', progress_note: value.progress_note ?? '',
    content: value.content ?? '', note: value.note ?? '' }
}
export function itemPatch(kind: ItemKind, fields: ItemFields, base?: ItemFields): ItemPayload {
  const keys = kind === 'task' ? ['title', 'description', 'owner', 'progress_note'] as const : ['content', 'note'] as const
  const patch: ItemPayload = {}
  for (const k of keys) {
    const value = fields[k].trim()
    if (base ? value !== base[k].trim() : value) patch[k] = value || null
  }
  if (kind === 'task') {
    if (fields.status !== base?.status) patch.status = fields.status
    const deadline = fields.deadline.trim()
    if (base ? deadline !== base.deadline.trim() : deadline) {
      // 相对时间保留原样，完整日期同时更新结构化日期。清空时也撤掉旧日期。
      patch.due_time_display = deadline || null
      patch.due_date = /^\d{4}-\d{2}-\d{2}(?:$|[ T])/.test(deadline) ? deadline.slice(0, 10) : null
      patch.due_date_raw = deadline || null
    }
  }
  return patch
}

const fieldNames = { title: '名称', content: '结论内容', note: '补充说明', description: '说明', status: '任务状态',
  owner: '负责人', deadline: '截止时间', progress_note: '进展说明', meeting_datetime: '会议时间' }
export function snapshotDiff(before: EventSnapshot | null, after: EventSnapshot | null) {
  const value = (snapshot: EventSnapshot | null, key: keyof typeof fieldNames) => {
    const row = (snapshot ?? {}) as Record<string, unknown>
    const v = key === 'deadline' ? row.due_time_display || row.due_date || row.due_date_raw : row[key]
    if ((key === 'deadline' || key === 'owner') && !v && row[key === 'owner' ? 'owner_status' : 'due_date_status'] === 'tbd') return '待确认'
    if (v === undefined || v === null || v === '') return '未填写'
    if (key === 'status') return taskLabel(String(v))
    return key === 'meeting_datetime' ? String(v).replace('T', ' ') : String(v)
  }
  // 软删除也会保留数据库字段，界面逐一说明撤去了哪些业务内容。
  const removed = !!before && (!after || ('deleted' in after && after.deleted === true))
  return (Object.keys(fieldNames) as (keyof typeof fieldNames)[]).flatMap(key => {
    const old = value(before, key), next = removed ? '已删除' : value(after, key)
    if (old === next || (removed && old === '未填写')) return []
    return [{ key, label: fieldNames[key], before: old, after: next }]
  })
}
