# 阶段一后端接口契约

> 本文档记录阶段一（T1）基础接口契约。阶段二与阶段三已在此基础上将会议时间扩展为分钟精度、支持 `.docx`/录音上传并新增项目台账与多源决策能力，现行完整契约与能力定义请以 [stage2-api.md](stage2-api.md) 与 [stage3-api.md](stage3-api.md) 为准。

前端 Axios 的 `baseURL` 为 `/api`，业务请求使用 `/v1/...`。健康检查使用绝对路径 `/health`。下表写出完整 HTTP 路径。运行服务的 `/openapi.json` 提供可供代码生成器读取的 JSON Schema，`/docs` 提供交互式接口说明。

## 请求和返回值

所有成功接口使用 HTTP 200。JSON 成功包示例为 `{"code":0,"message":"ok","data":{},"trace_id":"c7c20a2d02cd41dc8128b01573df104c"}`。`data` 的具体类型见下表。请求可传 `X-Trace-Id`，响应头和 JSON 包体返回同一编号。所有 ID、版本号和偏移都是整数。

| 方法和完整路径 | 请求参数 | 成功包中的 `data` 或下载内容 |
| --- | --- | --- |
| GET /health | 无 | `{"status":"ok","database":"ok"}` |
| GET /api/v1/time | 无 | `{"iso":"2026-11-30T10:05:12+08:00","date":"2026-11-30","time":"10:05:12","timestamp":1796004312,"timezone":"+08:00"}`；时区取服务器本地时区 |
| GET /api/v1/system/capabilities | 无 | 下文的 `Capabilities` |
| GET /api/v1/meetings | 可选查询串 `q=标题关键词`，按字面子串搜索 | `Meeting[]`，按会议 ID 倒序，过滤软删会议 |
| POST /api/v1/meetings | 必填 `title`、`meeting_date`、`meeting_hour`、`raw_text`，可选 `participants`。接受 JSON 或下文的 multipart 表单 | `Meeting`，同时保存原文版本 1 和分句 |
| POST /api/v1/meetings/extract-metadata | JSON `{"raw_text":"会议原文"}` 或 multipart 上传 UTF-8 的 `.txt` 文件，字段名为 `file` | `MetadataExtract`，用于建会前预填，可编辑 |
| GET /api/v1/meetings/{meeting_id} | 无 | `Meeting` |
| PATCH /api/v1/meetings/{meeting_id} | JSON 部分更新，可传 `title`、`meeting_date`、`meeting_hour`、`participants` | 更新后的完整 `Meeting`，同时写入 `update_meeting` 审计记录 |
| DELETE /api/v1/meetings/{meeting_id} | 无请求体。界面确认后调用 | `Meeting`，其中 `deleted=true` |
| POST /api/v1/meetings/{meeting_id}/documents | JSON `{"raw_text":"新原文","confirm_overwrite":true}`，或 multipart 表单。确认标记默认为 false | `Document`，含新的版本号 |
| GET /api/v1/meetings/{meeting_id}/document | 无 | 当前生效的 `Document` |
| GET /api/v1/meetings/{meeting_id}/documents/{document_id} | 无 | 指定版本的 `Document`。软删会议仍可回查，返回 `is_deleted=true` |
| GET /api/v1/meetings/{meeting_id}/audit-logs | 无 | 按审计 ID 倒序的 `Audit[]` |
| POST /api/v1/meetings/{meeting_id}/minutes:generate | 请求体可省略，默认 `{"mode":"ensure","scope":"all","confirm_overwrite":false}`。重新生成传 `mode="regenerate"` 和 `confirm_overwrite=true`，可指定 `scope`、`guidance` | `Minutes`。同步返回，前端应为该请求设置模型调用超时 |
| GET /api/v1/meetings/{meeting_id}/minutes | 无 | `Minutes`；从未发起生成时为 HTTP 404 / 40401 |
| PATCH /api/v1/minutes/{minutes_id} | 下文的部分更新 JSON，必填 `revision_no` | 更新后的完整 `Minutes` |
| GET /api/v1/minutes/{minutes_id}/export | 必填查询参数 `format=docx`、`xlsx` 或 `md` | 文件字节。下载头同时提供 UTF-8 推荐文件名与 ASCII 回退名，详见「三种导出格式」。出错时返回 JSON 错误包 |

