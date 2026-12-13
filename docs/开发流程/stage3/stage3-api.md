# T3 接口说明 · 材料分析与语音问答

用户可以在同一主题中比较 3–5 份材料，也可以把 [T1 保存的纪要](../stage1/stage1-api.md)作为其中一份。系统会记住每次分析使用的材料版本。即使用户后来调整了项目进度，仍然能从历史回答中打开当时的引文。

## 用样例验证一次调用

1. 创建主题，依次上传[样例 10–12](../../../samples/README.md)。先问“能否在两周内全量上线？”，用返回的材料版本和所在段落分别核对客户的两周要求与研发至少三周的评估。
2. 加入 13 的 Excel 和 14 的 Word，用新的请求编号再分析。分期模块的工期和全量工期要分开看。预算上限、压测时间和验收签字都是独立条件。
3. 样例 15 是语音问题，请通过 `question-audio` 上传。用户可以在提交前校对转写稿。问题录音不占用材料名额。离线转写只返回示例，离线朗读只播放测试音。真实语音服务的配置见[启动说明](../../../README.md)。

各场景的预期结果和实测范围见 [T3 测试记录](stage3-test-report.md)。文字提问和按键录音都使用 HTTP 接口，只有实时对话需要 WebSocket。

## HTTP 接口

表中路径的前缀均为 `/api/v1`。JSON 成功响应为 HTTP 200，正文使用 `Envelope<T>`。错误正文含整数 `code`、中文 `message`、可空 `data` 和 `trace_id`。记录时间为带 `+00:00` 的 UTC ISO 8601。请求编号使用 `crypto.randomUUID()` 生成的小写 UUID。朗读接口直接返回音频字节。

| 方法与路径 | 请求 | 成功 data 或响应 |
| --- | --- | --- |
| GET /system/capabilities | 无 | Capabilities，读取 tts、realtime_voice 及 limits 决定入口是否可用 |
| POST /topics | TopicCreate | TopicOut |
| GET /topics | 无 | TopicOut[]，有效主题按 ID 倒序 |
| GET /topics/{topic_id} | 无 | TopicOut，含有效材料数、材料集版本与最近发布时间 |
| PATCH /topics/{topic_id} | TopicEdit | TopicOut |
| DELETE /topics/{topic_id} | 无 | TopicOut，deleted 为 true |
| GET /topics/{topic_id}/materials | 无 | MaterialOut[]，仅有效材料，按 ID 正序 |
| POST /topics/{topic_id}/materials | MaterialCreate | MaterialOut，新建粘贴材料或导入纪要 |
| POST /topics/{topic_id}/materials/upload | multipart，file 必填，可选 title、kind | MaterialOut，新文件默认以文件名为标题，类型为 document |
| POST /materials/{material_id}/upload | multipart，file 必填，可选 title、kind、expected_version | MaterialOut，新版本默认沿用原材料标题与类型 |
| PATCH /materials/{material_id} | MaterialEdit | MaterialOut，编辑或同步后 current_version 加一 |
| DELETE /materials/{material_id} | 无 | MaterialOut，archived_at 为归档时间 |
| GET /materials/{material_id}/revisions/{version} | 无 | RevisionOut，归档后仍可按编号查到历史正文 |
| POST /topics/{topic_id}/decisions | AskDecision，可选查询参数 background，默认 false | 同步为 DecisionAnswerOut，后台为 DecisionProgress |
| GET /topics/{topic_id}/decisions/requests/{request_id} | 无 | DecisionProgress，终态含 answer_id 或 error_code、error_message |
| GET /topics/{topic_id}/decisions | 无 | DecisionAnswerOut[]，按发布 ID 倒序 |
| GET /decisions/{answer_id} | 无 | DecisionAnswerOut，保留分析时的材料清单 |
| POST /topics/{topic_id}/question-audio | multipart，file 和 request_id 必填 | QuestionAudioOut，raw_text 供校对，job_id 用于提交研判 |
| POST /speech/tts | ReadAnswer | audio/wav 或 audio/mpeg，按响应 Content-Type 播放 |

### 材料录入与原文跳转

