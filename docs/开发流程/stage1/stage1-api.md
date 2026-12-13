# T1 接口说明 · 从会议原文到纪要导出

本文以一场筹备会为例，说明如何创建会议、生成纪要、核对原话并导出修改后的内容。对应的操作结果见 [T1 测试记录](stage1-test-report.md)。T1 与 T2 共用的请求和响应类型集中列在[会议与项目接口说明](../stage2/stage2-api.md)。

调用文中的业务接口时，请在路径前加上 `/api/v1`。健康检查使用 `/health`。服务启动后，可以通过 `/openapi.json` 获取当前接口定义。

JSON 成功响应为 HTTP 200，业务结果在 `data`。出错时读取 `code`、`message`、`data` 和 `trace_id`。例子中的会议、文档、纪要、条目编号应替换为实际响应值，四种编号不能混用。

## 1. 准备会议

1. 上传文档时先调用 `POST /meetings/parse-document`，用 multipart 字段 `file`。UTF-8 TXT 可带 BOM，DOCX 按正文和表格顺序读取。预解析返回原文和字符数，不建会。
2. 将 `raw_text` 发给 `POST /meetings/extract-metadata`，也可直接传文档。所提取的标题、日期、时间和出席名单供用户核对。往次请假不影响本次出席，当前缺席、邮件代读及外部提及不能充当出席证据。
3. 用户校对后调用 `POST /meetings`。下面的原文中，赵宁有期限，王悦没有给出期限，茶歇方案还没有定。

```json
{
  "title": "分享会筹备",
  "meeting_date": "2026-12-01",
  "meeting_hour": "09:15",
  "participants": ["陈晨", "赵宁", "王悦"],
  "raw_text": "陈晨：会议决定优先申请报告厅。\n赵宁：我负责周四晚上八点前提交场地申请。\n王悦：我负责准备海报初稿。\n陈晨：茶歇方案下次再讨论。"
}
```

| 字段 | 约定 |
| --- | --- |
| `title` | 去掉首尾空白后 1–255 个字符。 |
| `meeting_date` 与 `meeting_hour` | 当地日期 `YYYY-MM-DD` 和 `HH:mm`。也可只传 `meeting_datetime`。审计时间等记录字段使用 UTC。 |
| `participants` | 可省略，清空用 `[]`。逐项去空白、去空项并按首次出现去重。表单模式用 JSON 字符串数组。空名单在生成成功后可回填，已填写的名单予以保留。 |
| `raw_text` 或 `file` | 编辑过的原文用 JSON，直接上传用 multipart。两者不同时传。纯空白返回 `42210`。录音先转写、人工校对，再提交 `speech_job_id` 与最终原文，详见[录音流程](../stage2/stage2-api.md)。 |

通过 `GET /meetings/{meeting_id}` 读会议信息，`PATCH` 同一路径可分别修改主题、时间和名单。建议同传修改前的 `expected_*` 原值，另一窗口先改同字段时返回最新会议信息。系统生成的摘要抬头随会议主题和时间更新，保存稿确实变化才递增版本。

## 2. 生成与重生成

第一次向 `POST /meetings/{meeting_id}/minutes:generate` 发送 `{}`，默认 `mode=ensure`。如果已经有保存稿，系统会返回该稿。即便页面提示需要重新生成，系统也不会自动覆盖它。需要后台处理时加 `?background=true` 并查询[后台任务](../stage2/stage2-api.md)。用 `GET /meetings/{meeting_id}/minutes` 打开当前保存稿。

已保存后可按需重生成。示例仅更新摘要，`expected_document_id` 和 `expected_revision_no` 取用户看到的原文编号和纪要版本。

```json
{
  "mode": "regenerate",
  "scope": "summary",
  "confirm_overwrite": true,
  "expected_document_id": 12,
  "expected_revision_no": 2,
  "guidance": "突出场地申请和海报的分工。"
}
```

| `scope` | 改动范围 | 成功后的状态 |
| --- | --- | --- |
| `all` | 基于当前原文重新生成摘要、事项及出处 | 更新文档和归属版本，清除两类重生成提示 |
| `summary` | 根据当前保存的卡片与原文重写摘要 | 保留卡片编号、归属、人工确认与改期提醒。只清除 `summary_needs_regenerate` |
| `items` | 重新提取事项和相应出处 | 保留原摘要和摘要出处，清除 `needs_regenerate` 并提示更新摘要 |

- `guidance` 去首尾空白后最多 1,000 字。只调整侧重点，不能替代原文证据。离线模式使用固定规则。
- 仅 `regenerate` 支持分项重生成，须先有保存稿。重新生成全部或事项会换卡，已归属的旧项目贡献可能需要另行保留或撤回。
- 修改原文用 `POST /meetings/{meeting_id}/documents`，传最终正文或文档。替换原文与覆盖纪要是两次独立确认。有保存稿时，用户同意覆盖后才传 `confirm_overwrite=true`，也要核对文档编号和纪要版本。
- 生成期间仍能读上次成功的保存稿。首次失败可重试 `ensure`。分项失败后保留原稿，并按原范围重新发起。不可让过期请求覆盖用户在别处保存的内容。

