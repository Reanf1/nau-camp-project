# T2 接口说明 · 录音校对与项目跟进

T2 沿用 [T1 的会议和纪要接口](../stage1/stage1-api.md)。为便于核对前后端字段，本文也收录了两个阶段共用的请求和响应类型。材料分析和语音提问见 [T3 接口说明](../stage3/stage3-api.md)。

可以用[样例 05–09](../../../samples/README.md)按下面的顺序调用接口，并对照 [T2 测试记录](stage2-test-report.md)检查结果。

1. 上传录音并取得转写稿。用户听过录音、核对文字和会议信息后，再创建会议并生成纪要。
2. 请求事项归属建议。新增任务时提交用户看到的内容，更新任务时提交原任务编号和实际修改的字段。只有用户确认后，系统才会更新项目记录。
3. 打开项目详情查看最新状态，再从会议的「项目进度」查看当时的变更。原文或纪要有变化时，请区分仍有来源但内容已改的事项，以及已经找不到原事项的记录。

## HTTP 约定

下表路径均以 `/api/v1` 开头，健康检查的完整路径是 `/health`。JSON 成功包为 `{code: 0, message: "ok", data: T, trace_id: string}`，HTTP 200。错误包同形，含业务错误码和排查用的 `trace_id`。`X-Trace-Id` 可由调用端传入。录音播放与文件导出直接返回字节。日期为 `YYYY-MM-DD`，会议时间为业务当地的 `YYYY-MM-DDTHH:mm`，精确到分钟；created_at、updated_at、confirmed_at等记录时间统一返回带 `+00:00` 的 UTC ISO 8601。百炼分析模型的默认标识为 `deepseek-v4.1-flash-1017`。请求编号使用 `crypto.randomUUID()` 生成的小写 UUID，同一操作断网重发时复用原编号和原参数。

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
| GET /meetings/{meeting_id} | 无 | MeetingOut |
| PATCH /meetings/{meeting_id} | MeetingEdit | MeetingOut |
| DELETE /meetings/{meeting_id} | 无 | MeetingOut，同事务撤回该会议对项目的贡献 |
| POST /meetings/{meeting_id}/documents | DocumentCreate 或 multipart | DocumentOut，新生效版本 |
| POST /meetings/{meeting_id}/documents/upload | multipart，必填 file，可选 confirm_overwrite、expected_document_id、expected_revision_no | DocumentOut，新生效版本 |
| GET /meetings/{meeting_id}/document | 无 | DocumentOut，当前版本 |
| GET /meetings/{meeting_id}/documents/{document_id} | 无 | DocumentOut，含 is_deleted，会议已删仍可回查 |
| GET /meetings/{meeting_id}/audit-logs | 无 | AuditOut[] |
| POST /meetings/{meeting_id}/minutes:generate | Generate，可省略，可选查询参数 background | MinutesOut 或 BackgroundTaskOut |
| GET /meetings/{meeting_id}/minutes | 无 | MinutesOut |
| POST /meetings/{meeting_id}/minutes:dismiss-date-warnings | 无请求体 | MinutesOut，已清除当前提醒 |
| PATCH /minutes/{minutes_id} | MinutesEdit | MinutesOut |
| GET /minutes/{minutes_id}/export | format=docx、xlsx 或 md | 文件，文件名见 Content-Disposition |

建会必填 `title` 和会议时间。既可传 `meeting_date` 与 `meeting_hour`（HH:mm），也可只传 `meeting_datetime`。同时提供时以组合字段为准，编辑会议规则相同。`input_mode` 默认 `text`，JSON 用 `raw_text`，表单用 `file`。元数据预填和原文替换的表单同样用 `file`。支持 UTF-8（可带 BOM）的 .txt 和 .docx，Word 按正文顺序读取非空段落与表格行，单元格间用空格分隔。表单的 `participants` 为 JSON 字符串数组。原文超出文件上限、解压上限或清洗后字符上限均返回 41300。

编辑会议信息时，可随修改字段提交打开编辑页时的原值 `expected_title`、`expected_meeting_date`、`expected_meeting_hour`、`expected_participants`。服务端锁定会议后只校验已传且非 null 的原值。标题去除首尾空白，名单逐项去除首尾空白、去掉空项并按首次出现顺序去重后比较。空数组表示原名单为空。任一原值不符时整次编辑不生效，返回 409/40901「会议信息已更新，请核对最新内容后再保存」，`data.meeting` 为当前完整的 `MeetingOut`。只修改标题和只修改名单的两个窗口分别提交各自字段的原值，可独立保存。