- 粘贴材料传 `{title, text, kind?}`。导入纪要传 `{source_format:"minutes", source_minutes_id}`，这里使用纪要 ID。首次导入复制当时已保存的摘要和条目，同一主题再次导入同一份有效来源返回已有材料。
- 上传支持 UTF-8 TXT、Markdown、Word DOCX、Excel XLSX 和文字型 PDF，默认每个文件 10 MiB。上述格式的零字节文件统一返回 422/42210。Word 保留段落、表格的顺序。Excel 逐表输出 Markdown 表格并跳过空表。公式优先使用已保存的计算结果，百分比按单元格格式显示；缺少缓存的公式保留原式。PDF 按页插入 `[第 N 页]`。扫描件需要先完成文字识别。
- 每个主题可有 0–5 份有效材料。创建新材料、编辑、同步、重传和归档都会更新 `material_set_revision`。满五份时可更新已有材料。材料的 `current_version` 从 1 开始。标题、类型和正文都保存在版本中。需要回查的引用使用答案快照中的 `material_id` 和 `version`。
- 编辑、同步和重传已有材料时，可将打开编辑器时的 current_version 作为 expected_version（JSON 整数或 multipart 表单字段）提交。版本冲突返回 HTTP 409 / 40901，服务端保留当前材料与材料集版本。调用方可保留本地草稿，重新读取并核对差异后再次提交。省略该字段沿用原有覆盖行为。
- 新导入和同步生成的纪要快照沿用 T1 的确认状态。正文分别标明「已确定结论」「待确认结论」「行动项」「待确认行动项」「待确认议题」。行动项状态显示未完成、进行中、已完成或已取消。
- 来源纪要修订，或仅修改来源会议标题、日期、分钟时间，材料列表都会显示 `source_minutes_outdated: true`。用户同意同步后提交 `{sync_from_minutes:true}`。同步成功后提醒消失。来源纪要不存在或所属会议已删除时，`source_minutes_outdated` 返回 false，不再提示同步。保留已导入的快照正文与历史版本，已发布答案仍引用当时的版本和原文坐标。
- `char_start` 包含起点，`char_end` 排除终点，单位为 Unicode 码点。JavaScript 精确回显可用 `Array.from(revision.normalized_text).slice(ref.char_start, ref.char_end).join("")`。每条分句的 `location` 含段落位置，PDF 和工作表还带来源页或表名。

### 发起研判、轮询与举证规则

1. 准备 3–5 份有效材料，用同一个 request_id 重发同一问题。服务先持久化请求，锁定有效版本与标题，将问题、系统规则和全量材料计入上下文预算。默认最多 120,000 个码点，超出时返回 41300。
2. 后台调用先返回 preparing。轮询请求记录可见 calling_llm、verifying，成功后按 answer_id 读取答案。处理中重复 POST 返回 40902，同号改变问题或语音任务返回 40906。相同成功请求可以重放。请求最终失败后，同号重发返回原错误，重新发起分析使用新编号。每个请求占用一个 120 秒租约，最多发布一份答案。
3. 每条引文须属于本次快照中指定材料的指定版本。先核对模型给出的码点区间，再搜索逐字匹配。如同一句在摘要和正文中重复出现，选离模型起点最近的位置，等距或缺少整数起点时选较早的位置。仅有排版空白差异时，忽略空白后须能唯一定位。返回的 `quote` 始终等于锁定正文的 `[char_start, char_end)` 切片。同一出处列表中，同材料版本的相同区间、相同位置标签或重叠区间会归并，并按锁定原文重算坐标与位置。
   - `DecisionRef.location` 用于显示引文所在位置。服务端取锁定材料版本中与核实区间重叠的分段标签，例如 `第 3 段`、`[第 2 页] 第 4 段` 或 `[工作表 温控] 第 4 段`。跨段时以 `–` 连接首尾标签，如 `第 2 段–第 3 段`。首尾标签相同则只显示一次。无匹配分段或历史答案缺少该字段时，接口返回空字符串。原文高亮仍使用码点坐标。
   - 错属、改字、编造或无法定位的引文会计入 `unverified_warnings`。事实和依据须至少有一条有效引文。冲突须两边各有有效引文，且合计涉及至少两份材料。
   - 只要保有可核实的核心事实，就保留模型的 `judgment_status`、综合判断、立场和下一步建议。核对后核心事实为空时，服务端将状态改为 `insufficient_evidence`，提示依据不足并清空建议。