### 从原文预填会议信息

`POST /api/v1/meetings/extract-metadata` 返回原文可支持的会议主题、日期、时刻和参会人，例如 `{"title":"分享会筹备","meeting_date":"2026-12-01","meeting_hour":"09:00","participants":["李航","王悦"]}`。缺失或无效的主题、日期、时刻返回 `null`，未识别到参会人返回 `[]`。（注：阶段一基线曾将时刻向下取整；自阶段二起现行服务保留原文精确到分钟的 `HH:mm`，详见 [stage2-api.md](stage2-api.md)。）名单按首次出现去重，过滤标题、角色标签、行内转述及明确请假缺席人员。

预填独立于会议和纪要的保存。空原文返回 `42210`，原文超限返回 `41300`。云端以低温度和 256 个输出 token 提取，DashScope 强制关闭思考，长原文只发送首尾片段。每次模型尝试均可通过 `trace_id` 查询 `metadata_extract` 调用日志。缺密钥返回 `50301`，格式修复一次仍无效返回 `50201`。

### 新建和编辑会议

新建 JSON 示例：

```json
{"title":"分享会筹备","meeting_date":"2026-12-01","meeting_hour":"09:00","raw_text":"陈晨：赵宁，你明天下午五点前确认一下。"}
```

| 字段 | 格式和语义 |
| --- | --- |
| `title` | 去首尾空白后 1–255 个字符 |
| `meeting_date` | 北京时间的日历日期，严格使用 `YYYY-MM-DD`，如 `2026-12-01` |
| `meeting_hour` | 阶段一基线为整点 `00:00` 至 `23:00`；现行服务自阶段二起支持精确到分钟 `00:00` 至 `23:59`（见 [stage2-api.md](stage2-api.md)） |
| `participants` | 可省略，默认 `[]`。数组元素是最长 128 字符的字符串。自动去首尾空白、过滤空串、按首次出现去重。清空传 `[]` |
| `raw_text` | JSON 模式的原文字符串。空串、纯空白或清洗后为空返回 `42210` |
| `file` | 上传模式的原文文件。字段名固定为 `file`，须为 UTF-8 或 UTF-8 BOM 的 `.txt` |

使用 `multipart/form-data` 新建时，主题、日期和时间（阶段一基线为整点，现行服务支持 `HH:mm` 分钟精度）均作为必填文本字段随 `file` 提交。`participants` 表单字段使用数组的 JSON 字符串，例如 `["王悦","陈晨"]`。替换原文只需 `raw_text` 或 `file`，有旧稿时还需 `confirm_overwrite=true`。文件与 `raw_text` 同时提交返回 `42200`。

会议 PATCH 示例为 `{"title":"分享会定稿","meeting_hour":"23:00","participants":["陈晨","李航"]}`。省略的字段保留原值，显式 `null` 返回 `42200`。有效生成租约期间返回 `40902`，已删除或不存在的会议返回 `40401`。修改主题、日期或时间后，已保存纪要中的系统格式摘要头两行同步更新（注：自阶段二现行规则起，若系统摘要抬头实际发生变化，服务端会同步递增 `revision_no` 并记录审计，自定义摘要未变时保留原版本，详见 [stage2-api.md](stage2-api.md)）。

新建和替换原文时只保存用户填写的参会人。生成成功且原列表为空时，后端才在同一事务回填模型识别的人名。前端收到生成结果后可重取会议详情刷新参会人。重新生成会使用编辑后的会议资料。

## 成功包数据类型

下面的 TypeScript 定义描述 JSON 的全部返回字段。时间戳字段均为带 UTC 偏移的 ISO 字符串，会议日期和标准截止日期为 `YYYY-MM-DD`。

