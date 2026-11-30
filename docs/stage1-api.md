# 阶段一后端接口契约

前端 Axios 的 `baseURL` 为 `/api`，业务请求使用 `/v1/...`。健康检查使用绝对路径 `/health`。下表写出完整 HTTP 路径。运行服务的 `/openapi.json` 提供可供代码生成器读取的 JSON Schema，`/docs` 提供交互式接口说明。

## 请求和返回值

所有成功接口使用 HTTP 200。JSON 成功包示例为 `{"code":0,"message":"ok","data":{},"trace_id":"c7c20a2d02cd41dc8128b01573df104c"}`。`data` 的具体类型见下表。请求可传 `X-Trace-Id`，响应头和 JSON 包体返回同一编号。所有 ID、版本号和偏移都是整数。

| 方法和完整路径 | 请求参数 | 成功包中的 `data` 或下载内容 |
| --- | --- | --- |
| GET /health | 无 | `{"status":"ok","database":"ok"}` |
| GET /api/v1/time | 无 | `{"iso":"2026-11-30T10:05:12+08:00","date":"2026-11-30","time":"10:05:12","timestamp":1796004312,"timezone":"+08:00"}`；时区取服务器本地时区 |
| GET /api/v1/system/capabilities | 无 | 下文的 `Capabilities` |
| GET /api/v1/meetings | 可选查询串 `q=标题关键词`，按字面子串搜索 | `Meeting[]`，按会议 ID 倒序，过滤软删会议 |
| POST /api/v1/meetings | JSON `{"raw_text":"王悦负责整理议程。","title":"讨论会","meeting_date":"2026-11-30","participants":["王悦"]}`；仅 `raw_text` 必填。也接收下文的 multipart 表单 | `Meeting`；第 1 版原文与分句同时保存 |
| GET /api/v1/meetings/{meeting_id} | 无 | `Meeting` |
| DELETE /api/v1/meetings/{meeting_id} | 无请求体。界面确认后调用 | `Meeting`，其中 `deleted=true` |
| POST /api/v1/meetings/{meeting_id}/documents | JSON `{"raw_text":"新原文","confirm_overwrite":true}`，或 multipart 表单。确认标记默认为 false | `Document`，含新的版本号 |
| GET /api/v1/meetings/{meeting_id}/document | 无 | 当前生效的 `Document` |
| GET /api/v1/meetings/{meeting_id}/documents/{document_id} | 无 | 指定版本的 `Document`。软删会议仍可回查，返回 `is_deleted=true` |
| GET /api/v1/meetings/{meeting_id}/audit-logs | 无 | 按审计 ID 倒序的 `Audit[]` |
| POST /api/v1/meetings/{meeting_id}/minutes:generate | 请求体可省略，默认 `{"mode":"ensure","confirm_overwrite":false}`。覆盖传 `{"mode":"regenerate","confirm_overwrite":true}` | `Minutes`。同步返回，前端应为该请求设置模型调用超时 |
| GET /api/v1/meetings/{meeting_id}/minutes | 无 | `Minutes`；从未发起生成时为 HTTP 404 / 40401 |
| PATCH /api/v1/minutes/{minutes_id} | 下文的部分更新 JSON，必填 `revision_no` | 更新后的完整 `Minutes` |
| GET /api/v1/minutes/{minutes_id}/export | 必填查询参数 `format=docx`、`xlsx` 或 `md` | 文件字节，带 `Content-Disposition: attachment; filename="minutes-{minutes_id}.{format}"`。出错时返回 JSON 错误包 |

**上传文件**使用 `multipart/form-data`，字段 `file` 为 UTF-8 或 UTF-8 BOM 的 `.txt`。新建会议时另可传文本字段 `title`、`meeting_date`（YYYY-MM-DD）、`participants`（JSON 字符串数组，如 `["王悦","陈晨"]`）。替换原文时另可传文本字段 `confirm_overwrite`（`true` 或 `false`）。粘贴文字走 JSON。上传表单只能指定一份原文。

## 成功包数据类型

下面的 TypeScript 定义描述 JSON 的全部返回字段。时间戳字段均为带 UTC 偏移的 ISO 字符串，会议日期和标准截止日期为 `YYYY-MM-DD`。