4. 发布前复核材料集版本。处理中改版会返回 40904，旧结果不会进入历史。轮询或提交时发现过期请求即记为 failed / 50401。客户端只能取得已核对的结果，speech_script 从已核对的判断、关键事实、分歧、主要缺口与下一步建议中提炼，最长 350 个码点。模型偶发的 JSON 围栏、缺失的固定标签以及非契约扩展字段可在同一次响应中整理或剥离。云端首次返回空正文、非法 JSON、无效结构，或开启思考时因输出额度耗尽而结束（`finish_reason=length`），且总预算还剩至少 1 秒时，服务端附带简明结构错误提示关闭思考并重试一次。两次尝试共享剩余租约，各自受 `LLM_TIMEOUT_SECONDS` 限制并独立记录用量。格式仍无效时返回 50201。上游限流、超时及其他服务错误沿用原错误码，直接结束本次请求。
5. 语音提问初稿自动去掉行首编号说话人标签，保留句内原话。先取得初稿，再以人工校对后的 question_text 和同主题的 speech_job_id 发起研判。普通文本问题可省略 speech_job_id。上传录音复用会议录音的七种格式、文件头、大小和时长核验。
6. 历史朗读按答案编号、播报稿、模型、音色和格式缓存，配置的提供方与模式分别使用独立缓存。流式 WAV 的 RIFF 和 data 长度按实际文件校正后才提供播放；旧缓存命中时也会核对。若 WAV 文件头或音频块已损坏，服务端清除该缓存并重新合成一次。百炼返回实际音频格式，离线模式返回有效 WAV 短音。可指定 wav 或 mp3，播放以响应 MIME 为准。语音服务出错时仍可从历史读取文字。

研判模型优先取 `LLM_DECISION_MODEL`，为空时复用 `LLM_MODEL`，默认 `deepseek-v4.1-flash-1017`。分析启用流式响应，研判默认关闭思考，为五步 JSON 留出输出额度。可通过 `LLM_DECISION_ENABLE_THINKING=true` 为首次尝试开启思考。实时语音模型默认为 `qwen-audio-3.1-realtime-flash`，音色为 `longanqian_v3.1`。答案朗读默认使用 `qwen3-tts-flash` 和 `Cherry`。百炼模式下各服务可复用 `DASHSCOPE_API_KEY`。

## 实时语音 WebSocket

连接 `WS /api/v1/topics/{topic_id}/realtime`。客户端和服务端通过 JSON 文本帧通信。连接成功后等待 `session.ready`。上行每帧为单声道、16 kHz、小端有符号 PCM16 的 Base64，下行为 24 kHz PCM16。每次音频追加可发送 20–40 毫秒，页面按到达顺序排队播放。

浏览器握手沿用 HTTP CORS 的来源规则。允许 HTTP 或 HTTPS 的 localhost、127.0.0.1 和私有 IPv4 网段（10/8、172.16/12、192.168/16），可带端口。非浏览器客户端可省略 Origin。其他来源在连接上游前拒绝握手（HTTP 403 或 WebSocket 1008）。

| 操作 | 客户端发送 | 服务端返回或行为 |
| --- | --- | --- |
| 调整轮次 | session.configure | session.updated。mode 可为 server_vad、smart_turn、manual。server_vad 的 threshold 为 0–1，默认 0.5，silence_duration_ms 为 100–10000，默认 800 |
| 实时输入 | audio.append | 自动轮次由上游检测语音并发出 input_audio_buffer.speech_started，识别完成后返回 transcript |
| 按键说话 | manual 下先 audio.append，再 audio.commit | 提交音频后触发回答 |
| 键入问题 | text | 发出用户消息并触发回答 |
| 接收回答 | 无 | response.created 开始，audio.delta 给 PCM，audio_transcript.delta 给增量字幕，response.done 结束 |
| 报告播放位置 | playback | played_ms 为实际播放毫秒数，played_text 为本次已播字幕前缀。请在播放过程中更新，供自动插话使用。可附 item_id，将回执绑定到指定语音条目 |
| 打断 | interrupt，可附最新播放位置 | 有正在生成的回答或未播完的音频时推 interrupted，页面随即停播、清空队列。已生成完毕且收到播完回执后，新提问正常开始。首 100 毫秒内或没有可确认字幕时，只取消尚在生成的上游回答。已确认的字幕前缀可随下次工具结果传回，不删除对话项或回灌音频 |
| 多源研判 | 模型按需调用工具 | tool_call_started 带 request_id。decision_answer_ready 带已落库的完整 answer，前端可立刻渲染卡片。随后语音模型根据该答案播报；即使用户打断，已发布卡片仍可回查 |
| 出错与关闭 | close 结束会话 | error 含业务码和中文消息。工具输入不满足要求时可继续对话。主题无效或服务不可用时连接随错误关闭 |