```ts
type Kind = "conclusion" | "question" | "action_item"
type Presence = "explicit" | "tbd" | "unmentioned"
type Confirmation = "ai_confirmed" | "manual_confirmed" | "unconfirmed"
type Stamp = { created_at: string; updated_at: string }

type Service = {
  mode: "mock" | "openai" | "cloud"
  provider: string; model: string; available: boolean; streaming: boolean
}
type Capabilities = {
  llm: Service; asr: Service; tts: Service
  limits: {
    t1_max_chars: number; t3_max_context_chars: number
    max_audio_upload_mb: number; max_doc_upload_mb: number
  }
}
type MetadataExtract = {
  title: string | null; meeting_date: string | null; meeting_hour: string | null; participants: string[]
}
type Meeting = Stamp & {
  id: number; title: string; meeting_date: string; meeting_hour: string; participants: string[]
  model_name: string | null; allocation_revision: number; deleted: boolean
}
type Segment = {
  id: number; segment_index: number; char_start: number; char_end: number
  speaker: string | null; text: string; uncertain: boolean
}
type Document = {
  created_at: string
  id: number; meeting_id: number; version: number; is_active: boolean; is_deleted: boolean
  raw_text: string; normalized_text: string; content_hash: string
  char_count: number; estimated_tokens: number; segments: Segment[]
}
type Ref = {
  document_id: number; segment_index: number; char_start: number; char_end: number
  quote: string; match_level: "exact" | "normalized" | "fuzzy" | "manual"
  anchor_texts?: string[] | null
}
type Item = Stamp & {
  id: number; minutes_id: number; item_type: Kind; ordinal: number; content: string
  owner: string | null; owner_status: Presence; due_date: string | null
  due_date_raw: string | null; due_date_status: Presence; status: string
  due_time_display: string | null; confidence: number; confirmation_source: Confirmation
  source_refs: Ref[]; evidence_status: "verified" | "needs_review" | "manual"
  review_hint: string | null; is_manually_edited: boolean
}
type Minutes = Stamp & {
  id: number; meeting_id: number; document_id: number | null
  status: "pending" | "generating" | "saved" | "failed"
  needs_regenerate: boolean; summary_needs_regenerate: boolean; last_generation_error: string | null
  summary: string; summary_source_refs: Ref[]; revision_no: number
  model_name: string | null; prompt_version: string | null
  conclusions: Item[]; action_items: Item[]; pending_items: Item[]
}
type Audit = {
  id: number; biz_type: "meeting" | "minutes"; biz_id: number
  action: "update_meeting" | "delete" | "replace_document" | "regenerate_overwrite" | "regenerate_summary" | "regenerate_items" | "edit"
  before_json: Record<string, unknown> | null; after_json: Record<string, unknown> | null
  trace_id: string; created_at: string
}
```

当前、替换和历史原文接口的 `Document.created_at` 均为该原文版本的创建时间，使用带 UTC 偏移的 ISO 8601 字符串。

`segment_index` 从 0 起，`ordinal` 从 1 起。新录入的对话稿以一次连续发言为一段。同一人连说多句、连续多行重复署名或省略署名，都归入同一段；换人或遇到元信息标题时结束。“还有一个情况：”“注意：”等话语引导词沿用上一位发言人。超过四字的纯汉字冒号短语也按正文处理。英文姓名和 `Speaker 1` 等署名可开启新段。读到旧稿误存的引导词时，仅纠正展示和核对所用的说话人，原段号及引用坐标继续有效。诸如“第一场会议”“会议时间”“地点”“背景”的标题行作为完整段落保留，`speaker=null`。无说话人的普通记录按行、句拆分。

引用固定到 `document_id`。`segment_index` 用来找到发言段，`Ref.char_start` 和 `Ref.char_end` 才是具体引文的位置。用 `Array.from(doc.normalized_text).slice(ref.char_start, ref.char_end).join("")` 可还原 `ref.quote`，包括含换行、表情或生僻字的情况。前端应高亮这个半开区间。同一发言段可有多处不同引用。历史原文版本保留原有段号和坐标，新分段规则在创建新原文版本时生效。

摘要的 `summary_source_refs` 和每条结论、行动项、待确认事项的 `source_refs` 均在各自的列表内按 `(document_id, segment_index)` 合并。每个列表对同一发言段只返回一条出处，区间取最小起点和最大终点，`quote` 从该条出处的 `document_id` 所指版本重切，包含中间文字。不同条目可分别引用同一段。生成时先用各个原始片段核对事实，再合并展示区间。读取旧稿时也应用此规则，PATCH 会先逐条验证提交的坐标与引文，再保存合并结果。