文档预解析不写入会议或原文版本。后缀错误返回 415/41500，文件、解压大小或原文码点数超限返回 413/41300，空白文档返回 422/42210。TXT 含空字节或 PDF、ZIP 文件头以及 DOCX 缺少有效 Word 正文结构时返回 422/42200。编辑解析结果后使用 JSON 提交最终的 `raw_text`。

提取元数据和生成纪要回填空白参会名单时，对话稿只采用明确的参会名单和行首真实姓名，排除行内转述和本场请假或缺席人员。抬头括号中明确标注请假或缺席的姓名不计入出席名单，即使代读邮件带有该姓名的行首署名。往次会议的缺席记录不影响本场，同时在正常出席名单和本场行首署名中出现的人员予以保留。用户已填写的名单保持不变。只有匿名发言标签且没有名单时返回空数组。纯叙述稿可根据明确出席本次会议的语句提取姓名。

建会前转写的录音存放于 `storage/audio/drafts/{job_id}.{ext}`，任务的 `meeting_id` 为 null。可直接查询任务、按 Range 回听和按任务编号重试转写。建会时在 JSON 中提交 `raw_text` 与 `speech_job_id`，可同时提供 `speaker_map` 和从零开始的 `uncertain_segments`。一次事务内将待校对的草稿绑定至新会议、保存第一版原文及存疑段落，并将任务标记为 confirmed、设置 confirmed_document_id。重复认领或任务未就绪返回 409/40903，可查询会议列表或任务状态核对结果。

已有会议通过 `POST /meetings/{mid}/documents` 提交同样的录音校对字段和最终原文。若已有保存的纪要，须在用户确认后传 `confirm_overwrite: true`，否则返回 409/40908，草稿仍可继续编辑。保存成功后，录音归属、确认状态、新原文版本与纪要的 `needs_regenerate` 在同一事务内更新，历史出处仍可回查。

兼容的录音会议壳请求示例为 `{"title":"周例会","meeting_date":"2026-12-03","meeting_hour":"09:00","input_mode":"audio"}`。可选 `project_id` 创建候选关联。按项目筛选时默认仅含已确认会议，传 `include_candidates=true` 可显示候选关系。全局列表默认返回所有有效项目关联，显式传 `false` 会隐藏结果内的候选关联。会议壳的 `has_active_document` 为 false，此时查当前原文返回 40401。

替换原文（JSON、multipart 和上传入口）、确认已绑定会议的录音及生成纪要均可传 `expected_document_id` 和 `expected_revision_no`。两个字段可分别省略或传 null，跳过对应校验。服务端锁定会议后核对版本，即使明确同意覆盖也会校验。

- 生效原文 ID 不一致时返回 409/40901 和 `data.document_id`（没有生效原文时为 null）。
- 纪要版本不一致时返回 409/40901 和 `data.revision_no`。读取纪要、替换原文、确认录音和生成纪要采用相同的保存版本。生成租约过期时，有旧稿则显示 `saved` 并沿用原修订号，无旧稿则显示 `failed`、版本记为 0。租约仍有效时显示 `generating`，相关写入返回 409/40902。即使原文未变，其他窗口保存摘要后也须按最新版本重新确认。
- 同步、后台生成、复用及 `scope` 为 `all`、`summary`、`items` 的重生成均在占用生成租约和创建任务前校验，冲突时不入队。

编辑纪要可省略未修改字段。校验版本和出处后，若摘要、出处、条目及确认状态均无实际变化，直接返回当前纪要，保留原版本和摘要更新提示，不新增审计记录，也不会使已导入的材料提示同步。显式传 null 时，`summary`、`content` 返回 422/42210，`summary_source_refs`、`source_refs` 返回 422/42212，`item_type`、`owner_status`、`due_date_status`、`status` 返回 422/42200。

编辑条目时，只要请求中包含 `due_time_display`，就忽略同传的 `due_date`、`due_date_raw`、`due_date_status`。展示值未变时保留原日期、相对时间原话和状态。展示值改变时按会议日期重新解析，传 null 或空白可清空期限。

显式传 `confirm: true` 会将待确认议题转为结论，标记为 `manual_confirmed`，置信度设为 100，清除复核提示和该条改期提醒。有出处时核验状态为 `verified`，无出处时为 `manual`。即使条目已经人工编辑，补齐上述状态或关闭提醒仍会递增版本并记录审计。状态已完整、没有该条提醒且字段未变时，重复确认不产生新版本或审计。