文字、手动提交录音及工具结果播报共用一个回答轮次。快速提交时，后续回答等待前一轮结束或取消确认。上游拒绝当前请求时释放该轮次。等待空闲、创建确认或取消确认超过 15 秒时，服务端返回 50401 并关闭连接，客户端可重新连接。

百炼云端通过 Bearer 授权连接实时模型，初始化时写入主题与材料目录并注册 `analyze_topic_materials(question)`。工具使用与 HTTP 相同的模型、快照和发布规则。上游 VAD 已结束回答时，迟到的取消回包按该轮已结束处理。离线模式复用同一研判引擎，音频为模拟 PCM，不需要云端凭据。[百炼客户端事件](https://help.aliyun.com/zh/model-studio/fun-audiochat-client-events)

## 错误码

| HTTP / 业务码 | 含义与客户端处理 |
| --- | --- |
| 404 / 40401 | 主题、有效材料、版本、请求或已发布答案不存在 |
| 409 / 40901 | 材料已被更新，刷新最新版本并核对后再保存 |
| 409 / 40902 | 相同研判或录音仍在处理，继续查询原请求 |
| 409 / 40904 | 分析期间材料集已变化，刷新材料并用新编号发起 |
| 409 / 40906 | 同一请求编号的参数不同，核对编号与输入 |
| 413 / 41300 | 文件、解压内容、录音时长或完整分析上下文超限 |
| 415 / 41500 | 文件后缀不支持 |
| 422 / 42200 | 输入字段、语音附件绑定、纪要来源、录音内容或控制消息无效 |
| 422 / 42210 | 上传文件为零字节或材料清洗后没有正文 |
| 422 / 42211 | 有效材料数量超限或不足以分析 |
| 422 / 42214 | 材料损坏、伪装、加密或无法提取文字 |
| 429 / 42901 | 研判模型、语音转写或语音朗读服务限流，本次请求已结束 |
| 502 / 50201 | 模型输出 JSON 或结构无效，本次请求已结束 |
| 502 / 50202 | 语音转写上游失败，授权失败返回 503/50301，限流返回 429/42901 |
| 502 / 50203 | 朗读或实时语音上游失败，朗读限流返回 429/42901 |
| 503 / 50301 | 模型或语音配置、授权、连接或后台服务不可用 |
| 504 / 50401 | 请求租约过期或上游超时 |
| 500 / 50000 | 服务内部错误，使用 trace_id 排查 |

## TypeScript 契约

HTTP JSON 字段与 FastAPI 的 `/openapi.json` 对应。表单字段使用上方接口表。WebSocket 消息使用本节末尾的两个联合类型。

```ts
type Envelope<T> = { code: number; message: string; data: T; trace_id: string };

interface AskDecision {
  request_id: string;
  question_text: string;
  speech_job_id?: number | null;
}

interface Capabilities {
  llm: Capability;
  asr: Capability;
  tts: VoiceCapability;
  realtime_voice: VoiceCapability;
  limits: Limits;
}

interface Capability {
  mode: "mock" | "openai" | "cloud";
  provider: string;
  model: string;
  available: boolean;
  streaming: boolean;
}

interface Conflict {
  topic: string;
  summary: string;
  side_a: string;
  side_a_refs: Array<DecisionRef>;
  side_b: string;
  side_b_refs: Array<DecisionRef>;
}

interface DecisionAnswerOut {
  created_at: string;
  id: number;
  topic_id: number;
  speech_job_id: number | null;
  request_id: string;
  question_text: string;
  material_set_revision: number;
  material_snapshot_json: Array<Snapshot>;
  judgment_status: "sufficient" | "insufficient_evidence";
  result_json: DecisionResult;
  model_name: string;
  prompt_version: string;
}

interface DecisionProgress {
  request_id: string;
  status: "processing" | "succeeded" | "failed";
  stage: "preparing" | "calling_llm" | "verifying" | "succeeded" | "failed";
  answer_id: number | null;
  error_code: number | null;
  error_message: string | null;
}

interface DecisionRef {
  material_id: number;
  material_revision_id: number;
  char_start: number;
  char_end: number;
  quote: string;
  location?: string;
}

interface DecisionResult {
  core_facts: Array<Fact>;
  supporting_evidence: Array<Evidence>;
  conflicts: Array<Conflict>;
  missing_info_gaps: Array<string>;
  judgment: Judgment;
  next_actions: Array<NextAction>;
  unverified_warnings: Array<string>;
  speech_script: string;
}

interface Evidence {
  text: string;
  source_refs: Array<DecisionRef>;
}

interface Fact {
  text: string;
  source_refs: Array<DecisionRef>;
  label: "fact";
}

interface Judgment {
  summary: string;
  stance: string;
  label: "inference";
}

interface Limits {
  t1_max_chars: number;
  t3_max_context_chars: number;
  audio_formats: Array<string>;
  max_audio_duration_seconds: number;
  max_audio_upload_mb: number;
  max_doc_upload_mb: number;
}

interface MaterialCreate {
  source_format?: "paste" | "minutes";
  kind?: "minutes_snapshot" | "requirement" | "schedule" | "document" | "other";
  title?: string | null;
  text?: string | null;
  source_minutes_id?: number | null;
}

interface MaterialEdit {
  expected_version?: number | null;
  title?: string | null;
  kind?: "minutes_snapshot" | "requirement" | "schedule" | "document" | "other" | null;
  text?: string | null;
  sync_from_minutes?: boolean;
}

interface MaterialOut {
  created_at: string;
  updated_at: string;
  id: number;
  topic_id: number;
  title: string;
  kind: "minutes_snapshot" | "requirement" | "schedule" | "document" | "other";
  current_version: number;
  material_revision_id: number;
  source_filename: string | null;
  source_format: "paste" | "minutes" | "txt" | "md" | "docx" | "xlsx" | "pdf";
  char_count: number;
  source_minutes_id: number | null;
  source_minutes_revision: number | null;
  source_minutes_outdated: boolean;
  archived_at: string | null;
}

interface MaterialSegment {
  segment_index: number;
  char_start: number;
  char_end: number;
  text: string;
  location: string;
}

interface NextAction {
  text: string;
  label: "recommendation";
}

interface QuestionAudioOut {
  job_id: number;
  raw_text: string;
}

interface ReadAnswer {
  decision_answer_id: number;
  voice?: string | null;
  format?: "wav" | "mp3" | null;
}

interface RevisionOut {
  created_at: string;
  id: number;
  material_id: number;
  version: number;
  kind: "minutes_snapshot" | "requirement" | "schedule" | "document" | "other";
  title: string;
  source_filename: string | null;
  source_format: "paste" | "minutes" | "txt" | "md" | "docx" | "xlsx" | "pdf";
  normalized_text: string;
  content_hash: string;
  char_count: number;
  segments_json: Array<MaterialSegment>;
  source_minutes_revision: number | null;
  is_archived: boolean;
}

interface Snapshot {
  material_id: number;
  material_revision_id: number;
  version: number;
  title: string;
  kind: "minutes_snapshot" | "requirement" | "schedule" | "document" | "other";
}

interface TopicCreate {
  title: string;
  description?: string;
}

interface TopicEdit {
  title?: string | null;
  description?: string | null;
}

interface TopicOut {
  created_at: string;
  updated_at: string;
  id: number;
  title: string;
  description: string;
  material_set_revision: number;
  active_material_count: number;
  latest_analysis_at: string | null;
  deleted: boolean;
}

interface VoiceCapability {
  mode: "mock" | "cloud" | "disabled";
  provider: string;
  model: string;
  available: boolean;
  streaming: boolean;
  voice: string;
}

type TurnMode = "server_vad" | "smart_turn" | "manual";
type ClientVoiceEvent =
  | { type: "session.configure"; mode?: TurnMode; threshold?: number; silence_duration_ms?: number }
  | { type: "audio.append"; audio: string }
  | { type: "audio.commit" | "close" }
  | { type: "text"; text: string }
  | { type: "interrupt" | "playback"; played_ms?: number; played_text?: string; item_id?: string };

type ServerVoiceEvent =
  | { type: "session.ready" | "session.updated"; mode: TurnMode; threshold: number; silence_duration_ms: number; input_sample_rate: 16000; output_sample_rate: 24000 }
  | { type: "input_audio_buffer.speech_started" }
  | { type: "conversation.item.input_audio_transcription.completed"; transcript: string }
  | { type: "response.created"; response_id: string }
  | { type: "response.audio.delta" | "response.audio_transcript.delta"; response_id: string | null; item_id: string; delta: string }
  | { type: "response.done"; response_id: string; status: string }
  | { type: "interrupted"; played_ms: number; played_text: string }
  | { type: "tool_call_started"; call_id: string; request_id: string }
  | { type: "decision_answer_ready"; call_id: string; answer: DecisionAnswerOut }
  | { type: "error"; code: number; message: string; call_id?: string; request_id?: string };
```
