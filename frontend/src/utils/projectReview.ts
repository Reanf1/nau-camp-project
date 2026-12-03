import type { AllocationConfirm, AllocationOut, AllocationsOut, Assignment, ChangeOut, FactDecision, FactOut, Resolve, ReviewOut, TaskDecision } from '../types/stage2'
import type { Payload } from './project'

export interface AllocationChoice { decision: Assignment['decision']; projectId?: number; group: string }
export function allocationChoice(row: AllocationOut): AllocationChoice {
  return { decision: row.project_id ? 'assign_existing' : row.proposed_new_project_name ? 'assign_new' : 'unassign',
    projectId: row.project_id ?? undefined, group: row.draft_key ?? '' }
}
export function buildAllocations(data: AllocationsOut, choices: Record<number, AllocationChoice>, names: Record<string, string>): Omit<AllocationConfirm, 'request_id'> {
  const groups = new Map<string, string>()
  const allocations = data.allocations.map(({ minutes_item_id }): Assignment => {
    const { decision, projectId, group } = choices[minutes_item_id]
    if (decision === 'assign_new') {
      const name = names[group]?.trim()
      if (!name) throw new Error('请为新项目填写名称')
      groups.set(group, name)
      return { minutes_item_id, decision, draft_key: group }
    }
    if (decision === 'assign_existing') {
      if (!projectId) throw new Error('请选择要归入的已有项目')
      return { minutes_item_id, decision, project_id: projectId }
    }
    return { minutes_item_id, decision }
  })
  return { expected_minutes_revision: data.minutes_revision, expected_allocation_revision: data.allocation_revision,
    new_projects: [...groups].map(([draft_key, name]) => ({ draft_key, name })), allocations }
}

export interface ReviewChoice { decision: '' | TaskDecision['decision']; target?: number; override: Payload }
export const rowKey = (row: ChangeOut) => row.entity_type + '-' + row.id
export function buildDecisions(review: ReviewOut, choices: Record<string, ReviewChoice>, facts: FactOut[] = []): Omit<Resolve, 'request_id'> {
  const task_decisions: TaskDecision[] = [], fact_decisions: FactDecision[] = []
  const targets = new Set<string>(), metrics = new Set<string>()
  const rows = [...review.task_changes, ...review.fact_changes]
  for (const row of rows.filter(c => c.status === 'applied')) {
    targets.add(row.entity_type + '/' + (row.target_task_id ?? row.target_fact_id))
    if (row.after_snapshot?.metric_key) metrics.add(String(row.after_snapshot.metric_key))
  }
  for (const row of rows) {
    const choice = choices[rowKey(row)]
    if (row.status !== 'pending' || !choice?.decision) continue
    const { decision } = choice
    const target = decision === 'apply_existing' ? choice.target ?? row.target_task_id ?? row.target_fact_id : null
    if (decision === 'apply_existing') {
      if (!target || (target !== (row.target_task_id ?? row.target_fact_id) && !row.candidates_json.some(c => c.id === target))) throw new Error('请为所选建议指定候选目标')
      const key = row.entity_type + '/' + target
      if (targets.has(key)) throw new Error('同一个目标只能确认一次，请调整所选建议')
      targets.add(key)
    }
    if (decision === 'create_new' && row.change_type !== 'create' && !row.needs_target_selection) throw new Error('这条建议需要选择已有目标')
    const base = { change_id: row.id, decision }
    if (decision === 'reject') {
      if (row.entity_type === 'task') task_decisions.push(base)
      else fact_decisions.push(base)
      continue
    }
    let override = Object.keys(choice.override).length ? choice.override : undefined
    if (row.entity_type === 'fact') {
      const payload = { ...row.proposed_payload, ...override } as FactDecision['payload_override']
      const existing = facts.find(f => f.id === target)
      if ((payload?.fact_type ?? existing?.fact_type) === 'metric' && !(payload?.metric_key || existing?.metric_key)) {
        const title = (payload?.title || existing?.title)?.trim()
        if (!title) throw new Error('请为统计事实填写标题或选择统计口径')
        override = { ...override, metric_key: title }
      }
      const key = (override?.metric_key || payload?.metric_key || existing?.metric_key)?.trim().toLowerCase().replaceAll(' ', '_')
      if (key) {
        if (metrics.has(key) || (decision === 'create_new' && facts.some(f => f.metric_key === key && f.status !== 'archived'))) throw new Error('同一统计口径不能重复确认，请核对事实目标')
        metrics.add(key)
      }
      fact_decisions.push({ ...base, ...(target ? { target_fact_id: target } : {}), ...(override ? { payload_override: override as FactDecision['payload_override'] } : {}) })
    } else task_decisions.push({ ...base, ...(target ? { target_task_id: target } : {}), ...(override ? { payload_override: override as TaskDecision['payload_override'] } : {}) })
  }
  if (!task_decisions.length && !fact_decisions.length) throw new Error('请先选择本次要确认或拒绝的建议')
  return { task_decisions, fact_decisions }
}
