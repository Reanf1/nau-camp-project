import type { AllocationConfirm, AllocationOut, AllocationsOut, Assignment, ConclusionOut, NewProject, ProjectOut, SuggestedTarget, TaskOut } from '../types/stage2'
import { itemFields, itemPatch, type ItemFields, type ItemKind, type ItemPayload } from './projectFields.ts'
import { projectNameKey, taskStatuses, type TaskStatus } from './project.ts'

export type ProjectItems = { tasks: TaskOut[]; conclusions: ConclusionOut[] }
export type WriteAction = NonNullable<Assignment['target_action']>
export interface AllocationDraft {
  decision: Assignment['decision']
  projectId?: number
  newProject?: NewProject
  action: WriteAction
  targetId?: number
  fields: ItemFields
  base: ItemFields
  creation?: ItemPayload
}
export const itemKind = (action: WriteAction): ItemKind => action.endsWith('_task') ? 'task' : 'conclusion'
export const isUpdate = (action: WriteAction) => action === 'update_task' || action === 'update_conclusion'
export const defaultAction = (row: AllocationOut) => row.item_type === 'action_item' ? 'create_task' : 'create_conclusion'

const actionNames: Record<WriteAction, string> = { create_task: '新建任务', create_conclusion: '新建结论',
  update_task: '更新已有任务', update_conclusion: '更新已有结论' }
export function writeOptions(row: AllocationOut, draft: AllocationDraft) {
  const actions: WriteAction[] = [defaultAction(row)]
  if (draft.projectId) {
    if (row.item_type === 'conclusion') actions.push('update_conclusion')
    actions.push('update_task')
  }
  return actions.map(value => ({ value, label: actionNames[value] }))
}

export function allocationProjectIssue(
  rows: AllocationOut[], choices: Record<number, AllocationDraft>, projects: ProjectOut[],
  drafts: Iterable<NewProject>, attempted: boolean, editingName?: number,
) {
  const used = new Set(projects.map(p => projectNameKey(p.name)))
  const duplicates = new Set<string>()
  for (const p of drafts) {
    const name = projectNameKey(p.name)
    if (used.has(name)) duplicates.add(name)
    used.add(name)
  }
  let first: { id: number; text: string } | undefined
  for (const row of rows) {
    const id = row.minutes_item_id
    const draft = choices[id]
    if (!draft) continue
    let text = ''
    if (draft.decision === 'assign_new' && draft.newProject) {
      const name = projectNameKey(draft.newProject.name)
      if (name && duplicates.has(name)) text = '项目名称重复，请改选「归入已有项目」或修改名称。'
      else if (!name && attempted) text = '请填写新项目名称。'
    } else if (attempted && draft.decision === 'assign_existing' && !draft.projectId && !draft.newProject) text = '请为这条事项选择目标项目。'
    if (text) {
      if (editingName === id) return { id, text }
      first ??= { id, text }
    }
  }
  return first
}

function initialValues(row: AllocationOut): ItemPayload {
  return row.item_type === 'action_item'
    ? { title: Array.from(row.content).slice(0, 255).join(''), status: Object.hasOwn(taskStatuses, row.item_status) ? row.item_status as TaskStatus : 'todo',
        owner: row.owner, owner_status: row.owner_status, due_time_display: row.due_time_display,
        due_date: row.due_date, due_date_raw: row.due_date_raw, due_date_status: row.due_date_status }
    : { content: row.content }
}
export function allocationDraft(row: AllocationOut): AllocationDraft {
  const projectId = row.applied_project_id ?? undefined
  const action = (projectId && row.target_action) || defaultAction(row)
  const targetId = action === 'update_task' ? row.applied_task_id : action === 'update_conclusion' ? row.applied_conclusion_id : null
  const creation = projectId && row.applied_payload ? undefined : initialValues(row)
  const fields = itemFields(creation ?? row.applied_payload ?? undefined)
  return { decision: projectId ? 'assign_existing' : 'unassign', projectId, newProject: undefined, action,
    targetId: targetId ?? undefined, fields, base: { ...fields }, creation }
}
// 选择、建议和提交时都在同一个项目内按条目类型查找，任务与结论可能同号。
function findTarget(items: ProjectItems | undefined, action: WriteAction, id?: number | null) {
  if (!items || !isUpdate(action) || id == null) return
  return (action === 'update_task' ? items.tasks : items.conclusions)?.find(item => item.id === id)
}
export function chooseTarget(draft: AllocationDraft, row: AllocationOut, action: WriteAction, id?: number, items?: ProjectItems, suggested: ItemPayload = {}) {
  const existing = findTarget(items, action, id)
  const sameCreation = draft.projectId != null && row.applied_project_id === draft.projectId && row.target_action === action
  draft.creation = !isUpdate(action) && !(sameCreation && row.applied_payload) ? initialValues(row) : undefined
  const base = isUpdate(action) ? existing : draft.creation ?? row.applied_payload
  draft.action = action
  draft.targetId = isUpdate(action) ? id : undefined
  // 建议只填入表单。以原条目为基准，改回原值时不再写入该字段。
  const values = { ...base, ...suggested }
  if (!('due_time_display' in suggested) && ('due_date' in suggested || 'due_date_raw' in suggested)) {
    values.due_time_display = suggested.due_date ?? suggested.due_date_raw ?? null
    values.due_date_raw = suggested.due_date_raw ?? null
  }
  // 新选结论默认采用本场会议的说法，仍以原条目为基准计算修改。
  if (action === 'update_conclusion' && existing && suggested.content == null) values.content = row.content
  draft.fields = itemFields(values)
  draft.base = itemFields(base ?? undefined)
}
export function applySuggestion(row: AllocationOut, draft: AllocationDraft, rec: SuggestedTarget, items?: ProjectItems, groups = new Map<string, NewProject>()) {
  const key = rec.draft_key, name = rec.proposed_new_project_name?.trim()
  if (!rec.project_id && !(key && name)) return false
  const action = rec.target_action ?? defaultAction(row)
  if (!rec.project_id && action !== defaultAction(row)) return false
  const id = action === 'update_task' ? rec.target_task_id : action === 'update_conclusion' ? rec.target_conclusion_id : null
  if (isUpdate(action) && !findTarget(items, action, id)) return false
  draft.projectId = rec.project_id ?? undefined
  draft.decision = 'assign_existing'
  draft.newProject = undefined
  if (!draft.projectId && key && name) {
    // 只有第一条编辑项目名，其余事项通过同一草稿引用跟随改名。
    if (!groups.has(key)) {
      groups.set(key, { draft_key: key, name })
      draft.decision = 'assign_new'
    }
    draft.newProject = groups.get(key)
  }
  chooseTarget(draft, row, action, id ?? undefined, items, rec.proposed_payload)
  return true
}
export function targetItem(draft: AllocationDraft, items: Record<number, ProjectItems>) {
  if (draft.projectId) return findTarget(items?.[draft.projectId], draft.action, draft.targetId)
}

