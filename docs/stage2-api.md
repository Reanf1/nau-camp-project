# 阶段二后端接口

建会时可粘贴文本、上传文档或上传录音。在弹窗内编辑最终原文后，可提取会议信息、创建会议或创建并生成纪要。会议内确认正式事项归属时直接登记到项目，项目详情可单独管理任务、结论与会议关联。每次写入后的响应都可用于刷新当前视图。

## HTTP 约定

下表路径均以 `/api/v1` 开头，健康检查的完整路径是 `/health`。JSON 成功包为 `{code: 0, message: "ok", data: T, trace_id: string}`，HTTP 200。错误包同形，含业务错误码和排查用的 `trace_id`。`X-Trace-Id` 可由调用端传入。录音播放与文件导出直接返回字节。日期为 `YYYY-MM-DD`，会议时间为业务当地的 `YYYY-MM-DDTHH:mm`，精确到分钟；created_at、updated_at、confirmed_at、resolved_at 等记录时间统一返回带 `+00:00` 的 UTC ISO 8601。百炼分析模型的默认标识为 `deepseek-v4.1-flash-1017`。请求编号使用 `crypto.randomUUID()` 生成的小写 UUID，同一操作断网重发时复用原编号和原参数。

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

建会必填 `title` 和会议时间。既可传 `meeting_date` 与 `meeting_hour`（HH:mm），也可只传 `meeting_datetime`。同时提供时以组合字段为准，编辑会议规则相同。`input_mode` 默认 `text`，JSON 用 `raw_text`，表单用 `file`。元数据预填和原文替换的表单同样用 `file`。支持 UTF-8（可带 BOM）的 .txt 和 .docx，Word 按正文顺序读取非空段落与表格行，单元格间用空格分隔。表单的 `participants` 为 JSON 字符串数组。原文超出文件上限、解压上限或清洗后字符上限均返回 41300。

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

### 项目、任务与结论

| 方法与路径 | 请求 | 成功 data |
| --- | --- | --- |
| POST /projects | ProjectCreate | ProjectOut |
| GET /projects | 无 | ProjectOut[]，仅有效项目 |
| GET /projects/{pid} | 无 | ProjectDetail，含创建、更新时间和关联会议 |
| PATCH /projects/{pid} | ProjectEdit | ProjectOut |
| DELETE /projects/{pid} | 无 | ProjectOut，deleted 为 true |
| GET /projects/{pid}/tasks | 无 | TaskOut[] |
| POST /projects/{pid}/tasks | TaskPayload，必填 title | TaskOut |
| PATCH /projects/{pid}/tasks/{tid} | TaskPayload，至少一个修改字段 | TaskOut |
| DELETE /projects/{pid}/tasks/{tid} | 无 | TaskOut，deleted 为 true |
| GET /tasks/{tid}/history | 无 | EventOut[]，含已撤回步骤 |
| GET /projects/{pid}/conclusions | 无 | ConclusionOut[] |
| POST /projects/{pid}/conclusions | ConclusionPayload，必填 content | ConclusionOut |
| PATCH /projects/{pid}/conclusions/{cid} | ConclusionPayload，至少一个修改字段 | ConclusionOut |
| DELETE /projects/{pid}/conclusions/{cid} | 无 | ConclusionOut，deleted 为 true |
| GET /conclusions/{cid}/history | 无 | EventOut[]，含已撤回步骤 |
| POST /projects/{pid}/meetings | LinkMeeting，即 {"meeting_id": 7} | ProjectDetail，重复关联只产生一条 add_meeting |
| DELETE /projects/{pid}/meetings/{mid} | 无 | ProjectDetail，历史产生 remove_meeting |
| GET /projects/{pid}/history | 无 | EventOut[]，项目全部有效历史，最新在前 |

项目详情中的会议按日期、分钟、会议 ID 正序排列。正式关联为 confirmed；旧客户端显式提供的候选关系为 candidate，前端可据此区分。needs_resync 提示来源纪要重新生成、修改或旧审批过期，需检查事项归属。

清单仅返回有效条目。任务按进行中、已完成、未开始、已取消排序，同状态按条目 ID 正序。任务编号为 T-001 等，结论编号为 C-001 等。业务结论使用 content 和可选 note。更新可选文本字段时，省略表示保留，传 null 表示清空。仅传 owner 或 due_date 时会推导相应明确程度；明确程度为 explicit 时须有具体值。各清单提供最近来源会议的编号、标题和删除标记，纯手工条目可无会议。

