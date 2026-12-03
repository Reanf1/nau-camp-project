import type { Ref } from '../types/stage1'
import type { AllocationOut, ChangeOut, FactPayload, ProjectRef, TaskPayload } from '../types/stage2'
import { actionStatusLabel } from './minutesDraft.ts'

export const metrics: Record<string, string> = { planned_count: '计划人数', venue_capacity: '场地容量', registered_count: '正式报名人数', intent_count: '意向人数', total_budget: '活动总预算' }
export function metricLabel(key: unknown, title: unknown) {
  if (Object.hasOwn(metrics, String(key))) return metrics[String(key)]
  if (typeof title === 'string' && title.trim() && (title !== key || /[\u3400-\u9fff]/u.test(title))) return title
  return '其他统计口径'
}
export const factTypes = { arrangement: '安排', metric: '统计数字', risk: '风险', scope: '范围' }
export const factStatuses = { active: '有效', resolved: '已解决', conflict: '存在冲突', archived: '已归档' }
export const taskStatuses = { todo: '未完成', in_progress: '进行中', done: '已完成', cancelled: '已取消' }
export const presences = { explicit: '已明确', tbd: '待确认', unmentioned: '未提及' }
export const changeLabels: Record<string, string> = { create: '新增', progress_update: '更新进展', complete: '标记完成', modify: '修改任务', cancel: '取消任务',
  update: '更新事实', resolve: '标记解决', mark_conflict: '记录冲突', archive: '归档', restore: '恢复', manual_edit: '人工更正', migrated_in: '迁入项目', migrated_out: '迁出项目' }
export const decisionStates: Record<ChangeOut['status'], string> = { pending: '待确认', applied: '已生效', rejected: '已拒绝', stale: '已过期', withdrawn: '已撤回' }
export const reviewStates = { generating: '正在比对', pending: '待确认', partially_resolved: '部分已处理', resolved: '已处理完毕', failed: '比对失败', stale: '需要重新比对' }

// 草稿分组以服务端标识为准；无标识的建议按同名项目合并。
export function suggestedGroup(rows: AllocationOut[], selected: AllocationOut) {
  if (!selected.proposed_new_project_name) return [selected.minutes_item_id]
  return rows.filter(row => row.proposed_new_project_name && (selected.draft_key
    ? row.draft_key === selected.draft_key
    : !row.draft_key && row.proposed_new_project_name === selected.proposed_new_project_name)).map(row => row.minutes_item_id)
}

export function sourceLocation(ref: ProjectRef, meetingId?: number | null) {
  const mid = ref.meeting_id ?? meetingId
  if (!mid) return null
  return { path: '/meetings/' + mid, query: { doc: String(ref.document_id), seg: String(ref.segment_index), start: String(ref.char_start), end: String(ref.char_end) } }
}
export function querySource(query: Record<string, unknown>): Ref | null {
  const values = [query.doc, query.seg, query.start, query.end]
  if (!values.every(v => typeof v === 'string' && /^\d+$/.test(v))) return null
  const [document_id, segment_index, char_start, char_end] = values.map(Number)
  if (!document_id || char_end <= char_start || !values.map(Number).every(Number.isSafeInteger)) return null
  return { document_id, segment_index, char_start, char_end, match_level: 'exact', quote: '' }
}

// 字段白名单只展示用户可核对的业务内容，内部编号和时间戳留给接口。
const fields = { task_code: '任务编号', fact_code: '事实编号', project_id: '所属项目', title: '标题', description: '说明', fact_type: '事实类型',
  metric_key: '统计口径', current_value: '当前值', status: '状态', owner: '负责人', owner_status: '负责人确认情况',
  due_date: '截止日期', due_date_raw: '会议提及的期限', due_date_status: '期限确认情况', due_time_display: '截止时间', progress_note: '最新进展', conflict_notes: '冲突说明' }
type Snapshot = Record<string, unknown>
function fieldText(key: keyof typeof fields, value: unknown, row: Snapshot, kind: ChangeOut['entity_type']) {
  if (value === undefined || value === null || value === '') return '未填写'
  if (key === 'metric_key') return metricLabel(value, row.title)
  if (key === 'status') return kind === 'task' ? actionStatusLabel(String(value)) : factStatuses[value as keyof typeof factStatuses] ?? '未记录'
  if (key === 'fact_type') return factTypes[value as keyof typeof factTypes] ?? '其他事实'
  if (key === 'owner_status' || key === 'due_date_status') return presences[value as keyof typeof presences] ?? '未记录'
  if (key === 'project_id') return '项目 ' + value
  return String(value)
}
export function snapshotDiff(kind: ChangeOut['entity_type'], before: Snapshot | null, after: Snapshot | null) {
  return (Object.keys(fields) as (keyof typeof fields)[]).flatMap(key => {
    const old = before?.[key], next = after?.[key]
    if ((old ?? '') === (next ?? '')) return []
    return [{ key, label: fields[key], before: fieldText(key, old, before ?? {}, kind), after: fieldText(key, next, after ?? {}, kind) }]
  })
}
export type Payload = Omit<TaskPayload, 'status'> & Omit<FactPayload, 'status'> & { status?: TaskPayload['status'] | FactPayload['status'] }
export function proposedSnapshot(change: ChangeOut, before: Snapshot | null, override: Payload = {}, create = false) {
  const delta = { ...change.proposed_payload, ...override } as Payload
  const values: Snapshot = { ...before, ...delta }
  if (!create) {
    const status: Record<string, string> = { complete: 'done', cancel: 'cancelled', progress_update: 'in_progress', resolve: 'resolved', archive: 'archived', restore: 'active' }
    if (status[change.change_type]) values.status = status[change.change_type]
    if (change.change_type === 'mark_conflict') {
      values.status = 'conflict'
      values.conflict_notes = delta.conflict_notes || delta.current_value || change.change_reason
      values.current_value = before?.current_value
    }
  }
  return values
}