同一出处支持多条摘要子句时，`anchor_texts` 按展示顺序列出各子句，每条都是当前 `summary` 的精确子串。选择右侧原文出处时，左栏可将这些子句标成暖黄色。选择左栏子句时，可通过包含该子句的出处定位右侧原文。旧数据和人工出处可省略 `anchor_texts` 或返回 `null`。PATCH 会过滤空白、重复及已不在摘要中的锚点。

### 生成范围与提醒标记

`Generate.scope` 取 `all`、`summary` 或 `items`，默认 `all`。`ensure` 搭配分项范围返回 HTTP 422 / `42200`。尚无已保存纪要时，分项重新生成返回 HTTP 409 / `40908`。每次成功重新生成都会递增 `revision_no`，并记录覆盖前后的审计快照。

| 范围 | 使用的资料和更新内容 | 成功后的标记 | 审计动作 |
| --- | --- | --- | --- |
| `all` | 从生效原文生成摘要和全部事项，替换旧卡片，更新纪要的 `document_id` 和分配版本号 | 两个标记均为 `false` | `regenerate_overwrite` |
| `summary` | 用生效原文和全部当前卡片生成摘要及出处。保留卡片 ID、排序、人工确认、分配版本及事项绑定的 `document_id` | 保留 `needs_regenerate`，清除 `summary_needs_regenerate` | `regenerate_summary` |
| `items` | 从生效原文重新提取结论、行动项、待确认事项。替换旧卡片，更新 `document_id` 并递增分配版本号。保留原摘要和摘要出处 | 清除 `needs_regenerate`，设置 `summary_needs_regenerate=true` | `regenerate_items` |

摘要与事项可以绑定不同版本的原文。展示、编辑摘要出处时按每条引用的 `document_id` 打开对应原文。人工新增事项若缺乏逐字依据，摘要中仍可展示保存的内容，出处留空。人工改派或修改期限后，旧原话只能支撑仍能定位的任务文字，摘要高亮仅覆盖有依据的部分。

### 重新生成时补充关注点

`Generate.guidance` 可传字符串或 `null`。服务先去首尾空白，纯空白等同省略，去空白后最多 1000 个字符，超限返回 HTTP 422 / `42200`。重新生成请求示例如下。

```json
{"mode":"regenerate","scope":"summary","confirm_overwrite":true,"guidance":"突出海报和报名表的分工。"}
```

服务在实际调用模型时将关注点放入每个分段的 `user_guidance`。它只调整提炼侧重点与任务拆分粒度，摘要分项采用当前卡片中的人名、期限和确认状态，引文须在生效原文中定位。`ensure` 命中已保存稿件时返回该稿。mock 模式接受相同参数，按固定规则提取。

### 纪要展示与分组

- `summary` 是可直接展示和编辑的多行字符串。`minutes-v3.8` 按四栏提炼讨论议题、已拍板决定、行动分工及未决事项与风险。生成时要求逐件记录明确完工或签收的交付物，会上已答复的解释性提问从待确认事项中排除。
- 栏目计数取自生成时的卡片列表。全量生成的核心结论只展示已确定结论的正文与出处，核心结论和行动待办各展示至多四条。跨窗归并生效时，优先展示取代旧方案的最终决定，并用保留下来的事项生成讨论概述。其余摘要子句按引文核对数字、年份和否定对象，再绑定高亮位置。
- `conclusions` 和 `action_items` 分别放已确认的结论和行动项。`confidence` 为 0–100 整数，原文核对通过且分数至少为 85 的结论、行动项标记 `ai_confirmed`。`manual_confirmed` 表示人工确认。
- 疑似结论降为议题时，`content` 用第三人称概括未决事务并保留待确认状态，逐字原话保存在 `source_refs`。
- 生成时，同一未决议题的近义表述在引文区间重叠或所引段落集合相同时合并，保留首条表述及各处原文依据。同段内的独立议题分别保留。
- `pending_items` 是完整的待确认列表，其中 `confirmation_source` 均为 `unconfirmed`。保留 `item_type` 以区分结论、议题和行动项。后端先排有 `review_hint` 的条目，再按置信度、`ordinal` 升序排列。待定提议、引文核对失败、声称的负责人缺乏依据时，置信度最高 75，`evidence_status="needs_review"`。低于 85 分、近似原文匹配或行动项缺负责人／期限会带 `review_hint="建议优先检查"`。提示和确认状态是独立字段。
- 截止时间优先显示 `due_time_display`。缺少显示值时，`due_date_status="tbd"` 表示「待确认」，`unmentioned` 表示「未提及」。日期以会议当日为基准，星期从周一算起，按天或周给出的明确期限可跨月、跨年换算。会议在 `2026-12-01` 时，“周四晚上八点前”显示 `2026-12-03 20:00`，“两周后”显示 `2026-12-15`。工作日期限和“尽快”保留原话待核。`due_date` 是可解析的日期，`due_date_raw` 保留原表达。
- 新行动项 `status` 默认为 `open`。行动项的 `owner` 类型仍为 `string | null`。一人负责时返回单个人名，多人共同执行时逐人核对原文，以中文顿号分隔并按首次列出顺序去重，例如 `{"owner":"李航、赵宁","owner_status":"explicit"}`。一人准备材料、同时与另一人一起测试，可以属于同一项分工。核对以模型提交的负责人列表为准。遇到第二人称指派或简短承接，可补入前三段内有依据的发言作为出处。仅被联系、接收资料或出现在参会名单中的人不构成分工证据。
- 若模型多报负责人，条目进入 `pending_items`，其 `evidence_status` 为 `needs_review`。有依据的执行人保留在 `owner` 中；所报人名均未核实则返回 `owner=null`、`owner_status="tbd"`。原文未提及时为 `unmentioned`。模型的负责人字段最多容纳 255 个字符。服务能力中的 `available` 表示配置满足相应模式的条件。

