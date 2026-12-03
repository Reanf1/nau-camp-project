# 阶段二后端接口

建会时可粘贴文本、上传文档或上传录音。在弹窗内编辑最终原文后，可提取会议信息、创建会议或创建并生成纪要。项目页先确认每条正式事项的归属，再比对项目并逐条审批变更。每次写入后的响应都可用于刷新当前视图。

## HTTP 约定

下表路径均以 `/api/v1` 开头，健康检查的完整路径是 `/health`。JSON 成功包为 `{code: 0, message: "ok", data: T, trace_id: string}`，HTTP 200。错误包同形，含业务错误码和排查用的 `trace_id`。`X-Trace-Id` 可由调用端传入。录音播放与文件导出直接返回字节。日期为 `YYYY-MM-DD`，会议小时为 `HH:00`。请求编号使用 `crypto.randomUUID()` 生成的小写 UUID，同一操作断网重发时复用原编号和原参数。

### 会议、逐字稿和纪要

| 方法与路径 | 请求 | 成功 data / 结果 |
| --- | --- | --- |
| GET /health（根路径） | 无 | Health |
| GET /time | 无 | TimeInfo |
| GET /system/capabilities | 无 | Capabilities，包括支持的音频后缀、大小和时长 |
| POST /meetings | MeetingCreate 或 multipart | MeetingOut |
| GET /meetings | 可选 q、project_id、include_candidates | MeetingOut[]，按会议编号倒序 |
| POST /meetings/parse-document | multipart，file（.txt 或 .docx） | ParsedDocumentOut，返回完整原文、Unicode 码点数和原文件名 |
| POST /meetings/extract-metadata | TranscriptInput 或 multipart | MetadataExtractOut |
| GET /meetings/{mid} | 无 | MeetingOut |
| PATCH /meetings/{mid} | MeetingEdit | MeetingOut |
| DELETE /meetings/{mid} | 无 | MeetingOut，同事务撤回该会议对项目的贡献 |
| POST /meetings/{mid}/documents | DocumentCreate 或 multipart | DocumentOut，新生效版本 |
| GET /meetings/{mid}/document | 无 | DocumentOut，当前版本 |
| GET /meetings/{mid}/documents/{did} | 无 | DocumentOut，含 is_deleted，会议已删仍可回查 |
| GET /meetings/{mid}/audit-logs | 无 | AuditOut[] |
| POST /meetings/{mid}/minutes:generate | Generate，可省略 | MinutesOut |
| GET /meetings/{mid}/minutes | 无 | MinutesOut |
| PATCH /minutes/{rid} | MinutesEdit | MinutesOut |
| GET /minutes/{rid}/export | format=docx、xlsx 或 md | 文件，文件名见 Content-Disposition |

建会必填 `title`、`meeting_date`、`meeting_hour`。`input_mode` 默认 `text`，JSON 用 `raw_text`，表单用 `file`。元数据预填和原文替换的表单同样用 `file`。支持 UTF-8（可带 BOM）的 .txt 和 .docx，Word 按正文顺序读取非空段落与表格行，单元格间用空格分隔。表单的 `participants` 为 JSON 字符串数组。原文超出文件上限、解压上限或清洗后字符上限均返回 41300。

文档预解析不写入会议或原文版本。后缀错误返回 415/41500，文件、解压大小或原文码点数超限返回 413/41300，空白文档返回 422/42210。编辑解析结果后使用 JSON 提交最终的 `raw_text`。

提取参会人时，对话稿只采用明确的参会名单和行首真实姓名。只有匿名发言标签且没有名单时返回空数组。纯叙述稿可根据明确出席本次会议的语句提取姓名。

建会前转写的录音存放于 `storage/audio/drafts/{job_id}.{ext}`，任务的 `meeting_id` 为 null。可直接查询任务、按 Range 回听和按任务编号重试转写。建会时在 JSON 中提交 `raw_text` 与 `speech_job_id`，可同时提供 `speaker_map` 和从零开始的 `uncertain_segments`。一次事务内将待校对的草稿绑定至新会议、保存第一版原文及存疑段落，并将任务标记为 confirmed、设置 confirmed_document_id。重复认领或任务未就绪返回 409/40903，可查询会议列表或任务状态核对结果。