### 在会议内确认归属

| 方法与路径 | 请求 | 成功 data |
| --- | --- | --- |
| GET /meetings/{mid}/allocations | 无 | AllocationsOut，当前归属、已生效条目及最近建议 |
| POST /meetings/{mid}/allocations:suggest | 无 | AllocationsOut，本次建议及原有生效条目 |
| POST /meetings/{mid}/allocations:confirm | AllocationConfirm | AllocationsOut，已提交的台账结果 |

模型输入包括每条正式行动项、正式结论、对应引文，以及所有有效项目的有效任务和结论。建议可以选择已有项目、以 draft_key 分组的新项目，或暂不归属。建议接口只保存推荐，台账在用户确认后写入。行动项可用 create_task 或 update_task；结论可用 create_conclusion、update_conclusion，也可用 update_task 推进已有任务。更新须传对应目标 ID 和至少一个有依据的修改字段，新建时省略目标 ID。项目与目标不匹配会导致整批回滚。

每行的 status 和 allocation_status 均表示归属状态，item_status 是 T1 原卡片状态。owner、owner_status、due_date、due_date_raw、due_date_status、due_time_display 和 content 同样来自本场会议。suggestion 为最近一次模型推荐，confirm 后清空。suggest 响应的顶层 project_id、draft_key、target_action、target_*_id、proposed_payload 显示推荐值，GET 对已确认行显示当前选择。applied_project_id、applied_task_id、applied_conclusion_id 和 applied_payload 始终描述已确认目标及其当前字段。建议尚未确认时这些字段可为 null。

确认仅提交这次编辑的行，带上列表返回的两个版本。assign_existing 传 project_id，assign_new 传 draft_key；首次使用的 draft_key 还要在 new_projects 中给出项目名称。同一会议复用 draft_key 会找到同一项目。unassign 只传事项 ID 和 decision。每条事项只保留一份有效贡献。重复编辑同一新建条目沿用原 ID 和编号；取消、换项目或换目标时，先撤回原贡献并重建原条目，再写入新目标。项目与会议的既有关联仍可在项目详情管理。一次成功提交使 allocation_revision 加一。网络重试复用相同请求编号与内容，变更参数或版本须使用新编号。

```json
{
  "request_id": "04269226-1a44-4822-b50f-669cc1da795d",
  "expected_minutes_revision": 1,
  "expected_allocation_revision": 0,
  "new_projects": [{"draft_key":"supplies","name":"物资借还"}],
  "allocations": [
    {"minutes_item_id":12,"decision":"assign_existing","project_id":3,"target_action":"update_task",
     "target_task_id":8,"task_payload":{"status":"done","progress_note":"海报已定稿发布"}},
    {"minutes_item_id":13,"decision":"assign_new","draft_key":"supplies","target_action":"create_conclusion",
     "conclusion_payload":{"content":"现场共需两个展位","note":"由服务台统一登记"}}
  ]
}
```

### 会议项目进度与修改历史

| 方法与路径 | 请求 | 成功 data |
| --- | --- | --- |
| GET /meetings/{mid}/project-progress | 可选 project_id | ProjectProgress |

linked_projects 仅含已确认、仍有效的项目，按项目 ID 正序，默认选中第一项。无关联时返回空数组、selected_project_id 为 null、空的两组进度；传入未关联的项目返回 42213。

before_meeting.prior_meetings 按会议时间正序列出更早的关联会议。tasks 和 conclusions 给出截至本次会议开始前的业务快照，每个 steps 均带来源会议信息和依据。current_meeting_changes 给出 project_created_in_meeting、meeting_linked 及本场会议的两类生效变化。action 表示新增或更新，target_code、target_title 为当时的条目编号和标题，source_item_type 可区分行动项和支撑任务更新的结论。before_snapshot、after_snapshot 只显示相应时间点可见的字段。

比较顺序为 (meeting_date, meeting_hour, meeting.id)。同一分钟内 ID 小者在前。服务端按此顺序重放会议明确修改的字段，过滤手工事件、已删除会议和已撤回贡献。此视图不受重新查看时间、项目页人工编辑、后来会议的完成状态影响。人工新增的条目仅在有会议对它产生贡献时才进入相应会议视图，显示该场会议有依据的字段。