只编辑、新增、删除或确认卡片时，`PATCH` 保留摘要正文和出处，设置 `summary_needs_regenerate=true`，提示用户可重新生成摘要。显式提交 `summary` 会清除此标记，包括同一次提交同时修改卡片的情况。单独提交 `summary_source_refs` 只更新出处。修改会议主题、日期或时间仍会同步系统摘要头两行。

下例是生成时保存的摘要，条数反映该次生成所用的卡片。

```text
会议主题：分享会筹备
会议时间：2026-12-01 09:00
本次会议主要讨论：团队讨论了分享会的场地和宣传安排。
核心结论（共 1 项）：优先申请报告厅。
行动待办（共 2 项，另有 1 项待确认）：赵宁确认场地，王悦准备海报初稿。
其他重要信息：茶歇安排下次讨论。
```

跨轮次行动项的 `source_refs` 可同时包含自荐和拍板两处原话。模型只引用拍板句时，后端最多向前检查六个段号，在能核实自荐人、任务对象和随后拍板时补入原句。只引用自荐时，后端也会在之后三个发言段内核实其他人的明确同意，并补入拍板原句。自荐后的前置条件和交付限制按具体任务核对，紧随相关自荐或拍板的交付期限可作为该任务的期限。姓名相符但任务不同，或提议明确待定时，保留为待确认。没有自荐时，引用中的“你把……”“请你先……”可指向紧邻的上一位发言人。中间的标题可跳过，换人、询问、改派及暂缓均需单独核对。自荐后的“好，我发你”“行，麻烦你了”等紧邻短答可作为拍板出处。指名拍板支持“没问题，赵宁你……”的口语写法。拍板句和紧随其后的同一任务要求可共同支撑行动项。多句发言按当前任务对应的拍板句核实，原话中对任务本身的暂缓或否决仍进入待确认。若行动项正文写明了负责人，后端核实原文后补入负责人栏，缺乏依据时返回 `owner=null`、`owner_status="tbd"`。逐字稿中的“12月11日”可用会议当年补全，裸星期默认取当天或下一个该星期几，明确写“本周”或“这周”则固定在会议当周。例如在周五 `2026-12-11` 开会，“周二中午十二点前”对应 `2026-12-15 12:00`，“本周二中午十二点前”对应 `2026-12-08 12:00`。任务前置的独立时间子句也可支撑截止时间。例如会议日期为 `2026-12-01` 时，“这周五下午三点，还是这里。到时主要看场地……”对应 `due_date="2026-12-04"`、`due_time_display="2026-12-04 15:00"`、`due_date_status="explicit"`。同段多项分工分别核对各自的期限。

## PATCH 提交格式