[T1 接口说明](../stage1/stage1-api.md)介绍了如何保存纪要、单独重新生成摘要或事项，以及如何定位原文。

全量生成和仅重生成摘要时，「本次会议主要讨论」概括实际议题、变化或结论。模型只返回会名和时间时，从已核实事项提炼概述并保留出处。仅重生成摘要时以当前保存的卡片为准。

会议列表与详情的 `has_minutes` 在已有保存纪要或正在生成时为 true。首次建会且未发起生成时为 false，此时可直接展示生成入口。

修改会议标题、日期或时间时，若已保存纪要的系统抬头随之改变，服务端同步递增 `revision_no` 并记录审计。旧版本保存返回 409/40901，自写摘要未发生变化时保留原版本。

修改会议日期后，`MinutesOut.date_change_warnings` 返回需核对的相对期限。每条含行动项编号、正文、原时间表达式、卡片上保存的截止时间和按新会议日期计算的建议时间。同一周内改期时，按星期推算的建议时间可能与原值一致。绝对日期和未明确的期限跳过。卡片继续显示原截止时间。实质修改、明确确认或删除条目会消除该条提醒。仅传编号、传 confirm=false 或原样回传字段时，保留确认状态、人工编辑标记和提醒。仅重生成摘要（scope=summary）保留未处理的提醒。请求也接受 regenerate_scope 作为 scope 的别名，两者只传其一。成功重生成全部或事项（scope=all 或 items），或调用清除接口后，清除全部提醒。

### 后台任务与长会议

| 方法与路径 | 请求 | 成功 data |
| --- | --- | --- |
| GET /background-tasks | 可选 limit，正整数，默认 30 | BackgroundTasksOut，含 active_count 与 tasks |
| GET /background-tasks/{task_id} | 无 | BackgroundTaskDetail，含进度及结果 |

转写草稿、上传会议录音、重试转写、生成纪要和识别归属建议五个接口均支持查询参数 `background=true`。省略或传 false 时按原接口同步返回。异步请求先校验输入、配置、业务门禁和租约，再返回 HTTP 200 的 `BackgroundTaskOut`。无效文件和业务冲突立即返回对应错误。同一会议只允许一个归属识别请求执行，同步和后台请求共享占位，重复发起返回 409/40902。已有可复用结果时任务可直接为 succeeded。

用后台任务的 `id` 查询进度，用 `speech_job_id` 回听、重试和提交录音校对。列表先返回全部 queued/running 任务，再按 ID 倒序补入最近结束的任务至 limit。活跃数超过 limit 时仍全部返回。轮询详情至 succeeded 或 failed。成功的 `result` 按 task_type 分别为 SpeechOut、MinutesOut 或 AllocationsOut，失败时读取 error_message。转写成功后仍需人工校对，归属建议仍需用户确认。

后台由单个服务进程中的两个工作线程执行。启动时将上次遗留的 queued/running 标为 failed，记录「服务已重启，任务已中断，请重新发起」并释放对应业务租约。录音使用原 speech_job_id 重试，其余任务在原业务入口重新发起。纪要按段更新 progress_current 与 progress_total。默认每段最多 90 秒，整次分段调用最多 600 秒，最后一段也受剩余总预算约束。

### 上传录音与校对转写稿

| 方法与路径 | 请求 | 成功 data / 结果 |
| --- | --- | --- |
| POST /speech/transcribe | multipart，file、request_id，可选 duration_seconds，可选查询参数 background | BackgroundTaskOut 或 SpeechOut，建会前转写的草稿 |
| POST /meetings/{meeting_id}/audio | multipart，file、request_id，可选 duration_seconds，可选查询参数 background | BackgroundTaskOut 或 SpeechOut，返回转写初稿 |
| GET /meetings/{meeting_id}/audio/jobs | 无 | SpeechOut[]，最新在前 |
| GET /speech/jobs/{job_id} | 无 | SpeechOut |
| GET /speech/jobs/{job_id}/audio | 可选 Range 请求头 | 音频字节，完整 200，范围 206，Range 格式错误 400，范围越界 416 |
| POST /speech/jobs/{job_id}:transcribe | 无请求体，可选查询参数 background | BackgroundTaskOut 或 SpeechOut，重试失败或租约过期的任务 |
| POST /meetings/{meeting_id}/audio/{job_id}:confirm | SpeechConfirm | DocumentOut，新生效版本 |
| POST /speech/jobs/{job_id}:confirm | SpeechConfirm，限已关联会议的录音 | DocumentOut，同上 |