// 核对台账后仅补齐未编辑的字段，保留手填值、建议及同组的新项目引用。
export function refreshTarget(draft: AllocationDraft, items: Record<number, ProjectItems>) {
  const target = targetItem(draft, items)
  if (!target) return
  const latest = itemFields(target)
  for (const key of Object.keys(latest) as (keyof ItemFields)[]) {
    const field = { [key]: latest[key] }
    if (draft.fields[key] === draft.base[key]) Object.assign(draft.fields, field)
    Object.assign(draft.base, field)
  }
}

// 首次新建或重新转正后新建，完整提交屏幕上的默认值。原期限未变时保留原话和解析日期。
function allocationPayload(draft: AllocationDraft, kind: ItemKind): ItemPayload {
  const { fields, creation, base } = draft
  if (!creation || isUpdate(draft.action)) return itemPatch(kind, fields, base)
  const payload = itemPatch(kind, fields)
  if (kind === 'conclusion') return payload
  const dates = fields.deadline.trim() === base.deadline.trim() ? creation : payload
  const owner = payload.owner ?? null, deadline = payload.due_time_display ?? null
  const ownerStatus = !base.owner && creation.owner_status === 'tbd' ? 'tbd' : 'unmentioned'
  return { ...payload, owner, owner_status: owner ? 'explicit' : ownerStatus,
    due_time_display: deadline, due_date: dates.due_date ?? null, due_date_raw: dates.due_date_raw ?? null,
    due_date_status: dates.due_date_status ?? (deadline ? 'explicit' : 'unmentioned') }
}

export function buildAllocations(data: AllocationsOut, choices: Record<number, AllocationDraft>, ids: number[],
  items: Record<number, ProjectItems>): Omit<AllocationConfirm, 'request_id'> {
  const newProjects = new Map<string, NewProject>()
  const allocations = ids.map((id): Assignment => {
    const d = choices[id]
    if (!d) throw new Error('事项归属尚未读取完整，请重新读取后核对。')
    const entry: Assignment = { minutes_item_id: id, decision: d.decision }
    if (d.decision === 'unassign') return entry
    if (d.newProject) {
      const name = d.newProject.name.trim()
      if (!name) throw new Error('请填写新项目名称')
      newProjects.set(d.newProject.draft_key, { ...d.newProject, name })
      entry.decision = 'assign_new'
      entry.draft_key = d.newProject.draft_key
    } else if (d.projectId) entry.project_id = d.projectId
    else throw new Error('请先为事项选择目标项目')
    const kind = itemKind(d.action), targetId = d.targetId
    if (isUpdate(d.action)) {
      if (!targetId) throw new Error(kind === 'task' ? '请选择目标任务' : '请选择目标结论')
      const target = targetItem(d, items)
      if (target?.revision_no == null) throw new Error('找不到所选的项目条目，请重新选择。')
      entry.expected_target_revision = target.revision_no
    }
    entry.target_action = d.action
    const name = (kind === 'task' ? d.fields.title : d.fields.content).trim()
    if (!name) throw new Error(kind === 'task' ? '请填写任务名称' : '请填写结论内容')
    const payload = allocationPayload(d, kind)
    if (kind === 'task') {
      if (targetId) entry.target_task_id = targetId
      entry.task_payload = payload
    } else {
      if (targetId) entry.target_conclusion_id = targetId
      entry.conclusion_payload = payload
    }
    return entry
  })
  return { expected_minutes_revision: data.minutes_revision, expected_allocation_revision: data.allocation_revision,
    allocations, new_projects: [...newProjects.values()] }
}