```json
{
  "revision_no": 3,
  "summary": "预算留待下次确认。",
  "summary_source_refs": [
    {"document_id": 12, "segment_index": 0, "char_start": 0, "char_end": 4, "quote": "预算待定", "match_level": "manual"}
  ],
  "items": [
    {"id": 41, "owner": null, "due_time_display": "2026-12-03 20:00"},
    {"id": 43, "confirm": true},
    {"item_type": "question", "content": "确认预算上限"}
  ],
  "delete_item_ids": [42]
}
```

仅 `revision_no` 必填，须使用上次读取的版本。其余顶层字段为 `summary`、`summary_source_refs`、`items` 和 `delete_item_ids`。条目可写入 `item_type`、`content`、`owner`、`due_time_display`、`status`、`source_refs`、`confirm` 或 `confirmation_source`。兼容旧请求字段 `owner_status`、`due_date`、`due_date_raw`、`due_date_status`。省略字段保留原值。

| 操作 | 请求及返回规则 |
| --- | --- |
| 一键确认 | `{"id":43,"confirm":true}` 或 `{"id":43,"confirmation_source":"manual_confirmed"}`。已标记「AI确认」的条目也可直接提交，确认后保留原分组并返回 `confirmation_source="manual_confirmed"`。待确认议题和结论移到 `conclusions`，待确认行动项移到 `action_items`。保留 ID，置信度设为 100，`review_hint=null`。有出处时 `evidence_status="verified"`，无出处时为 `"manual"` |
| 新增或编辑 | 新增省略 `id`，必填类型及非空内容。手工新增结论和行动项默认 `manual_confirmed`、100 分。新增时可传 `confirmation_source="unconfirmed"`，例如 `{"item_type":"action_item","content":"检查报名页面","confirmation_source":"unconfirmed"}`。该项以 100 分进入 `pending_items`，有出处时为 `verified`，无出处时为 `manual`。显式 `confirm: true` 优先。手工新增议题进入 `pending_items`。编辑已有正式条目标记人工确认，编辑待确认条目后可继续核对或显式确认 |
| 编辑截止时间 | `{"id":41,"due_time_display":"2026-12-03 20:00"}`。去首尾空白后保存输入为显示值和原话，能换算则设置 `due_date` 与 `explicit`，无法解析则设为 `null` 与 `tbd`。显示字符串最长 128 字符，在同次请求中优先于旧日期字段 |
| 清空时间或负责人 | `due_time_display:null` 或空串清空展示值、日期、日期原话，并设 `due_date_status="unmentioned"`。`owner:null` 或空串清空负责人，并设 `owner_status="unmentioned"` |
| 修改出处或删除 | `source_refs` 和 `summary_source_refs` 使用 `Ref[]`，每个引用必须对应纪要绑定的文档和精确切片，清空传 `[]`。删除放入 `delete_item_ids`。同一请求内每个 ID 只能出现一次 |

整个 PATCH 在单个事务内保存。一键确认成功后，`revision_no` 递增 1，`audit_log` 的 `edit` 记录保存完整纪要的 `before_json` 和 `after_json`，可通过会议审计接口回查。使用响应中的新版本号和分组刷新工作台。

### 三种导出格式

导出读取服务器最近保存的纪要。推荐文件名为 `YYYY-MM-DD_会议主题.{ext}`，例如 `2026-12-01_AI 应用实践分享会筹备讨论.docx`。文件名中的路径分隔符、Windows 保留标点和控制字符替换为空格，连续空白合并，标题按 UTF-8 截至 220 字节，并保留完整字符，清洗后为空时使用「会议纪要」。文档正文保留会议主题。

响应的 `Content-Disposition` 带有 ASCII 回退名 `filename="minutes-{minutes_id}.{ext}"` 和 RFC 5987 推荐名 `filename*=UTF-8''{percent_encoded}`。跨域响应会公开该头，客户端下载时优先解码 `filename*`。

三种格式都按「会议摘要、已确定结论、行动项、待确认事项」排列。主题、会议时间、参会人和保存稿使用的模型集中列在开头。摘要按栏目分段，人工摘要保留原有段落。出处使用从 1 开始的发言段号，例如「第 4 段」「第 8、9 段」。状态 `open` 与 `done` 显示为「未完成」与「已完成」。负责人或期限缺失时按字段状态显示「待确认」或「未提及」。已提供的模糊期限保留原话，例如「尽快」。

