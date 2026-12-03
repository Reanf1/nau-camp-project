// 阶段二请求与响应字段与接口契约保持一致。
import type { Presence, Ref, Stamp } from './stage1'

export interface ProjectRef extends Ref { meeting_id?: number | null }

export interface LinkedProjectSummary {
  id: number
  name: string
  relation_source: 'candidate' | 'confirmed'
}

export interface ProjectItemSync {
  project_id: number
  project_name: string
  entity_type: 'task' | 'fact'
  status: string
  task_id: number | null
  task_code: string | null
  progress_note: string | null
  fact_id: number | null
  fact_code: string | null
  current_value: string | null
  conflict_notes: string | null
}

export interface ProjectCreate {
  name: string
  description?: string
}

export type ProjectEdit = Partial<ProjectCreate>

export interface NewProject extends ProjectCreate {
  draft_key: string
}

export interface Assignment {
  minutes_item_id: number
  decision: 'assign_existing' | 'assign_new' | 'unassign'
  project_id?: number | null
  draft_key?: string | null
}

export interface AllocationConfirm {
  request_id: string
  expected_minutes_revision: number
  expected_allocation_revision: number
  new_projects?: Array<NewProject>
  allocations: Array<Assignment>
}

export interface TaskPayload {
  title?: string | null
  description?: string | null
  status?: 'todo' | 'in_progress' | 'done' | 'cancelled' | null
  owner?: string | null
  owner_status?: Presence | null
  due_date?: string | null
  due_date_raw?: string | null
  due_date_status?: Presence | null
  due_time_display?: string | null
  progress_note?: string | null
}

export interface FactPayload {
  title?: string | null
  fact_type?: 'arrangement' | 'metric' | 'risk' | 'scope' | null
  metric_key?: string | null
  current_value?: string | null
  status?: 'active' | 'resolved' | 'conflict' | 'archived' | null
  conflict_notes?: string | null
}

export interface TaskDecision {
  change_id: number
  decision: 'apply_existing' | 'create_new' | 'reject'
  target_task_id?: number | null
  payload_override?: TaskPayload | null
}

export interface FactDecision {
  change_id: number
  decision: 'apply_existing' | 'create_new' | 'reject'
  target_fact_id?: number | null
  payload_override?: FactPayload | null
}

export interface Resolve {
  request_id: string
  task_decisions?: Array<TaskDecision>
  fact_decisions?: Array<FactDecision>
}

export interface Manual {
  request_id: string
  expected_state_revision: number
  entity_type: 'task' | 'fact'
  target_id?: number | null
  payload: TaskPayload | FactPayload
  change_reason: string
}

export interface Migrate {
  request_id: string
  target_project_id: number
  expected_source_state_revision: number
  expected_target_state_revision: number
  expected_task_revision: number
  change_reason: string
}

export interface SpeechConfirm {
  final_text: string
  speaker_map?: Record<string, string>
  uncertain_segments?: Array<number>
  confirm_overwrite?: boolean
}

export interface ProjectOut extends Stamp {
  id: number
  name: string
  description: string
  state_revision: number
  deleted: boolean
}

export interface ProjectMeeting {
  id: number
  title: string
  relation_source: string
  needs_resync: boolean
}

export interface ProjectDetail extends ProjectOut {
  meetings: Array<ProjectMeeting>
}

export interface AllocationOut {
  minutes_item_id: number
  item_type: string
  content: string
  project_id: number | null
  status: string
  proposed_new_project_name: string | null
  draft_key: string | null
}

export interface AllocationsOut {
  meeting_id: number
  minutes_revision: number
  allocation_revision: number
  allocations: Array<AllocationOut>
}

interface ProjectEntity extends Stamp {
  id: number
  project_id: number
  title: string
  origin_minutes_item_id: number | null
  revision_no: number
  last_source_meeting_id: number | null
  last_source_meeting_title: string | null
  last_source_meeting_deleted: boolean
}

export interface TaskOut extends ProjectEntity {
  task_code: string
  description: string | null
  status: 'todo' | 'in_progress' | 'done' | 'cancelled'
  owner: string | null
  owner_status: Presence
  due_date: string | null
  due_date_raw: string | null
  due_date_status: Presence
  due_time_display: string | null
  progress_note: string | null
}

export interface FactOut extends ProjectEntity {
  fact_code: string
  fact_type: 'arrangement' | 'metric' | 'risk' | 'scope'
  metric_key: string | null
  current_value: string
  status: 'active' | 'resolved' | 'conflict' | 'archived'
  conflict_notes: string | null
}

export interface ChangeOut {
  id: number
  entity_type: 'task' | 'fact'
  review_id: number | null
  project_id: number
  ordinal: number
  source_minutes_item_id: number | null
  source_refs: Array<ProjectRef>
  change_type: string
  change_reason: string
  proposed_payload: TaskPayload | FactPayload
  candidates_json: Array<Record<string, unknown>>
  needs_target_selection: boolean
  target_task_id: number | null
  target_fact_id: number | null
  before_snapshot: Record<string, unknown> | null
  after_snapshot: Record<string, unknown> | null
  status: 'pending' | 'applied' | 'rejected' | 'stale' | 'withdrawn'
  resolved_at: string | null
}

export interface ReviewOut {
  id: number
  project_id: number
  meeting_id: number
  minutes_revision: number
  allocation_revision: number
  base_state_revision: number
  expected_state_revision: number
  status: 'generating' | 'pending' | 'partially_resolved' | 'resolved' | 'failed' | 'stale'
  task_changes: Array<ChangeOut>
  fact_changes: Array<ChangeOut>
}

export interface SpeechTurn {
  speaker: string | null
  start_ms: number | null
  end_ms: number | null
  text: string
}

export interface SpeechOut extends Stamp {
  id: number
  purpose: string
  meeting_id: number | null
  base_document_id: number | null
  confirmed_document_id: number | null
  request_id: string
  original_name: string
  mime_type: string
  file_size: number
  status: 'uploaded' | 'transcribing' | 'pending_review' | 'confirmed' | 'failed'
  raw_text: string | null
  raw_segments_json: Array<SpeechTurn>
  speaker_map_json: Record<string, string>
  final_text: string | null
  provider: string
  error_code: number | null
  error_message: string | null
}