默认限制为 100 MiB、3600 秒，整次录音转写默认最多等待 600 秒，界面读取 capabilities 的实际值。允许 mp3、wav、m4a、ogg、flac、aac、webm。上传端能取得时长时传秒数，可包含小数。服务端核对七种格式的容器文件头，对 WAV 还校验帧数、实际数据及采样率并计算时长。损坏或伪装的录音在转写前返回 422/42200。服务端在保存音频前检查转写配置，缺少配置返回 503/50301。音频已保存后的上游授权失败返回 503/50301，限流返回 429/42901，这些错误带 `data.job_id` 可用于重试。播放时使用返回的 MIME 类型和 `Content-Range`。同编号、同会议、同文件名及内容重发可查询同一任务。

任务从 `uploaded` 进入 `transcribing`，成功进入 `pending_review`，失败进入 `failed`。轮次按毫秒给出起止时间，不能取得的时间或说话人为 null。声学 ID 0 对应“说话人 1”，相邻同人的句子合并成一个轮次。双声道等导致分离失败时自动关闭分离重试一次，共用原超时预算。同步百炼模型使用带 format 的请求，openai_compatible 使用 audio/transcriptions。默认 mock 可离线测试，云端模型默认为 qwen-audio-3.1-asr-flash-filetrans。[百炼临时上传](https://help.aliyun.com/zh/model-studio/get-temporary-file-url) · [录音转写协议](https://help.aliyun.com/zh/model-studio/qwen-audio-asr-filetrans-http-api)

确认示例为 `{"final_text":"说话人 1：我负责整理报名名单。\n说话人 2：收到。","speaker_map":{"说话人 1":"王悦"},"uncertain_segments":[0],"confirm_overwrite":false}`。姓名仅替换发言行开头的署名。段号从 0 开始，按最终校对稿经说话人替换、T1 分段后的顺序编号。同人相连的发言可能合为一段。校对成功后任务为 `confirmed`，重新确认会生成新文档版本，原转写初稿仍可查询。仅最新录音可以确认；已有保存纪要或基准原文已变化时需明确覆盖。转写失败也可填写人工逐字稿走同一确认接口。会议缺少原文或最新录音尚待确认时，连复用已生成纪要的请求也返回 40905。引用存疑段落的生成条目含 `review_hint="转写存疑·建议复核"`。

### 项目、任务与结论

| 方法与路径 | 请求 | 成功 data |
| --- | --- | --- |
| POST /projects | ProjectCreate | ProjectOut |
| GET /projects | 无 | ProjectOut[]，仅有效项目 |
| GET /projects/{project_id} | 无 | ProjectDetail，含创建、更新时间和关联会议 |
| PATCH /projects/{project_id} | ProjectEdit | ProjectOut |
| DELETE /projects/{project_id} | 无 | ProjectOut，deleted 为 true |
| GET /projects/{project_id}/tasks | 无 | TaskOut[] |
| POST /projects/{project_id}/tasks | TaskPayload，必填 title | TaskOut |
| PATCH /projects/{project_id}/tasks/{task_id} | TaskEdit，至少一个修改字段 | TaskOut |
| DELETE /projects/{project_id}/tasks/{task_id} | 无 | TaskOut，deleted 为 true |
| GET /tasks/{task_id}/history | 无 | EventOut[]，含已撤回步骤 |
| GET /projects/{project_id}/conclusions | 无 | ConclusionOut[] |
| POST /projects/{project_id}/conclusions | ConclusionPayload，必填 content | ConclusionOut |
| PATCH /projects/{project_id}/conclusions/{conclusion_id} | ConclusionEdit，至少一个修改字段 | ConclusionOut |
| DELETE /projects/{project_id}/conclusions/{conclusion_id} | 无 | ConclusionOut，deleted 为 true |
| GET /conclusions/{conclusion_id}/history | 无 | EventOut[]，含已撤回步骤 |
| POST /projects/{project_id}/meetings | LinkMeeting，即 {"meeting_id": 7} | ProjectDetail，重复关联只产生一条 add_meeting |
| DELETE /projects/{project_id}/meetings/{meeting_id} | 无 | ProjectDetail，历史产生 remove_meeting |
| POST /projects/{project_id}/stale-items:resolve | StaleResolution | ProjectDetail，含处置后的提醒及关联状态 |
| GET /projects/{project_id}/history | 无 | EventOut[]，项目全部有效历史，最新在前 |

项目详情中的会议按日期、分钟、会议 ID 正序排列。正式关联为 confirmed；旧客户端显式提供的候选关系为 candidate，前端可据此区分。needs_resync 提示会议原文或来源纪要已更新、原归属已失效，需检查事项归属。

项目任务和结论的 PATCH 均可附带列表中的 revision_no 作为 expected_revision。版本过期返回 409/40901，刷新后可核对并重提。省略时仍按原行为更新。

清单仅返回有效条目。任务按进行中、已完成、未开始、已取消排序，同状态按条目 ID 正序。任务编号为 T-001 等，结论编号为 C-001 等。业务结论使用 content 和可选 note。更新可选文本字段时，省略表示保留，传 null 表示清空。仅传 owner 或 due_date 时会推导相应明确程度；明确程度为 explicit 时须有具体值。各清单提供最近来源会议的编号、标题和删除标记，纯手工条目可无会议。

条目的最新有效贡献来自会议时，`last_source_minutes_item_id` 指向该会议的来源事项，`last_source_refs` 给出可高亮的原文引文，每条含所属文档的 `meeting_id`。撤回贡献后按剩余有效历史重算。最新贡献来自项目内人工修改、无会议来源或来源会议已删除时，这两个字段分别返回 `null` 和 `[]`。人工修改后仍可用 `last_source_meeting_id` 查看最近参与的会议。

已归属的正式事项通过纪要编辑退回 `unconfirmed`、改为 `question` 或在正式行动项与结论之间切换时，原归属转为 `superseded`，卡片不再显示项目关联。台账中的原贡献进入 `stale_items` 等待逐条复核，用户可保留或撤回。条目再次转正后可重新归属，保留旧贡献不会自动恢复卡片关联。此时请求归属建议仅返回本次建议，未处置的失源记录仍可保留或撤回。类型切换后确认新类型的归属或暂不归属，不会撤回不同类型的旧贡献。

项目详情与会议归属分别在 `stale_items` 列出本项目或本会议中已失去现行纪要来源的有效条目。改稿重新生成前已写入的贡献继续有效，提醒按项目、来源会议与目标条目汇总。`action_kind` 标明旧事项曾新建或推进该目标。`event_ids` 是整组有效贡献的事件编号，`id` 只标识组首。向处置接口传 entity_type、entity_id、source_meeting_id、decision，并将页面所见的完整 `event_ids` 作为 `expected_event_ids` 回传。服务端在项目写锁内核对整组编号，顺序不限。缺失、为空、重复、组内增减或替换均返回 409/40903，请刷新后重新核对。keep 确认保留这些旧贡献，withdraw 仅撤回该组旧贡献，按其余有效会议和手工历史重建目标，无剩余贡献时软删除。重复处置或来源已变化时返回 409/40903。两种操作均写入项目人工操作历史（keep_stale_item、withdraw_stale_item），可查来源与快照。已处理的提示消失。当该会议在项目中所有失源提醒及仍待确认的新版事项均已处理，且纪要与原文一致时，needs_resync 恢复为 false。

### 在会议内确认归属

| 方法与路径 | 请求 | 成功 data |
| --- | --- | --- |
| GET /meetings/{meeting_id}/allocations | 无 | AllocationsOut，当前归属与已生效条目，未确认行可含建议 |
| POST /meetings/{meeting_id}/allocations:suggest | 可选查询参数 background | BackgroundTaskOut 或 AllocationsOut，本次建议及原有生效条目 |
| POST /meetings/{meeting_id}/allocations:confirm | AllocationConfirm | AllocationsOut，已提交的台账结果 |

已有匹配项目时优先推荐该项目。即使项目库为空，也只有原文明示了有名称和清晰工作边界的独立项目或专项工作，才建议按原文名称新建。不同的新项目各用一个 draft_key，同一项目的结论和行动项共用同一键和全称。闲聊、单次通知和归属不明确的事项留空。

模型输入包括本场会议的生效原文全文、正式行动项和结论及其引文，以及所有有效项目的有效任务和结论。服务端逐组在事项内容、引文和本场生效原文中查证建议的项目全称。全称只在开场出现、后续用简称时也可通过。仅在会议标题出现或完全缺少依据的名称会清空，该组事项显示为暂不归属。建议可以选择已有项目、以 draft_key 分组的新项目，或暂不归属。建议接口只保存推荐，台账在用户确认后写入。行动项可用 create_task 或 update_task；结论可用 create_conclusion、update_conclusion，也可用 update_task 推进已有任务。模型建议更新时须给出对应目标 ID 和有依据的修改字段，新建时省略目标 ID。项目与目标不匹配会导致整批回滚。

人工确认 `update_task` 或 `update_conclusion` 须传对应的目标 ID。动作字段使用 `target_action`，也接受别名 `write_mode`，两者只传其一。可选传入该行的 `expected_target_revision`，取自目标任务或结论的 `revision_no`。取得项目写锁后统一核对，任一行不符返回 409/40901 并撤销整批操作。省略或传 null 则跳过对应校验。同一请求编号和请求体优先重放成功结果。`progress_note` 与 `note` 均可省略。本场会议仅再次确认同一条目时，可传空的 `task_payload: {}` 或 `conclusion_payload: {}`，也可省略该载荷。条目保留其业务字段，修订号递增，历史记录本场事项、引文及变更前后快照。

选择 `create_task` 时，建议显式提交页面显示的 title、owner、owner_status、due_date、due_date_raw、due_date_status、due_time_display 和 status，以及用户填写的 description、progress_note。选择 `create_conclusion` 时提交 content 和填写的 note。转正后重新选择新建，即使旧贡献已保留或尚未处置，默认字段仍来自当前纪要卡片。同一目标复用编号及原贡献的先后顺序，其他会议或手工的后续修改继续生效。选择更新时仅传实际修改的字段。

归属行的 `needs_resync` 表示该行已确认后，来源事项的内容、负责人、期限、状态或出处有变动，须重新核对。单改摘要、抬头或确认分数不会令其他事项待同步。只提交部分行不会确认其他尚未复核的变更。

每行的 status 和 allocation_status 均表示归属状态，item_status 是 T1 原卡片状态。owner、owner_status、due_date、due_date_raw、due_date_status、due_time_display 和 content 同样来自本场会议。主动请求 suggest 时，suggestion 给出本轮推荐。GET 对已确认行返回 suggestion=null。suggest 响应的顶层 project_id、draft_key、target_action、target_*_id、proposed_payload 显示推荐值，GET 对已确认行显示当前选择。applied_project_id、applied_task_id、applied_conclusion_id 和 applied_payload 始终描述已确认目标及其当前字段。建议尚未确认时这些字段可为 null。

确认时可只提交本次编辑或需确认的行，带上列表返回的两个版本。用户主动点击「确认归属」时，页面会将本页改动行及尚未确认过的默认「暂不归属」行一并提交，以记录人工确认时间。已确认且未改动的行不重复提交。

assign_existing 传 project_id，assign_new 传 draft_key；首次使用的 draft_key 还要在 new_projects 中给出项目名称。同组每条事项均传 assign_new 和同一 draft_key，new_projects 只声明该键一次。服务端在一个事务内创建一个项目并写入该组全部事项，同一会议再次使用该键仍定位到同一项目。新建、重命名及归属确认均在同一写事务中校验项目名，按去除首尾空白后的 Unicode casefold 比较。与有效项目重名或同批不同草稿键重名时整批返回 409/40905。项目删除后释放名称和草稿键，使用新请求编号与最新版本，可沿用原键及名称重新建项。要归入已有项目，请传 assign_existing 和对应 project_id。unassign 只传事项 ID 和 decision。每条事项只保留一份当前归属，失源的历史贡献另行复核。重复编辑同一新建条目沿用原 ID 和编号；取消、换项目或换目标时，先撤回原贡献并重建原条目，再写入新目标。项目与会议的既有关联仍可在项目详情管理。每次新的归属确认成功后，allocation_revision 加一，同事务更新 meeting.updated_at。会议详情与列表返回同一 UTC 修改时间。重放已成功请求或整批失败时均保留原时间。网络重试复用相同请求编号与内容，变更参数或版本须使用新编号。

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
| GET /meetings/{meeting_id}/project-progress | 可选 project_id | ProjectProgress |

linked_projects 仅含已确认、仍有效的项目，按项目 ID 正序，默认选中第一项。无关联时返回空数组、selected_project_id 为 null、空的两组进度；传入未关联的项目返回 42213。

before_meeting.prior_meetings 按会议时间正序列出更早的关联会议。tasks 和 conclusions 给出截至本次会议开始前的业务快照，每个 steps 均带来源会议信息和依据。current_meeting_changes 给出 project_created_in_meeting、meeting_linked 及本场会议的两类生效变化。action 表示新增或更新，target_code、target_title 为当时的条目编号和标题，source_item_type 可区分行动项和支撑任务更新的结论。before_snapshot、after_snapshot 只显示相应时间点可见的字段。

比较顺序为 (meeting_date, meeting_hour, meeting.id)。同一分钟内 ID 小者在前。服务端按此顺序重放会议明确修改的字段，过滤手工事件、已删除会议和已撤回贡献。此视图不受重新查看时间、项目页人工编辑、后来会议的完成状态影响。人工新增的条目仅在有会议对它产生贡献时才进入相应会议视图，显示该场会议有依据的字段。

项目历史按 created_at、事件 ID 逆序。`source_kind` 用于区分事件入口。会议确认归属产生的条目和关联事件为 `meeting`，项目详情内的手工编辑、关联或解除关联为 `manual`，从会议列表删除会议引发的级联撤回事件 `delete_meeting` 为 `system`。`meeting_id` 标识操作涉及的会议。所有事件给出目标、前后快照、来源会议时间和 source_refs，手工无引文时为空数组。项目页列出有效事件；单条任务及结论历史还保留已撤回的步骤，active=false。remove_meeting 与 delete_meeting 的 affected_items 包含每个条目的编号、标题、类型、处置和前后快照。deleted 表示该目标已软删除，reverted 表示按剩余贡献重建。单条发展历史也可查看该撤回步骤。

### 会议记录与项目台账的边界

T1 卡片的状态、负责人、期限、正文、引文、会议原文和摘要只记录该场会议。T2 更新仅写项目台账及历史。T1 导出读取会议自己的字段。project_sync 是可选的只读关联，显示有效任务的状态与进展，或有效结论的现值和说明。任务删除或项目删除后，关联提示为空。

删除项目会使归属失效，会议原始记录继续可查。解除会议关联只撤回该会议在这个项目中的贡献。删除会议则在一个事务内撤回它在所有相关项目中的贡献，按其余有效会议和手工变更重建台账。最后一场关联会议移除后，项目继续保留。出处按 `/meetings/{ref.meeting_id}/documents/{ref.document_id}` 查询，包括已删除会议的历史原文。引文为 Unicode 码点半开区间，可用 `Array.from(text).slice(start, end).join("")`。

### 数据库升级

启动时自动核对 001 至 006 的登记与校验和，再升级 SQLite 或 MySQL 8.0。升级保留已有会议、项目和条目编号。旧批次仅回填有记录的字段，历史上已保存到 T1 的卡片值继续作为会议记录。归属行的复核标记和失去来源的事件集合来自现有数据，无需手工加列。各版本职责见[数据库说明](../../../db/README.md)。

### 错误与重试

| HTTP / code | 前端处理 |
| --- | --- |
| 404 / 40401 | 资源已删除、尚无纪要或对应原文不存在。历史出处走指定版本的文档接口 |
| 409 / 40901 | 原文、纪要、归属目标或项目条目版本冲突，保留草稿并刷新 document_id 或 revision_no |
| 409 / 40902 | 有效生成或转写租约占用，稍后查询 |
| 409 / 40903 | 获取最新纪要与归属版本再提交；已直接入账的事项在归属页面修改 |
| 409 / 40905 | 生成纪要前须确认最新录音校对稿。新建、重命名项目或确认归属时表示项目重名，请更换名称或归入已有项目 |
| 409 / 40906 | 同一请求编号参数不同，新的操作使用新编号 |
| 409 / 40908 | 已有纪要或原文已更改，提示用户决定是否覆盖 |
| 413 / 41300 | 文件、时长、字符数或模型输入超过上限 |
| 415 / 41500 | 输入格式或文件后缀不支持 |
| 422 / 42200 | 重新检查字段、JSON、文件编码、音频容器或 Word 文档内容 |
| 422 / 42210 | 原文、摘要或条目为空 |
| 422 / 42212 | T1 手工出处校验失败 |
| 422 / 42213 | 段号、条目、候选目标或具体变更字段无效 |
| 429 / 42901 | 分析模型或语音转写限流，稍后重试 |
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
     | { meeting_date: string; meeting_hour: string; meeting_datetime?: string | null })
  & ({ input_mode?: "text"; raw_text: string; speech_job_id?: number | null;
       speaker_map?: Record<string, string>; uncertain_segments?: number[] } | { input_mode: "audio"; raw_text?: null })

