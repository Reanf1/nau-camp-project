import type { LinkedProjectSummary, ProjectItemSync, SpeechOut } from './stage2'
export type Kind = 'conclusion' | 'question' | 'action_item'
export type Presence = 'explicit' | 'tbd' | 'unmentioned'
export type Confirmation = 'ai_confirmed' | 'manual_confirmed' | 'unconfirmed'
export type Stamp = { created_at: string; updated_at: string }

export type { Capabilities, Capability as Service } from './stage3'

export interface MetadataExtractOut {
  title: string | null
  meeting_date: string | null
  meeting_hour: string | null
  participants: string[]
}

export interface Meeting extends Stamp {
  meeting_datetime: string
  id: number
  title: string
  meeting_date: string
  meeting_hour: string
  participants: string[]
  model_name: string | null
  projects: LinkedProjectSummary[]
  has_minutes: boolean
  has_active_document: boolean
  latest_speech_job_status: SpeechOut['status'] | null
  allocation_revision: number
  deleted: boolean
}

export interface Segment {
  id: number
  segment_index: number
  char_start: number
  char_end: number
  speaker: string | null
  text: string
  uncertain: boolean
}

export interface Document {
  created_at: string
  id: number
  meeting_id: number
  version: number
  is_active: boolean
  is_deleted: boolean
  raw_text: string
  normalized_text: string
  content_hash: string
  char_count: number
  estimated_tokens: number
  segments: Segment[]
}

export interface Ref {
  document_id: number
  segment_index: number
  char_start: number
  char_end: number
  quote: string
  anchor_texts?: string[] | null
  match_level: 'exact' | 'normalized' | 'fuzzy' | 'manual'
}

export interface Item extends Stamp {
  project_sync: ProjectItemSync | null
  id: number
  minutes_id: number
  item_type: Kind
  ordinal: number
  content: string
  owner: string | null
  owner_status: Presence
  due_date: string | null
  due_date_raw: string | null
  due_date_status: Presence
  status: string
  due_time_display: string | null
  confidence: number
  confirmation_source: Confirmation
  source_refs: Ref[]
  evidence_status: 'verified' | 'needs_review' | 'manual'
  review_hint: string | null
  is_manually_edited: boolean
}

export interface DateChangeWarning {
  item_id: number
  content: string
  due_date_raw: string
  current_due_display: string | null
  suggested_due_display: string
}

export interface Minutes extends Stamp {
  date_change_warnings: DateChangeWarning[]
  id: number
  meeting_id: number
  document_id: number | null
  status: 'pending' | 'generating' | 'saved' | 'failed'
  needs_regenerate: boolean
  summary_needs_regenerate: boolean
  last_generation_error: string | null
  summary: string
  summary_source_refs: Ref[]
  revision_no: number
  model_name: string | null
  prompt_version: string | null
  conclusions: Item[]
  action_items: Item[]
  pending_items: Item[]
}

export interface Audit {
  id: number
  biz_type: 'meeting' | 'minutes'
  biz_id: number
  action: 'allocation_update' | 'update_meeting' | 'delete' | 'replace_document' | 'regenerate_overwrite' | 'regenerate_summary' | 'regenerate_items' | 'edit'
  before_json: Record<string, unknown> | null
  after_json: Record<string, unknown> | null
  trace_id: string
  created_at: string
}

export type ExportFormat = 'docx' | 'xlsx' | 'md'
export type RegenerateScope = 'summary' | 'items' | 'all'

// 工作台提交已核对的两个版本，接口仍兼容省略版本的请求。
export interface DocumentVersions {
  expected_document_id: number | null
  expected_revision_no: number
}

export interface DocumentCreate {
  expected_document_id?: number | null
  expected_revision_no?: number | null
  raw_text: string
  confirm_overwrite?: boolean
  speech_job_id?: number | null
  speaker_map?: Record<string, string> | null
  uncertain_segments?: number[] | null
}

export interface Generate {
  expected_document_id?: number | null
  expected_revision_no?: number | null
  mode?: 'ensure' | 'regenerate'
  scope?: RegenerateScope
  confirm_overwrite?: boolean
  guidance?: string | null
}

// 未编辑的字段省略，正文、状态和出处等沿用返回值的非空类型。
export type ItemEdit = Partial<Pick<Item, 'item_type' | 'content' | 'owner' | 'owner_status' |
  'due_date' | 'due_date_raw' | 'due_date_status' | 'status' | 'due_time_display' | 'source_refs'>> & {
    id?: number | null
    confirmation_source?: 'manual_confirmed' | 'unconfirmed' | null
    confirm?: boolean
  }

export interface MinutesEdit {
  revision_no: number
  summary?: string
  summary_source_refs?: Ref[]
  items?: ItemEdit[]
  delete_item_ids?: number[]
}

export type ItemPatch = ItemEdit & ({ id: number } | { item_type: Kind; content: string })
export interface MinutesPatch extends MinutesEdit { items?: ItemPatch[] }

// 用互斥的两种原文输入决定 JSON 或 multipart，避免同时提交文本和文件。
export type Transcript = { raw_text: string } | { file: File }
export type MeetingTimeInput = { meeting_datetime: string; meeting_date?: string; meeting_hour?: string } |
  { meeting_date: string; meeting_hour: string; meeting_datetime?: string }

export interface MeetingFields {
  title: string
  meeting_date: string
  meeting_hour: string
  participants?: string[]
}

export interface MeetingEdit extends Partial<MeetingFields> {
  meeting_datetime?: string | null
  expected_title?: string | null
  expected_meeting_date?: string | null
  expected_meeting_hour?: string | null
  expected_participants?: string[] | null
}