项目历史按 created_at、事件 ID 逆序。source_kind 为 meeting 或 manual；手工关联、解除关联和删除会议属于 manual，meeting_id 标识操作涉及的会议。所有事件给出目标、前后快照、来源会议时间和 source_refs，手工无引文时为空数组。项目页列出有效事件；单条任务及结论历史还保留已撤回的步骤，active=false。remove_meeting 与 delete_meeting 的 affected_items 包含每个条目的编号、标题、类型、处置和前后快照。deleted 表示该目标已软删除，reverted 表示按剩余贡献重建。单条发展历史也可查看该撤回步骤。

### 会议记录与项目台账的边界

T1 卡片的状态、负责人、期限、正文、引文、会议原文和摘要只记录该场会议。T2 更新仅写项目台账及历史。T1 导出读取会议自己的字段。project_sync 是可选的只读关联，显示有效任务的状态与进展，或有效结论的现值和说明。任务删除或项目删除后，关联提示为空。

删除项目会使归属与待审批次失效，会议原始记录继续可查。解除会议关联只撤回该会议在这个项目中的贡献。删除会议则在一个事务内撤回它在所有相关项目中的贡献，按其余有效会议和手工变更重建台账。最后一场关联会议移除后，项目继续保留。出处按 `/meetings/{ref.meeting_id}/documents/{ref.document_id}` 查询，包括已删除会议的历史原文。引文为 Unicode 码点半开区间，可用 `Array.from(text).slice(start, end).join("")`。

### 旧客户端兼容接口

新客户端直接使用归属确认和清单编辑接口。已保存的旧批次、事实 ID 与原文出处可继续读取。

| 方法与路径 | 请求 | 成功 data |
| --- | --- | --- |
| GET /projects/{pid}/facts | 无 | FactOut[]，兼容旧分类字段 |
| POST /projects/{pid}/meetings/{mid}/reviews:generate | 无 | ReviewOut，仅旧版已归属、尚未直接入账的事项 |
| GET /projects/{pid}/meetings/{mid}/reviews/latest | 无 | ReviewOut 或 null，无批次仍为 HTTP 200 |
| POST /project-reviews/{rid}:resolve | Resolve | ReviewOut，可分次确认或拒绝 |
| POST /projects/{pid}/manual-changes | Manual | TaskOut 或 FactOut，带原因和预期版本的旧补录 |
| POST /tasks/{tid}:migrate | Migrate | TaskOut，保留 ID，目标项目分配新编号 |

旧批次仍按会议、归属、项目版本核验，纯拒绝不推进项目版本。旧批次的 resolved_at 也使用 UTC。新流程确认后再对同一批事项申请比对会返回 40903。历史文档里的旧 F 编号可通过事实 ID 与新结论视图关联。

### 数据库升级

启动时自动核对 001、002、003 的登记与校验和，再升级 SQLite 或 MySQL 8.0。003 保留已有任务、结论、会议和文档 ID，放宽会议分钟约束，并从旧批次快照与已确认关系回填历史事件。旧原型如果只保存过部分字段，升级仅能回填留存的字段；历史上已写入 T1 的卡片值作为既有会议记录保留。

### 错误与重试

| HTTP / code | 前端处理 |
| --- | --- |
| 404 / 40401 | 资源已删除、尚无纪要或对应原文不存在。历史出处走指定版本的文档接口 |
| 409 / 40901 | 纪要编辑版本冲突，保留草稿并刷新 revision_no |
| 409 / 40902 | 有效生成或转写租约占用，稍后查询 |
| 409 / 40903 | 获取最新纪要与归属版本再提交；已直接入账的事项在归属页面修改 |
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

下列字段对应 HTTP JSON。原文坐标和各类 ID 均为整数，日期和时间戳在传输时均为字符串。PATCH 只提交修改字段。历史快照随 target_type 使用对应业务字段。后端运行时的完整 OpenAPI 可从 `/openapi.json` 获取。