interface MeetingEdit {
  expected_title?: string | null
  expected_meeting_date?: string | null
  expected_meeting_hour?: string | null
  expected_participants?: Array<string> | null
  meeting_datetime?: string | null
  title?: string
  meeting_date?: string
  meeting_hour?: string
  participants?: Array<string>
}

interface DocumentCreate {
  expected_document_id?: number | null
  expected_revision_no?: number | null
  raw_text: string
  confirm_overwrite?: boolean
  speech_job_id?: number | null
  speaker_map?: Record<string, string> | null
  uncertain_segments?: Array<number> | null
}

interface Generate {
  expected_document_id?: number | null
  expected_revision_no?: number | null
  mode?: "ensure" | "regenerate"
  scope?: "all" | "summary" | "items"
  confirm_overwrite?: boolean
  guidance?: string | null
}

interface ItemEdit {
  id?: number | null
  item_type?: "conclusion" | "question" | "action_item"
  content?: string
  owner?: string | null
  owner_status?: "explicit" | "tbd" | "unmentioned"
  due_date?: string | null
  due_date_raw?: string | null
  due_date_status?: "explicit" | "tbd" | "unmentioned"
  due_time_display?: string | null
  confirm?: boolean
  confirmation_source?: "manual_confirmed" | "unconfirmed" | null
  status?: string
  source_refs?: Array<Ref>
}