```ts
type Kind = "conclusion" | "question" | "action_item"
type Presence = "explicit" | "tbd" | "unmentioned"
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
type Meeting = Stamp & {
  id: number; title: string; meeting_date: string | null; participants: string[]
  model_name: string | null; allocation_revision: number; deleted: boolean
}
type Segment = {
  id: number; segment_index: number; char_start: number; char_end: number
  speaker: string | null; text: string; uncertain: boolean
}
type Document = {
  id: number; meeting_id: number; version: number; is_active: boolean; is_deleted: boolean
  raw_text: string; normalized_text: string; content_hash: string
  char_count: number; estimated_tokens: number; segments: Segment[]
}
type Ref = {
  document_id: number; segment_index: number; char_start: number; char_end: number
  quote: string; match_level: "exact" | "normalized" | "fuzzy" | "manual"
}
type Item = Stamp & {
  id: number; minutes_id: number; item_type: Kind; ordinal: number; content: string
  owner: string | null; owner_status: Presence; due_date: string | null
  due_date_raw: string | null; due_date_status: Presence; status: string
  source_refs: Ref[]; evidence_status: "verified" | "needs_review" | "manual"
  review_hint: string | null; is_manually_edited: boolean
}
type Minutes = Stamp & {
  id: number; meeting_id: number; document_id: number | null
  status: "pending" | "generating" | "saved" | "failed"
  needs_regenerate: boolean; last_generation_error: string | null
  summary: string; summary_source_refs: Ref[]; revision_no: number
  model_name: string | null; prompt_version: string | null
  conclusions: Item[]; questions: Item[]; action_items: Item[]; review_items: Item[]
}
type Audit = {
  id: number; biz_type: "meeting" | "minutes"; biz_id: number
  action: "delete" | "replace_document" | "regenerate_overwrite" | "edit"
  before_json: Record<string, unknown> | null; after_json: Record<string, unknown> | null
  trace_id: string; created_at: string
}
```

`segment_index` 从 0 起，`ordinal` 从 1 起。引用固定到 `document_id`。取该版文档后，使用 `Array.from(doc.normalized_text).slice(ref.char_start, ref.char_end).join("")` 即可还原 `ref.quote`。重生成前的旧稿仍指向它生成时的文档版本。

`review_items` 单独返回待核对条目；三组正式条目包括已核实项和人工添加项。新行动项的 `status` 默认为 `open`。`owner_status` 和 `due_date_status` 分别控制各自的缺失标签，`tbd` 显示“待确认”，`unmentioned` 显示“未提及”。`available` 表示配置满足该服务模式的条件，能力查询不会产生计费调用。

## PATCH 提交格式

```json
{
  "revision_no": 3,
  "summary": "预算留待下次确认。",
  "summary_source_refs": [
    {"document_id": 12, "segment_index": 0, "char_start": 0, "char_end": 4, "quote": "预算待定", "match_level": "manual"}
  ],
  "items": [
    {"id": 41, "owner": null, "due_date": null, "due_date_raw": null},
    {"item_type": "question", "content": "确认预算上限"}
  ],
  "delete_item_ids": [42]
}
```

仅 `revision_no` 必填。其余可选顶层字段为 `summary`、`summary_source_refs`、`items` 和 `delete_item_ids`。`items` 中不带 `id` 表示新增，必须给出 `item_type` 和非空 `content`。带 `id` 表示更新。允许写入的字段为 `item_type`、`content`、`owner`、`owner_status`、`due_date`、`due_date_raw`、`due_date_status`、`status`、`source_refs`。清空可空值请显式传 `null`；省略字段保留原值，三态字段随同一组的值同步。只清空标准日期且保留原话时，显示为“待确认”。删除项放入 `delete_item_ids`；同一请求内每个 ID 只出现一次。

新增人工条目默认 `manual`。提交非空且逐字匹配的 `source_refs` 后，条目成为 `verified`。所有引用必须属于该纪要绑定的原文版本。修改成功后，下次保存使用响应中的新 `revision_no`。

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

首次生成失败可再次 `ensure`。`ensure` 复用已保存的稿件，含 `needs_regenerate=true` 的旧稿。修改原文和覆盖重生成各自需要确认。有效生成租约为 180 秒，期间仍可读取和导出上次已保存的版本。租约过期后，`ensure` 可接手重试。过期后先编辑旧稿或更换原文会使旧尝试失效。重生成成功后，引用切换到目标原文，版本递增，待重生成标记清除。
