import type { AllocationConfirm, AllocationOut, AllocationsOut, Assignment, ConclusionOut, NewProject, SuggestedTarget, TaskOut } from '../types/stage2'
import { itemFields, itemPatch, type ItemFields, type ItemKind, type ItemPayload } from './projectFields.ts'
import { taskStatuses, type TaskStatus } from './project.ts'

export type ProjectItems = { tasks: TaskOut[]; conclusions: ConclusionOut[] }
export interface AllocationDraft {
  decision: Assignment['decision']
  projectId?: number
  newProject?: NewProject
  target: string
  fields: ItemFields
  base: ItemFields
  proposed: ItemPayload
}
export const itemKind = (target: string): ItemKind => target.endsWith('task') || target.startsWith('task:') ? 'task' : 'conclusion'
export const defaultTarget = (row: AllocationOut) => row.item_type === 'action_item' ? 'create_task' : 'create_conclusion'

function initialValues(row: AllocationOut): ItemPayload {
  return row.item_type === 'action_item'
    ? { title: Array.from(row.content).slice(0, 255).join(''), status: Object.hasOwn(taskStatuses, row.item_status) ? row.item_status as TaskStatus : 'todo',
        owner: row.owner, due_time_display: row.due_time_display, due_date: row.due_date, due_date_raw: row.due_date_raw }
    : { content: row.content }
}
function targetKey(action: Assignment['target_action'], tid: number | null, cid: number | null, row: AllocationOut) {
  if (action === 'update_task' && tid) return 'task:' + tid
  if (action === 'update_conclusion' && cid) return 'conclusion:' + cid
  return defaultTarget(row)
}
export function allocationDraft(row: AllocationOut): AllocationDraft {
  const projectId = row.applied_project_id ?? undefined
  const target = targetKey(row.target_action, row.applied_task_id, row.applied_conclusion_id, row)
  const fields = itemFields(projectId && row.applied_payload ? row.applied_payload : initialValues(row))
  return { decision: projectId ? 'assign_existing' : 'unassign', projectId, newProject: undefined, target, fields, base: { ...fields }, proposed: {} }
}
export function chooseTarget(draft: AllocationDraft, row: AllocationOut, target: string, items?: ProjectItems, suggested: ItemPayload = {}) {
  const kind = itemKind(target), id = Number(target.split(':')[1])
  const existing = kind === 'task' ? items?.tasks.find(t => t.id === id) : items?.conclusions.find(c => c.id === id)
  const sameCreation = !id && draft.projectId != null && row.applied_project_id === draft.projectId && row.target_action === target
  const base = id ? existing : sameCreation && row.applied_payload ? row.applied_payload : initialValues(row)
  draft.target = target
  // 把人工修改与建议初始显示值比较，改回原状态时也能覆盖模型建议。
  const values = { ...base, ...suggested }
  if (!('due_time_display' in suggested) && ('due_date' in suggested || 'due_date_raw' in suggested)) {
    values.due_time_display = suggested.due_date ?? suggested.due_date_raw ?? null
    values.due_date_raw = suggested.due_date_raw ?? null
  }
  draft.fields = itemFields(values)
  draft.base = { ...draft.fields }
  draft.proposed = { ...suggested }
}
export function applySuggestion(row: AllocationOut, draft: AllocationDraft, rec: SuggestedTarget, items?: ProjectItems) {
  draft.projectId = rec.project_id ?? undefined
  draft.newProject = rec.draft_key && rec.proposed_new_project_name ? { draft_key: rec.draft_key, name: rec.proposed_new_project_name } : undefined
  draft.decision = draft.projectId ? 'assign_existing' : draft.newProject ? 'assign_new' : 'unassign'
  chooseTarget(draft, row, targetKey(rec.target_action, rec.target_task_id, rec.target_conclusion_id, row), items, rec.proposed_payload)
}
export function buildAllocations(data: AllocationsOut, choices: Record<number, AllocationDraft>, ids: number[]): Omit<AllocationConfirm, 'request_id'> {
  const newProjects = new Map<string, NewProject>()
  const allocations = ids.map((id): Assignment => {
    const d = choices[id], entry: Assignment = { minutes_item_id: id, decision: d.decision }
    if (d.decision === 'unassign') return entry
    if (d.decision === 'assign_new' && d.newProject) {
      newProjects.set(d.newProject.draft_key, d.newProject)
      entry.draft_key = d.newProject.draft_key
    } else if (d.projectId) entry.project_id = d.projectId
    else throw new Error('请先为事项选择目标项目')
    const kind = itemKind(d.target), targetId = Number(d.target.split(':')[1])
    const name = (kind === 'task' ? d.fields.title : d.fields.content).trim()
    if (!name) throw new Error(kind === 'task' ? '请填写任务名称' : '请填写结论内容')
    // 新建的默认值由会议原卡提供；再次更正只写改动，保留其他会议随后贡献的字段。
    const edited = itemPatch(kind, d.fields, d.base)
    const payload = { ...d.proposed, ...edited }
    if ('owner' in edited) delete payload.owner_status
    if ('due_date' in edited) delete payload.due_date_status
    if (targetId && !Object.keys(payload).length) throw new Error('请填写这次会议对已有条目的修改')
    if (kind === 'task') {
      entry.target_action = targetId ? 'update_task' : 'create_task'
      if (targetId) entry.target_task_id = targetId
      entry.task_payload = payload
    } else {
      entry.target_action = targetId ? 'update_conclusion' : 'create_conclusion'
      if (targetId) entry.target_conclusion_id = targetId
      entry.conclusion_payload = payload
    }
    return entry
  })
  return { expected_minutes_revision: data.minutes_revision, expected_allocation_revision: data.allocation_revision,
    allocations, new_projects: [...newProjects.values()] }
}