## 3. 读结果与定位依据

- `summary` 为多行摘要。核心结论与行动待办按已核对的卡片整理。长稿分窗抽取，云端归并后保留最终决定及来源。
- `conclusions` 与 `action_items` 放正式条目。核验通过且置信度至少 85 分的候选可标为 `ai_confirmed`。人工确认后标为 `manual_confirmed`。
- `pending_items` 包含待确认结论、议题和行动项，按 `item_type` 区分。`confirmation_source=unconfirmed`。缺乏依据时提示用户核对，不把随口提议转作决定。
- 先看 `owner_status` 和 `due_date_status`。`explicit` 表示已给出，`tbd` 表示待确认，`unmentioned` 表示未提及。多人负责人用顿号分隔。截止时间优先显示 `due_time_display`。日期以会议当天换算，保留 `due_date_raw` 便于回查。

当前原文使用 `GET /meetings/{meeting_id}/document`。查看出处时按 `ref.document_id` 请求 `GET /meetings/{meeting_id}/documents/{document_id}`，旧版本仍可用。原文的 `created_at` 是录入时间，与开会时间分开。

`summary_source_refs` 和条目的 `source_refs` 各自按文档和段落合并。相同段内有多处引文时，返回覆盖它们的连续原文。不同卡片仍可独立引用同一段。`anchor_texts` 保存对应的摘要子串，允许省略或为 null。编辑摘要时移除已失效的锚点。

偏移量按 **Unicode 码点** 计，起点包含、终点不包含。下面的结果应等于 `ref.quote`，可避免 emoji 导致高亮偏移。

```ts
function readQuote(text: string, ref: { char_start: number, char_end: number }): string {
  // 传入该文档版本的 normalized_text，不用最新版本替代旧稿。
  return Array.from(text).slice(ref.char_start, ref.char_end).join("")
}
```

## 4. 保存修改并确认事项

`PATCH /minutes/{minutes_id}` 必传当前 `revision_no`，其余只传要改的部分。下面将 41 的正文改短并确认，43 只确认，不调整原有期限。使用返回的新修订号继续编辑。

```json
{
  "revision_no": 3,
  "items": [
    {"id": 41, "content": "提交场地申请", "confirm": true},
    {"id": 43, "confirm": true}
  ]
}
```

| 用户动作 | 写入规则 |
| --- | --- |
| 确认一条 | 明确发送 `confirm:true`。议题转为结论。人工确认后置信度为 100，有出处为 `verified`，无出处为 `manual`，清除本条提醒。 |
| 改期后再次确认 | 即使已人工确认且未改正文，也要显式发送确认。保留原值或接受新建议由人决定。统一关闭使用 `POST /meetings/{meeting_id}/minutes:dismiss-date-warnings`。 |
| 新增、退回或删除 | 新增省略条目 ID，提供类型与非空正文。退回传 `confirmation_source:"unconfirmed"`。删除用 `delete_item_ids`，同一请求每个 ID 只出现一次。 |
| 编辑期限 | 传 `due_time_display` 时以它为准，同传的旧日期、原话和状态不能覆盖它。显示值不变则保留原字段。改为 null 或空白表示清空。清空负责人使用 `owner:null`。 |
| 编辑摘要与出处 | 只改卡片保留原摘要并提示可更新。人工出处须与指定原文切片一致，清空传 `[]`。真正无变化的保存保留版本和提醒，不产生新审计。 |
| 查看历史 | `GET /meetings/{meeting_id}/audit-logs` 返回历史。重读纪要可核对修订号、确认来源和卡片内容。 |

## 5. 导出与恢复

`GET /minutes/{minutes_id}/export?format=docx` 返回文件字节，从 `Content-Disposition` 取文件名。支持 `docx`、`xlsx`、`md`。Excel 分摘要、已确定结论、行动项、待确认事项四张表。先保存再导出，项目后续状态不替换原会内容。

| 业务码 | 客户端动作 |
| --- | --- |
| `40401` | 检查所用编号和资源。刚建会还未生成时显示生成入口。 |
| `40901` / `40902` / `40908` | 保留草稿并重新核对版本、等待正在执行的任务、检查是否已有保存稿及是否已同意覆盖。 |
| `41300` / `41500` | 按实际限制缩短正文或减小文件，改用支持的格式。 |
| `42200` / `42210` / `42212` | 检查字段、补齐空白内容或重选出处。条目校验错误可用 `data.item_index` 定位本次提交数组中从零开始的位置。 |
| `42901` / `50201` / `50301` / `50401` | 分别核对限流、模型输出、服务配置和超时。保留原稿，按[请求编号](../../../logs/README.md)排查。 |

删除用 `DELETE /meetings/{meeting_id}`。确认前告知用户，此操作同时撤回该会对项目的贡献。仅想取消一个项目任务时，在项目内改状态即可。