```ts
type Envelope<T> = { code: number; message: string; data: T; trace_id: string }

interface TranscriptInput {
  raw_text: string
}

type MeetingCreate = { title: string; participants?: string[]; project_id?: number | null }
  & ({ meeting_datetime: string; meeting_date?: string; meeting_hour?: string }
     | { meeting_date: string; meeting_hour: string; meeting_datetime?: string })
  & ({ input_mode?: "text"; raw_text: string; speech_job_id?: number | null;
       speaker_map?: Record<string, string>; uncertain_segments?: number[] } | { input_mode: "audio"; raw_text?: null })

interface MeetingEdit {
  meeting_datetime?: string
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
  uncertain_segments?: Array<number> | null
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
  target_action?: "create_task" | "update_task" | "create_conclusion" | "update_conclusion" | null
  target_task_id?: number | null
  target_conclusion_id?: number | null
  task_payload?: TaskPayload | null
  conclusion_payload?: ConclusionPayload | null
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

interface ConclusionPayload {
  content?: string | null
  note?: string | null
}

interface LinkMeeting {
  meeting_id: number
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
  speaker_map?: Record<string, string>
  uncertain_segments?: Array<number>
  final_text: string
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
  entity_type: "task" | "conclusion" | "fact"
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

interface MeetingOut {
  meeting_date: string
  meeting_hour: string
  created_at: string
  updated_at: string
  projects: Array<LinkedProjectSummary>
  has_active_document: boolean
  latest_speech_job_status: string | null
  id: number
  title: string
  participants: Array<string>
  model_name: string | null
  allocation_revision: number
  deleted: boolean
  meeting_datetime: string
}

interface ParsedDocumentOut {
  raw_text: string
  char_count: number
  filename: string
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
  meeting_date: string
  meeting_hour: string
  confirmed_at: string | null
  id: number
  title: string
  relation_source: string
  needs_resync: boolean
  meeting_datetime: string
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

interface SuggestedTarget {
  project_id: number | null
  proposed_new_project_name: string | null
  draft_key: string | null
  target_action: "create_task" | "update_task" | "create_conclusion" | "update_conclusion" | null
  target_task_id: number | null
  target_conclusion_id: number | null
  proposed_payload: TaskPayload | ConclusionPayload
}

interface AllocationOut {
  confirmed_at: string | null
  suggestion: SuggestedTarget | null
  applied_project_id: number | null
  allocation_status: string
  item_status: string
  owner: string | null
  owner_status: "explicit" | "tbd" | "unmentioned"
  due_date: string | null
  due_date_raw: string | null
  due_date_status: "explicit" | "tbd" | "unmentioned"
  due_time_display: string | null
  source_refs: Array<ProjectRef>
  target_action: "create_task" | "update_task" | "create_conclusion" | "update_conclusion" | null
  target_task_id: number | null
  target_conclusion_id: number | null
  proposed_payload: TaskPayload | ConclusionPayload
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
  deleted: boolean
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

interface ConclusionOut {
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
}

// 新版业务快照保存全部业务字段。旧审批只能回填当时已保存的字段。
type TaskSnapshot = TaskPayload & { deleted?: boolean }
type ConclusionSnapshot = ConclusionPayload & { deleted?: boolean }
type MeetingSnapshot = { id: number; title: string; meeting_datetime?: string }
type EventSnapshot = TaskSnapshot | ConclusionSnapshot | MeetingSnapshot

interface AffectedItem {
  id: number
  entity_type: "task" | "conclusion"
  code: string
  title: string
  disposition: "deleted" | "reverted"
  before_snapshot: TaskSnapshot | ConclusionSnapshot
  after_snapshot: TaskSnapshot | ConclusionSnapshot
}

interface EventOut {
  id: number
  project_id: number
  action: "create_task" | "update_task" | "delete_task" | "create_conclusion" | "update_conclusion" | "delete_conclusion" | "add_meeting" | "remove_meeting" | "delete_meeting"
  source_kind: "meeting" | "manual"
  created_at: string
  target_type: "task" | "conclusion" | "meeting"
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

interface TaskProgress {
  title: string | null
  description: string | null
  status: "todo" | "in_progress" | "done" | "cancelled" | null
  owner: string | null
  owner_status: "explicit" | "tbd" | "unmentioned" | null
  due_date: string | null
  due_date_raw: string | null
  due_date_status: "explicit" | "tbd" | "unmentioned" | null
  due_time_display: string | null
  progress_note: string | null
  id: number
  task_code: string
  steps: Array<EventOut>
}

interface ConclusionProgress {
  content: string | null
  note: string | null
  id: number
  conclusion_code: string
  steps: Array<EventOut>
}

interface BeforeMeeting {
  prior_meetings: Array<ProjectMeeting>
  conclusions: Array<ConclusionProgress>
  tasks: Array<TaskProgress>
}

interface MeetingChanges {
  project_created_in_meeting: boolean
  meeting_linked: boolean
  conclusion_changes: Array<EventOut>
  task_changes: Array<EventOut>
}

interface ProjectProgress {
  linked_projects: Array<LinkedProjectSummary>
  selected_project_id: number | null
  before_meeting: BeforeMeeting
  current_meeting_changes: MeetingChanges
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
