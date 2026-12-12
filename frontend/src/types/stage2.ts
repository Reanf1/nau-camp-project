// 会议出处带所属会议，跨会议回查时保留原文版本及码点区间。
import type { Minutes, Ref, Stamp } from './stage1'
export interface ProjectRef extends Ref { meeting_id?: number | null }

export interface LinkedProjectSummary {
  id: number
  name: string
  relation_source: 'candidate' | 'confirmed'
}

export interface ProjectItemSync {
  project_id: number
  project_name: string
  entity_type: 'task' | 'conclusion'
  conclusion_id: number | null
  conclusion_code: string | null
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

export interface ProjectEdit {
  name?: string
  description?: string
}

export interface NewProject {
  name: string
  description?: string
  draft_key: string
}

export interface Assignment {
  expected_target_revision?: number | null
  minutes_item_id: number
  decision: 'assign_existing' | 'assign_new' | 'unassign'
  project_id?: number | null
  draft_key?: string | null
  target_action?: 'create_task' | 'update_task' | 'create_conclusion' | 'update_conclusion' | null
  target_task_id?: number | null
  target_conclusion_id?: number | null
  task_payload?: TaskPayload | null
  conclusion_payload?: ConclusionPayload | null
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
  owner_status?: 'explicit' | 'tbd' | 'unmentioned' | null
  due_date?: string | null
  due_date_raw?: string | null
  due_date_status?: 'explicit' | 'tbd' | 'unmentioned' | null
  due_time_display?: string | null
  progress_note?: string | null
}

export interface ConclusionPayload {
  content?: string | null
  note?: string | null
}

export interface SpeechConfirm {
  expected_document_id?: number | null
  expected_revision_no?: number | null
  speaker_map?: Record<string, string>
  uncertain_segments?: Array<number>
  final_text: string
  confirm_overwrite?: boolean
}

export interface ProjectOut {
  created_at: string
  updated_at: string
  id: number
  name: string
  description: string
  state_revision: number
  deleted: boolean
}

export interface ProjectMeeting {
  meeting_date: string
  meeting_hour: string
  confirmed_at: string | null
  id: number
  title: string
  relation_source: string
  needs_resync: boolean
  meeting_datetime: string
}

export interface ProjectDetail {
  stale_items: StaleProjectItem[]
  created_at: string
  updated_at: string
  id: number
  name: string
  description: string
  state_revision: number
  deleted: boolean
  meetings: Array<ProjectMeeting>
}

export interface SuggestedTarget {
  project_id: number | null
  proposed_new_project_name: string | null
  draft_key: string | null
  target_action: 'create_task' | 'update_task' | 'create_conclusion' | 'update_conclusion' | null
  target_task_id: number | null
  target_conclusion_id: number | null
  proposed_payload: (TaskPayload | ConclusionPayload) & Record<string, unknown>
}

export interface AllocationOut {
  needs_resync: boolean
  confirmed_at: string | null
  suggestion: SuggestedTarget | null
  applied_project_id: number | null
  allocation_status: string
  item_status: string
  owner: string | null
  owner_status: 'explicit' | 'tbd' | 'unmentioned'
  due_date: string | null
  due_date_raw: string | null
  due_date_status: 'explicit' | 'tbd' | 'unmentioned'
  due_time_display: string | null
  source_refs: Array<ProjectRef>
  target_action: 'create_task' | 'update_task' | 'create_conclusion' | 'update_conclusion' | null
  target_task_id: number | null
  target_conclusion_id: number | null
  proposed_payload: (TaskPayload | ConclusionPayload) & Record<string, unknown>
  applied_task_id: number | null
  applied_conclusion_id: number | null
  applied_payload: TaskSnapshot | ConclusionSnapshot | null
  minutes_item_id: number
  item_type: string
  content: string
  project_id: number | null
  status: string
  proposed_new_project_name: string | null
  draft_key: string | null
}

export interface AllocationsOut {
  stale_items: StaleProjectItem[]
  meeting_id: number
  minutes_revision: number
  allocation_revision: number
  allocations: Array<AllocationOut>
}

export interface TaskOut {
  created_at: string
  updated_at: string
  id: number
  project_id: number
  title: string
  origin_minutes_item_id: number | null
  revision_no: number
  last_source_meeting_id: number | null
  last_source_meeting_title: string | null
  last_source_meeting_deleted: boolean
  last_source_minutes_item_id: number | null
  last_source_refs: ProjectRef[]
  deleted: boolean
  task_code: string
  description: string | null
  status: 'todo' | 'in_progress' | 'done' | 'cancelled'
  owner: string | null
  owner_status: 'explicit' | 'tbd' | 'unmentioned'
  due_date: string | null
  due_date_raw: string | null
  due_date_status: 'explicit' | 'tbd' | 'unmentioned'
  due_time_display: string | null
  progress_note: string | null
}

export interface ConclusionOut {
  created_at: string
  updated_at: string
  id: number
  project_id: number
  conclusion_code: string
  content: string
  note: string | null
  revision_no: number
  deleted: boolean
  last_source_meeting_id: number | null
  last_source_meeting_title: string | null
  last_source_meeting_deleted: boolean
  last_source_minutes_item_id: number | null
  last_source_refs: ProjectRef[]
}

export type TaskSnapshot = TaskPayload & Record<string, unknown> & { deleted?: boolean }

export type ConclusionSnapshot = ConclusionPayload & Record<string, unknown> & { deleted?: boolean }

export type MeetingSnapshot = { id: number; title: string; meeting_datetime?: string }

export type EventSnapshot = TaskSnapshot | ConclusionSnapshot | MeetingSnapshot

export interface AffectedItem {
  id: number
  entity_type: 'task' | 'conclusion'
  code: string
  title: string
  disposition: 'deleted' | 'reverted'
  before_snapshot: TaskSnapshot | ConclusionSnapshot
  after_snapshot: TaskSnapshot | ConclusionSnapshot
}

export interface EventOut {
  id: number
  project_id: number
  action: 'create_task' | 'update_task' | 'delete_task' | 'create_conclusion' | 'update_conclusion' | 'delete_conclusion' | 'add_meeting' | 'remove_meeting' | 'delete_meeting' | 'keep_stale_item' | 'withdraw_stale_item'
  source_kind: 'meeting' | 'manual' | 'system'
  created_at: string
  target_type: 'task' | 'conclusion' | 'meeting'
  target_id: number
  target_code: string | null
  target_title: string
  meeting_id: number | null
  meeting_title: string | null
  meeting_datetime: string | null
  meeting_deleted: boolean
  source_minutes_item_id: number | null
  source_item_type: string | null
  source_refs: Array<ProjectRef>
  before_snapshot: EventSnapshot | null
  after_snapshot: EventSnapshot | null
  affected_items: Array<AffectedItem>
  active: boolean
}

export interface TaskProgress {
  title: string | null
  description: string | null
  status: 'todo' | 'in_progress' | 'done' | 'cancelled' | null
  owner: string | null
  owner_status: 'explicit' | 'tbd' | 'unmentioned' | null
  due_date: string | null
  due_date_raw: string | null
  due_date_status: 'explicit' | 'tbd' | 'unmentioned' | null
  due_time_display: string | null
  progress_note: string | null
  id: number
  task_code: string
  steps: Array<EventOut>
}

export interface ConclusionProgress {
  content: string | null
  note: string | null
  id: number
  conclusion_code: string
  steps: Array<EventOut>
}

export interface BeforeMeeting {
  prior_meetings: Array<ProjectMeeting>
  conclusions: Array<ConclusionProgress>
  tasks: Array<TaskProgress>
}

export interface MeetingChanges {
  project_created_in_meeting: boolean
  meeting_linked: boolean
  conclusion_changes: Array<EventOut>
  task_changes: Array<EventOut>
}

export interface ProjectProgress {
  linked_projects: Array<LinkedProjectSummary>
  selected_project_id: number | null
  before_meeting: BeforeMeeting
  current_meeting_changes: MeetingChanges
}

export interface SpeechTurn {
  speaker: string | null
  start_ms: number | null
  end_ms: number | null
  text: string
}

export interface SpeechOut {
  created_at: string
  updated_at: string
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

export type TaskEdit = TaskPayload & { expected_revision?: number | null }
export type ConclusionEdit = ConclusionPayload & { expected_revision?: number | null }

export interface StaleProjectItem {
  id: number
  event_ids: number[]
  project_id: number
  project_name: string
  entity_type: 'task' | 'conclusion'
  entity_id: number
  code: string
  title: string
  source_meeting_id: number
  source_meeting_title: string
  action_kind: 'created' | 'updated'
}
export type StaleResolution = Pick<StaleProjectItem, 'entity_type' | 'entity_id' | 'source_meeting_id'> & {
  expected_event_ids: number[]
  decision: 'keep' | 'withdraw'
}

export interface TaskResults {
  minutes_generate: Minutes
  allocation_suggest: AllocationsOut
  speech_transcribe: SpeechOut
}
export interface BackgroundTaskOut extends Stamp {
  id: number
  task_type: keyof TaskResults
  status: 'queued' | 'running' | 'succeeded' | 'failed'
  title: string
  meeting_id: number | null
  speech_job_id: number | null
  progress_current: number
  progress_total: number
  progress_text: string
  error_message: string | null
  started_at: string | null
  finished_at: string | null
}
export interface BackgroundTasksOut { active_count: number; tasks: BackgroundTaskOut[] }
export type BackgroundTaskDetail<K extends keyof TaskResults = keyof TaskResults> = BackgroundTaskOut & { result: TaskResults[K] | null }
