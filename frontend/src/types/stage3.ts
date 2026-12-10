// 主题与材料版本、已发布研判及实时语音消息均沿用服务端契约。
export type Envelope<T> = { code: number; message: string; data: T; trace_id: string }

export interface AskDecision {
  request_id: string
  question_text: string
  speech_job_id?: number | null
}

export interface Capabilities {
  llm: Capability
  asr: Capability
  tts: VoiceCapability
  realtime_voice: VoiceCapability
  limits: Limits
}

export interface Capability {
  mode: 'mock' | 'openai' | 'cloud'
  provider: string
  model: string
  available: boolean
  streaming: boolean
}

export interface Conflict {
  topic: string
  summary: string
  side_a: string
  side_a_refs: Array<DecisionRef>
  side_b: string
  side_b_refs: Array<DecisionRef>
}

export interface DecisionAnswerOut {
  created_at: string
  id: number
  topic_id: number
  speech_job_id: number | null
  request_id: string
  question_text: string
  material_set_revision: number
  material_snapshot_json: Array<Snapshot>
  judgment_status: 'sufficient' | 'insufficient_evidence'
  result_json: DecisionResult
  model_name: string
  prompt_version: string
}

export interface DecisionProgress {
  request_id: string
  status: 'processing' | 'succeeded' | 'failed'
  stage: 'preparing' | 'calling_llm' | 'verifying' | 'succeeded' | 'failed'
  answer_id: number | null
  error_code: number | null
  error_message: string | null
}

export interface DecisionRef {
  material_id: number
  material_revision_id: number
  char_start: number
  char_end: number
  quote: string
  location?: string
}

export interface DecisionResult {
  core_facts: Array<Fact>
  supporting_evidence: Array<Evidence>
  conflicts: Array<Conflict>
  missing_info_gaps: Array<string>
  judgment: Judgment
  next_actions: Array<NextAction>
  unverified_warnings: Array<string>
  speech_script: string
}

export interface Evidence {
  text: string
  source_refs: Array<DecisionRef>
}

export interface Fact {
  text: string
  source_refs: Array<DecisionRef>
  label: 'fact'
}

export interface Judgment {
  summary: string
  stance: string
  label: 'inference'
}

export interface Limits {
  t1_max_chars: number
  t3_max_context_chars: number
  audio_formats: Array<string>
  max_audio_duration_seconds: number
  max_audio_upload_mb: number
  max_doc_upload_mb: number
}

export interface MaterialCreate {
  source_format?: 'paste' | 'minutes'
  kind?: 'minutes_snapshot' | 'requirement' | 'schedule' | 'document' | 'other'
  title?: string | null
  text?: string | null
  source_minutes_id?: number | null
}

export interface MaterialEdit {
  expected_version?: number | null
  title?: string | null
  kind?: 'minutes_snapshot' | 'requirement' | 'schedule' | 'document' | 'other' | null
  text?: string | null
  sync_from_minutes?: boolean
}

export interface MaterialOut {
  created_at: string
  updated_at: string
  id: number
  topic_id: number
  title: string
  kind: 'minutes_snapshot' | 'requirement' | 'schedule' | 'document' | 'other'
  current_version: number
  material_revision_id: number
  source_filename: string | null
  source_format: 'paste' | 'minutes' | 'txt' | 'md' | 'docx' | 'xlsx' | 'pdf'
  char_count: number
  source_minutes_id: number | null
  source_minutes_revision: number | null
  source_minutes_outdated: boolean
  archived_at: string | null
}

export interface MaterialSegment {
  segment_index: number
  char_start: number
  char_end: number
  text: string
  location: string
}

export interface NextAction {
  text: string
  label: 'recommendation'
}

export interface QuestionAudioOut {
  job_id: number
  raw_text: string
}

export interface ReadAnswer {
  decision_answer_id: number
  voice?: string | null
  format?: 'wav' | 'mp3' | null
}

export interface RevisionOut {
  created_at: string
  id: number
  material_id: number
  version: number
  kind: 'minutes_snapshot' | 'requirement' | 'schedule' | 'document' | 'other'
  title: string
  source_filename: string | null
  source_format: 'paste' | 'minutes' | 'txt' | 'md' | 'docx' | 'xlsx' | 'pdf'
  normalized_text: string
  content_hash: string
  char_count: number
  segments_json: Array<MaterialSegment>
  source_minutes_revision: number | null
  is_archived: boolean
}

export interface Snapshot {
  material_id: number
  material_revision_id: number
  version: number
  title: string
  kind: 'minutes_snapshot' | 'requirement' | 'schedule' | 'document' | 'other'
}

export interface TopicCreate {
  title: string
  description?: string
}

export interface TopicEdit {
  title?: string | null
  description?: string | null
}

export interface TopicOut {
  created_at: string
  updated_at: string
  id: number
  title: string
  description: string
  material_set_revision: number
  active_material_count: number
  latest_analysis_at: string | null
  deleted: boolean
}

export interface VoiceCapability {
  mode: 'mock' | 'cloud' | 'disabled'
  provider: string
  model: string
  available: boolean
  streaming: boolean
  voice: string
}

export type TurnMode = 'server_vad' | 'smart_turn' | 'manual'
export type ClientVoiceEvent =
  | { type: 'session.configure'; mode?: TurnMode; threshold?: number; silence_duration_ms?: number }
  | { type: 'audio.append'; audio: string }
  | { type: 'audio.commit' | 'close' }
  | { type: 'text'; text: string }
  | { type: 'interrupt' | 'playback'; played_ms?: number; played_text?: string; item_id?: string }

export type ServerVoiceEvent =
  | { type: 'session.ready' | 'session.updated'; mode: TurnMode; threshold: number; silence_duration_ms: number; input_sample_rate: 16000; output_sample_rate: 24000 }
  | { type: 'input_audio_buffer.speech_started' }
  | { type: 'conversation.item.input_audio_transcription.completed'; transcript: string }
  | { type: 'response.created'; response_id: string }
  | { type: 'response.audio.delta' | 'response.audio_transcript.delta'; response_id: string | null; item_id: string; delta: string }
  | { type: 'response.done'; response_id: string; status: string }
  | { type: 'interrupted'; played_ms: number; played_text: string }
  | { type: 'tool_call_started'; call_id: string; request_id: string }
  | { type: 'decision_answer_ready'; call_id: string; answer: DecisionAnswerOut }
  | { type: 'error'; code: number; message: string; call_id?: string; request_id?: string }