已有会议通过 `POST /meetings/{mid}/documents` 提交同样的录音校对字段和最终原文。若已有保存的纪要，须在用户确认后传 `confirm_overwrite: true`，否则返回 409/40908，草稿仍可继续编辑。保存成功后，录音归属、确认状态、新原文版本与纪要的 `needs_regenerate` 在同一事务内更新，历史出处仍可回查。

兼容的录音会议壳请求示例为 `{"title":"周例会","meeting_date":"2026-12-03","meeting_hour":"09:00","input_mode":"audio"}`。可选 `project_id` 创建候选关联。按项目筛选时默认仅含已确认会议，传 `include_candidates=true` 可显示候选关系。全局列表默认返回所有有效项目关联，显式传 `false` 会隐藏结果内的候选关联。会议壳的 `has_active_document` 为 false，此时查当前原文返回 40401。

纪要保存、分项重生成及 T1 出处的其余字段规则见[阶段一契约](stage1-api.md)。

### 把关一 · 录音校对

| 方法与路径 | 请求 | 成功 data / 结果 |
| --- | --- | --- |
| POST /speech/transcribe | multipart，file、request_id，可选 duration_seconds | SpeechOut，建会前转写的草稿 |
| POST /meetings/{mid}/audio | multipart，file、request_id，可选 duration_seconds | SpeechOut，返回转写初稿 |
| GET /meetings/{mid}/audio/jobs | 无 | SpeechOut[]，最新在前 |
| GET /speech/jobs/{jid} | 无 | SpeechOut |
| GET /speech/jobs/{jid}/audio | 可选 Range 请求头 | 音频字节，完整 200，范围 206，越界 416 |
| POST /speech/jobs/{jid}:transcribe | 无请求体 | SpeechOut，重试失败或租约过期的任务 |
| POST /meetings/{mid}/audio/{jid}:confirm | SpeechConfirm | DocumentOut，新生效版本 |

默认限制为 25 MiB、600 秒，界面读取 capabilities 的实际值。允许 mp3、wav、m4a、ogg、flac、aac、webm。上传端能取得时长时传秒数，可包含小数。服务端同时读取可解析的 PCM WAV 时长。有效音频只需上传一次，上传后的云端错误带 `data.job_id`。播放时使用返回的 MIME 类型和 `Content-Range`。同编号、同会议、同文件名及内容重发可查询同一任务。