interface MinutesEdit {
  revision_no: number
  summary?: string
  summary_source_refs?: Array<Ref>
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
  expected_target_revision?: number | null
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

interface SpeechConfirm {
  expected_document_id?: number | null
  expected_revision_no?: number | null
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

interface VoiceCapability {
  mode: "mock" | "cloud" | "disabled"
  provider: string
  model: string
  available: boolean
  streaming: boolean
  voice: string
}

interface Capabilities {
  llm: Capability
  asr: Capability
  tts: VoiceCapability
  realtime_voice: VoiceCapability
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
  entity_type: "task" | "conclusion"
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

interface DateChangeWarning {
  item_id: number
  content: string
  due_date_raw: string
  current_due_display: string | null
  suggested_due_display: string
}

interface StaleProjectItem {
  id: number
  event_ids: Array<number>
  project_id: number
  project_name: string
  entity_type: "task" | "conclusion"
  entity_id: number
  code: string
  title: string
  source_meeting_id: number
  source_meeting_title: string
  action_kind: "created" | "updated"
}

interface StaleResolution {
  expected_event_ids?: Array<number>
  entity_type: "task" | "conclusion"
  entity_id: number
  source_meeting_id: number
  decision: "keep" | "withdraw"
}

interface TaskEdit {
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
  expected_revision?: number | null
}

interface ConclusionEdit {
  content?: string | null
  note?: string | null
  expected_revision?: number | null
}

interface BackgroundTaskOut {
  created_at: string
  updated_at: string
  id: number
  task_type: "speech_transcribe" | "minutes_generate" | "allocation_suggest"
  status: "queued" | "running" | "succeeded" | "failed"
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

interface BackgroundTasksOut {
  active_count: number
  tasks: Array<BackgroundTaskOut>
}

interface BackgroundTaskDetail {
  created_at: string
  updated_at: string
  id: number
  task_type: "speech_transcribe" | "minutes_generate" | "allocation_suggest"
  status: "queued" | "running" | "succeeded" | "failed"
  title: string
  meeting_id: number | null
  speech_job_id: number | null
  progress_current: number
  progress_total: number
  progress_text: string
  error_message: string | null
  started_at: string | null
  finished_at: string | null
  result: SpeechOut | MinutesOut | AllocationsOut | null
}

interface MeetingOut {
  has_minutes: boolean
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
  date_change_warnings: Array<DateChangeWarning>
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
  stale_items: Array<StaleProjectItem>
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
  proposed_payload: (TaskPayload | ConclusionPayload) & Record<string, unknown>
}

interface AllocationOut {
  needs_resync: boolean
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

interface AllocationsOut {
  stale_items: Array<StaleProjectItem>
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
  last_source_minutes_item_id: number | null
  last_source_refs: Array<ProjectRef>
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
  last_source_minutes_item_id: number | null
  last_source_refs: Array<ProjectRef>
}

// 新版业务快照保存全部业务字段。旧审批只能回填当时已保存的字段。
type TaskSnapshot = TaskPayload & Record<string, unknown> & { deleted?: boolean }
type ConclusionSnapshot = ConclusionPayload & Record<string, unknown> & { deleted?: boolean }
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
  action: "create_task" | "update_task" | "delete_task" | "create_conclusion" | "update_conclusion" | "delete_conclusion" | "add_meeting" | "remove_meeting" | "delete_meeting" | "keep_stale_item" | "withdraw_stale_item"
  source_kind: "meeting" | "manual" | "system"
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