| 格式 | 阅读与使用 |
| --- | --- |
| Word（.docx） | A4 页面顶部列主题和两列会议信息。摘要按段展示并附参考出处。结论和待确认事项逐条编号，附确认方式、置信度、来源段号和缩进原文。行动项使用固定五列表格，依次为序号、任务内容、负责人、截止时间、状态与出处，原文依据列在表后。 |
| Excel（.xlsx） | 四张工作表依次为「摘要」「已确定结论」「行动项」「待确认事项」。摘要各栏目独占一行。行动项将状态、置信度、确认方式、来源段号和原文依据分列。各表冻结表头，可筛选，长文本按列宽换行，过长的内容在后续行接续。以等号开头的会议文字按文本保存。 |
| Markdown（.md） | 顶部列元信息。摘要用分项列表，结论和待确认事项用编号列表及原文引用块。行动项使用六列表格，分别展示序号、任务内容、负责人、截止时间、状态、确认与出处，逐条原文放在表后。 |

## 错误包与生成状态

版本冲突示例为 `{"code":40901,"message":"纪要版本已更新","data":{"revision_no":4},"trace_id":"draft-2"}`。`message` 用于展示，前端使用 HTTP 状态和 `code` 分支。`data` 通常为 `null`，也可能含长度上限、当前版本或字段错误列表。

| HTTP | code | 处理 |
| --- | --- | --- |
| 404 | 40401 | 资源不存在、已删或尚无纪要 |
| 409 | 40901 / 40902 / 40908 | 保留编辑草稿并刷新版本 / 正在生成，等待后刷新 / 请求用户确认覆盖 |
| 413 / 415 | 41300 / 41500 | 缩短原文或减小上传文件 / 使用支持的类型 |
| 422 | 42200 / 42210 / 42212 | 检查参数 / 补充非空文本 / 重选出处 |
| 429 / 502 | 42901 / 50201 | 供应商限流 / 模型输出修复后仍不合法 |
| 503 / 504 / 500 | 50301 / 50401 / 50000 | 服务不可用 / 超时 / 内部错误；保留输入与排查编号 |

字段校验错误示例为 `{"code":42200,"message":"请求字段不正确","data":[{"field":"body.meeting_hour","message":"Field required"}],"trace_id":"…"}`。JSON 和表单使用相同的字段路径，错误列表可能包含多个字段。JSON 或文件编码本身无法解析时 `data` 可为 `null`。

`42210` 的定位按请求场景取值：

| 场景 | 错误包的 `data` |
| --- | --- |
| 预填、新建或替换的原文清洗后为空 | `null`，定位原文输入框 |
| 保存空摘要 | `{"target":"summary","item_id":null,"item_type":null}` |
| 保存已有空条目 | `{"target":"item","item_id":41,"item_type":"action_item","item_index":0}` |
| 新增空条目 | `{"target":"item","item_id":null,"item_type":"question","item_index":1}` |

`item_index` 从 0 起，对应本次 PATCH 的 `items` 数组下标，可定位多个尚无 ID 的草稿。若新条目也未填写类型，`item_type` 为 `null`。版本冲突的 `data` 为 `{"revision_no":当前版本}`。字数超限返回 `{"char_count":实际字数,"limit":允许字数}`，文件过大返回 `{"limit_bytes":允许字节数}`。其余业务错误通常返回 `null`。

首次生成失败可再次 `ensure`。`ensure` 复用已保存的稿件，含 `needs_regenerate=true` 的旧稿。修改原文和覆盖重生成各自需要确认。有效生成租约为 180 秒，期间仍可读取和导出上次已保存的版本。首次或全部生成的租约过期后，`ensure` 可接手重试。分项生成的租约过期后，`ensure` 返回上次保存的稿件，可重新发起该范围的生成。过期后先编辑旧稿或更换原文会使旧尝试失效。分项重新生成只更新所选范围的内容和出处。

SQLite 和 MySQL 的已有纪要升级后，`summary_needs_regenerate` 的初值为 `false`。从更早的阶段一数据库升级时，已有会议日期原样保留，缺失日期用建档时的北京时间日期补齐，旧小时统一补 `00:00`，可通过编辑会议校正。旧议题和待核对记录进入待确认列表，保留原 ID 和出处。旧条目没有模型评分，升级时已核实项和人工项初始化为 100，待核对项初始化为 75。