任务从 `uploaded` 进入 `transcribing`，成功进入 `pending_review`，失败进入 `failed`。轮次按毫秒给出起止时间，不能取得的时间或说话人为 null。声学 ID 0 对应“说话人 1”，相邻同人的句子合并成一个轮次。双声道等导致分离失败时自动关闭分离重试一次，共用原超时预算。同步百炼模型使用带 format 的请求，openai_compatible 使用 audio/transcriptions。默认 mock 可离线测试，云端模型默认为 qwen-audio-3.1-asr-flash-filetrans。[百炼临时上传](https://help.aliyun.com/zh/model-studio/get-temporary-file-url) · [录音转写协议](https://help.aliyun.com/zh/model-studio/qwen-audio-asr-filetrans-http-api)

确认示例为 `{"final_text":"说话人 1：我负责整理报名名单。\n说话人 2：收到。","speaker_map":{"说话人 1":"王悦"},"uncertain_segments":[0],"confirm_overwrite":false}`。姓名仅替换发言行开头的署名。段号从 0 开始，按最终校对稿经说话人替换、T1 分段后的顺序编号。同人相连的发言可能合为一段。校对成功后任务为 `confirmed`，重新确认会生成新文档版本，原转写初稿仍可查询。仅最新录音可以确认；已有保存纪要或基准原文已变化时需明确覆盖。转写失败也可填写人工逐字稿走同一确认接口。会议缺少原文或最新录音尚待确认时，连复用已生成纪要的请求也返回 40905。引用存疑段落的生成条目含 `review_hint="转写存疑·建议复核"`。

### 项目、事项归属和差异审批

| 方法与路径 | 请求 | 成功 data |
| --- | --- | --- |
| POST /projects | ProjectCreate | ProjectOut |
| GET /projects | 无 | ProjectOut[]，有效项目，最新在前 |
| GET /projects/{pid} | 无 | ProjectDetail，含关联会议及 needs_resync |
| PATCH /projects/{pid} | ProjectEdit | ProjectOut |
| DELETE /projects/{pid} | 无 | ProjectOut，deleted=true |
| GET /projects/{pid}/tasks | 无 | TaskOut[] |
| GET /tasks/{tid}/history | 无 | ChangeOut[]，曾经生效的变更，含撤回标记，最近在前 |
| GET /projects/{pid}/facts | 无 | FactOut[] |
| GET /projects/{pid}/history | 无 | ChangeOut[]，含任务和事实 |
| POST /meetings/{mid}/allocations:suggest | 无请求体 | AllocationsOut |
| GET /meetings/{mid}/allocations | 无 | AllocationsOut |
| POST /meetings/{mid}/allocations:confirm | AllocationConfirm | AllocationsOut |
| POST /projects/{pid}/meetings/{mid}/reviews:generate | 无请求体 | ReviewOut |
| GET /projects/{pid}/meetings/{mid}/reviews/latest | 无 | ReviewOut 或 null，尚无批次时 HTTP 200 |
| POST /project-reviews/{rid}:resolve | Resolve | ReviewOut |
| POST /projects/{pid}/manual-changes | Manual | TaskOut 或 FactOut，由 entity_type 决定 |
| POST /tasks/{tid}:migrate | Migrate | TaskOut，保留任务 ID，使用目标项目的新编号 |

归属面板的「新建项目」先调用 `POST /projects`，返回后选中该项目。通过 AI 建议创建时，同组事项共享新项目编号，其他事项也可从列表选取。点击「确认事项归属」时用 `assign_existing` 和真实的 `project_id` 批量保存。

**归属确认。** 只处理已保存纪要的正式条目。提交当前纪要与归属版本。已有项目用 assign_existing 和 project_id，新建用 assign_new 和 draft_key，并在 new_projects 中提供名称和说明；已建立映射的 draft_key 可直接复用。取消归属用 unassign。一条事项最多归到一个项目。每次确认成功使 allocation_revision 加一。纯候选关系及没有已归属正式事项的项目不能生成比对批次。

```json
{
  "request_id": "04269226-1a44-4822-b50f-669cc1da795d",
  "expected_minutes_revision": 1,
  "expected_allocation_revision": 0,
  "new_projects": [{"draft_key": "supplies", "name": "物资借还"}],
  "allocations": [
    {"minutes_item_id": 12, "decision": "assign_existing", "project_id": 3},
    {"minutes_item_id": 13, "decision": "assign_new", "draft_key": "supplies"}
  ]
}
```

**比对与审批。** 建议绑定纪要、归属、项目三层版本。比对中为 generating，随后为 pending 或 resolved（零建议），失败为 failed。再次生成会复用仍有效的批次，已过期的生成租约可以接手。提交前可查看建议、候选目标快照与核验过的出处。每次仅需提交本次选择的行。apply_existing 指向原目标，存在多个候选时传对应 target_task_id 或 target_fact_id；create_new 用于新增或多候选转新；reject 拒绝。payload_override 为该类实体的字段补丁。建议的 status 为 pending、applied、rejected、stale 或 withdrawn（来源会议已撤回）。

```json
{
  "request_id": "14ad3c7a-b525-4850-b083-4b2b48330eb9",
  "task_decisions": [{"change_id": 7, "decision": "apply_existing", "target_task_id": 4,
                      "payload_override": {"owner": "王悦", "owner_status": "explicit"}}],
  "fact_decisions": [{"change_id": 2, "decision": "reject"}]
}
```

确认部分建议后批次为 partially_resolved，可用新的请求编号继续处理剩余建议。全部处理完为 resolved。一次请求有生效写入时，项目版本只加一，同时推进本批次 expected_state_revision；纯拒绝保留版本。校验失败整次回滚。相同目标或相同统计口径重复提交返回 40907。已有归档统计项再次出现会恢复原记录。mark_conflict 保留原 current_value，将争议说明放入 conflict_notes，source_refs 合并不同会议各自的原文坐标。

**人工补录和迁移。** manual-changes 以 target_id 区分新增与更正，必填 change_reason、expected_state_revision、request_id。人工创建可无原文出处，历史保留操作原因与前后快照。新任务至少提供 title，新事实至少提供 title、fact_type、current_value，metric 还要提供 metric_key。migrate 必填原项目、目标项目和任务三个预期版本。迁移会同步原有效行动项的归属，同时在两边各写一条历史；旧编号永久保留在迁出历史中。重复请求返回最初响应。

### T1 与项目状态联动

- 有 origin_minutes_item_id 的任务在审批、人工更正或会议撤回后，同事务把状态和负责人、截止时间回写至来源卡片。todo、in_progress、done、cancelled 分别对应 T1 的 open、in_progress、done、cancelled，导出显示“未完成、进行中、已完成、已取消”。行动项的 project_sync 同时给出项目、任务编号和最新进展。
- 结论的原始拍板文字和引文保留。project_sync 展示有效事实的 current_value 与 conflict_notes，同时匹配事实首次来源和已生效事实变更的来源事项。多个匹配按事实最近更新时间选择。任务和事实清单提供 last_source_meeting_title 和 last_source_meeting_deleted，前端可据此决定是否打开会议详情。
- T1 原文替换、纪要编辑、事项重生成及归属变更使相关待审批次过期。已删除或重生成覆盖的条目归属置 superseded。项目详情的 meetings[].needs_resync 表示该会议的原文、纪要或归属版本需要重新整理或比对，或批次已失效。
- 删除项目时，失效待审批次及事项归属，递增受影响有效会议的归属版本。T1 中原来的卡片、摘要和文档继续可读，project_sync 自动为空。
- 删除会议时，撤回该会议单独产生的任务与事实，多场会议共同推进的记录按剩余生效历史重建。任务回滚同步到来源卡片。保留下来的历史快照及引文按原审批记录展示，撤回的多会议变更标记为 withdrawn。无其他有效关联会议且无纯手工任务、事实的项目自动软删。历史出处按 `/meetings/{ref.meeting_id}/documents/{ref.document_id}` 查阅，对 normalized_text 使用从 0 开始的 Unicode 码点半开区间 [char_start, char_end)。JavaScript 可用 Array.from(text).slice(start,end).join("")。

### 数据库升级

启动时在同一迁移锁下核对 001、002 的校验和，补齐旧库缺少的归属版本列和存疑标记。早期单项目库的项目版本、任务编号、会议关联、task_review 批次与已生效变更均保留原编号。有效来源行动项回填为 confirmed 归属，已隐藏来源回填为 superseded。早期任务表与变更表保存在 legacy_project_task、legacy_task_change，新接口读取阶段二结构。原场会议的历史文档仍可按编号查询。

### 错误与重试

| HTTP / code | 前端处理 |
| --- | --- |
| 404 / 40401 | 资源已删除、尚无纪要或对应原文不存在。历史出处走指定版本的文档接口 |
| 409 / 40901 | 纪要编辑版本冲突，保留草稿并刷新 revision_no |
| 409 / 40902 | 有效生成或转写租约占用，稍后查询 |
| 409 / 40903 | 重新获取纪要、归属或项目版本后再比对；已有任务改归属走迁移接口 |
| 409 / 40905 | 先确认最新录音校对稿 |
| 409 / 40906 | 同一请求编号参数不同，新的操作使用新编号 |
| 409 / 40907 | 同目标或统计口径冲突，修改本次选择 |
| 409 / 40908 | 已有纪要或原文已更改，提示用户决定是否覆盖 |
| 413 / 41300 | 文件、时长、字符数或模型输入超过上限 |
| 415 / 41500 | 输入格式或文件后缀不支持 |
| 422 / 42200 | 重新检查字段、JSON、文件编码或损坏的 Word 文档 |
| 422 / 42210 | 原文、摘要或条目为空 |
| 422 / 42212 | T1 手工出处校验失败 |
| 422 / 42213 | 段号、条目、候选目标或具体变更字段无效 |
| 422 / 42215 | 尚无已确认项目关联或已归属正式条目 |
| 429 / 42901 | 模型限流，稍后重试 |
| 502 / 50201 | 模型输出经一次修复仍不合法 |
| 502 / 50202 | 录音转写失败，使用返回的 job_id 查询或重试 |
| 503 / 50301 | 服务或配置不可用 |
| 504 / 50401 | 超时，转写错误中保留 job_id |
| 500 / 50000 | 保留输入和 trace_id 以便排查 |

## TypeScript 字段契约

下列字段对应 HTTP JSON。原文坐标和各类 ID 均为整数，日期和时间戳在传输时均为字符串。PATCH 只提交修改字段。模型建议及历史快照随 entity_type 使用相应实体字段。后端运行时的完整 OpenAPI 可从 `/openapi.json` 获取。

```ts
type Envelope<T> = { code: number; message: string; data: T; trace_id: string }

interface TranscriptInput {
  raw_text: string
}

type MeetingCreate = { title: string; meeting_date: string; meeting_hour: string;
  participants?: string[]; project_id?: number | null } & (
  { input_mode?: "text"; raw_text: string; speech_job_id?: number | null;
    speaker_map?: Record<string, string>; uncertain_segments?: number[] } | { input_mode: "audio"; raw_text?: null })

interface ParsedDocumentOut {
  raw_text: string
  char_count: number
  filename: string
}

interface MeetingEdit {
  title?: string
  meeting_date?: string
  meeting_hour?: string
  participants?: Array<string>
}

interface DocumentCreate {
  raw_text: string
  confirm_overwrite?: boolean
  speech_job_id?: number | null
  speaker_map?: Record<string, string> | null
  uncertain_segments?: number[] | null
}

interface Generate {
  mode?: "ensure" | "regenerate"
  scope?: "all" | "summary" | "items"
  confirm_overwrite?: boolean
  guidance?: string | null
}

interface ItemEdit {
  id?: number | null
  item_type?: "conclusion" | "question" | "action_item" | null
  content?: string | null
  owner?: string | null
  owner_status?: "explicit" | "tbd" | "unmentioned" | null
  due_date?: string | null
  due_date_raw?: string | null
  due_date_status?: "explicit" | "tbd" | "unmentioned" | null
  due_time_display?: string | null
  confirm?: boolean
  confirmation_source?: "manual_confirmed" | "unconfirmed" | null
  status?: string | null
  source_refs?: Array<Ref> | null
}

interface MinutesEdit {
  revision_no: number
  summary?: string | null
  summary_source_refs?: Array<Ref> | null
  items?: Array<ItemEdit>
  delete_item_ids?: Array<number>
}

interface ProjectCreate {
  name: string
  description?: string
}

interface ProjectEdit {
  name?: string
  description?: string
}

interface NewProject {
  name: string
  description?: string
  draft_key: string
}

interface Assignment {
  minutes_item_id: number
  decision: "assign_existing" | "assign_new" | "unassign"
  project_id?: number | null
  draft_key?: string | null
}

interface AllocationConfirm {
  request_id: string
  expected_minutes_revision: number
  expected_allocation_revision: number
  new_projects?: Array<NewProject>
  allocations: Array<Assignment>
}

interface TaskPayload {
  title?: string | null
  description?: string | null
  status?: "todo" | "in_progress" | "done" | "cancelled" | null
  owner?: string | null
  owner_status?: "explicit" | "tbd" | "unmentioned" | null
  due_date?: string | null
  due_date_raw?: string | null
  due_date_status?: "explicit" | "tbd" | "unmentioned" | null
  due_time_display?: string | null
  progress_note?: string | null
}

interface FactPayload {
  title?: string | null
  fact_type?: "arrangement" | "metric" | "risk" | "scope" | null
  metric_key?: string | null
  current_value?: string | null
  status?: "active" | "resolved" | "conflict" | "archived" | null
  conflict_notes?: string | null
}

interface TaskDecision {
  change_id: number
  decision: "apply_existing" | "create_new" | "reject"
  target_task_id?: number | null
  payload_override?: TaskPayload | null
}

interface FactDecision {
  change_id: number
  decision: "apply_existing" | "create_new" | "reject"
  target_fact_id?: number | null
  payload_override?: FactPayload | null
}

interface Resolve {
  request_id: string
  task_decisions?: Array<TaskDecision>
  fact_decisions?: Array<FactDecision>
}

interface Manual {
  request_id: string
  expected_state_revision: number
  entity_type: "task" | "fact"
  target_id?: number | null
  payload: TaskPayload | FactPayload
  change_reason: string
}

interface Migrate {
  request_id: string
  target_project_id: number
  expected_source_state_revision: number
  expected_target_state_revision: number
  expected_task_revision: number
  change_reason: string
}

interface SpeechConfirm {
  final_text: string
  speaker_map?: Record<string, string>
  uncertain_segments?: Array<number>
  confirm_overwrite?: boolean
}

interface Health {
  status: "ok"
  database: "ok"
}

interface TimeInfo {
  iso: string
  date: string
  time: string
  timestamp: number
  timezone: string
}

interface Capability {
  mode: "mock" | "openai" | "cloud"
  provider: string
  model: string
  available: boolean
  streaming: boolean
}

interface Limits {
  t1_max_chars: number
  t3_max_context_chars: number
  audio_formats: Array<string>
  max_audio_duration_seconds: number
  max_audio_upload_mb: number
  max_doc_upload_mb: number
}

interface Capabilities {
  llm: Capability
  asr: Capability
  tts: Capability
  limits: Limits
}

interface Ref {
  document_id: number
  segment_index: number
  char_start: number
  char_end: number
  quote: string
  match_level: "exact" | "normalized" | "fuzzy" | "manual"
  anchor_texts?: Array<string> | null
}

interface ProjectRef {
  document_id: number
  segment_index: number
  char_start: number
  char_end: number
  quote: string
  match_level: "exact" | "normalized" | "fuzzy" | "manual"
  anchor_texts?: Array<string> | null
  meeting_id?: number | null
}

interface LinkedProjectSummary {
  id: number
  name: string
  relation_source: "candidate" | "confirmed"
}

interface ProjectItemSync {
  project_id: number
  project_name: string
  entity_type: "task" | "fact"
  status: string
  task_id: number | null
  task_code: string | null
  progress_note: string | null
  fact_id: number | null
  fact_code: string | null
  current_value: string | null
  conflict_notes: string | null
}

interface MeetingOut {
  created_at: string
  updated_at: string
  projects: Array<LinkedProjectSummary>
  has_active_document: boolean
  latest_speech_job_status: string | null
  id: number
  title: string
  meeting_date: string
  meeting_hour: string
  participants: Array<string>
  model_name: string | null
  allocation_revision: number
  deleted: boolean
}

interface MetadataExtractOut {
  title: string | null
  meeting_date: string | null
  meeting_hour: string | null
  participants: Array<string>
}

interface Segment {
  id: number
  segment_index: number
  char_start: number
  char_end: number
  speaker: string | null
  text: string
  uncertain: boolean
}

interface DocumentOut {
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
  segments: Array<Segment>
}

interface ItemOut {
  created_at: string
  updated_at: string
  project_sync: ProjectItemSync | null
  id: number
  minutes_id: number
  item_type: "conclusion" | "question" | "action_item"
  ordinal: number
  content: string
  owner: string | null
  owner_status: "explicit" | "tbd" | "unmentioned"
  due_date: string | null
  due_date_raw: string | null
  due_date_status: "explicit" | "tbd" | "unmentioned"
  due_time_display: string | null
  confidence: number
  confirmation_source: "ai_confirmed" | "manual_confirmed" | "unconfirmed"
  status: string
  source_refs: Array<Ref>
  evidence_status: "verified" | "needs_review" | "manual"
  review_hint: string | null
  is_manually_edited: boolean
}

interface MinutesOut {
  created_at: string
  updated_at: string
  id: number
  meeting_id: number
  document_id: number | null
  status: "pending" | "generating" | "saved" | "failed"
  needs_regenerate: boolean
  summary_needs_regenerate: boolean
  last_generation_error: string | null
  summary: string
  summary_source_refs: Array<Ref>
  revision_no: number
  model_name: string | null
  prompt_version: string | null
  conclusions: Array<ItemOut>
  action_items: Array<ItemOut>
  pending_items: Array<ItemOut>
}

interface AuditOut {
  id: number
  biz_type: string
  biz_id: number
  action: string
  before_json: Record<string, unknown> | null
  after_json: Record<string, unknown> | null
  trace_id: string
  created_at: string
}

interface ProjectOut {
  created_at: string
  updated_at: string
  id: number
  name: string
  description: string
  state_revision: number
  deleted: boolean
}

interface ProjectMeeting {
  id: number
  title: string
  relation_source: string
  needs_resync: boolean
}

interface ProjectDetail {
  created_at: string
  updated_at: string
  id: number
  name: string
  description: string
  state_revision: number
  deleted: boolean
  meetings: Array<ProjectMeeting>
}

interface AllocationOut {
  minutes_item_id: number
  item_type: string
  content: string
  project_id: number | null
  status: string
  proposed_new_project_name: string | null
  draft_key: string | null
}

interface AllocationsOut {
  meeting_id: number
  minutes_revision: number
  allocation_revision: number
  allocations: Array<AllocationOut>
}

interface TaskOut {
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
  task_code: string
  description: string | null
  status: "todo" | "in_progress" | "done" | "cancelled"
  owner: string | null
  owner_status: "explicit" | "tbd" | "unmentioned"
  due_date: string | null
  due_date_raw: string | null
  due_date_status: "explicit" | "tbd" | "unmentioned"
  due_time_display: string | null
  progress_note: string | null
}

interface FactOut {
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
  fact_code: string
  fact_type: "arrangement" | "metric" | "risk" | "scope"
  metric_key: string | null
  current_value: string
  status: "active" | "resolved" | "conflict" | "archived"
  conflict_notes: string | null
}

interface ChangeOut {
  id: number
  entity_type: "task" | "fact"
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
  status: "pending" | "applied" | "rejected" | "stale" | "withdrawn"
  resolved_at: string | null
}

interface ReviewOut {
  id: number
  project_id: number
  meeting_id: number
  minutes_revision: number
  allocation_revision: number
  base_state_revision: number
  expected_state_revision: number
  status: "generating" | "pending" | "partially_resolved" | "resolved" | "failed" | "stale"
  task_changes: Array<ChangeOut>
  fact_changes: Array<ChangeOut>
}

interface SpeechTurn {
  speaker: string | null
  start_ms: number | null
  end_ms: number | null
  text: string
}

interface SpeechOut {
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
  status: "uploaded" | "transcribing" | "pending_review" | "confirmed" | "failed"
  raw_text: string | null
  raw_segments_json: Array<SpeechTurn>
  speaker_map_json: Record<string, string>
  final_text: string | null
  provider: string
  error_code: number | null
  error_message: string | null
}

```
