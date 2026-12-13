# 会议纪要、项目跟进与多源研判后端

[main.py](main.py) 的 `create_app()` 装配 FastAPI、局域网 CORS、请求追踪和统一错误响应。启动时先执行数据库迁移，再将上次服务中断的后台任务标为失败并释放占用。根路径 `/health` 检查数据库连接，业务接口统一使用 `/api/v1` 前缀。

## 模块导航

| 目录 | 模块与职责 |
| --- | --- |
| `api/` | `routes.py` 提供健康检查、系统能力、会议、文档、纪要与导出接口。`projects.py` 提供转写与校对、后台任务查询、事项归属、项目台账、会议项目进度与失源处置接口。阶段三的 REST 与 WebSocket 路由位于 `decisions.py`。 |
| `schemas/` | `api.py` 定义响应包、会议、纪要与原文出处。`llm.py` 定义模型抽取和摘要结构。`projects.py` 定义语音、后台任务、归属、项目与历史事件的请求和响应。`decisions.py` 定义主题、材料版本、核验结果、研判进度及语音输入。 |
| `models/` | `__init__.py` 定义阶段一的会议、文档、纪要、审计与迁移等 ORM 模型。`projects.py` 定义阶段二的项目、台账事件、转写、任务队列和复核记录。`decisions.py` 定义主题、材料、版本和已发布答案。 |
| `core/` | `config.py` 管理应用配置与限额，`trace.py` 传递请求编号，`logging.py` 配置文件日志，`errors.py` 将校验和业务异常转换为统一响应。 |
| `db/` | `base.py` 提供 ORM 基类与 UTC 时间。`session.py` 管理 SQLite、MySQL 会话和迁移入口。`legacy_projects.py` 迁入早期项目库，`ledger_migration.py` 应用台账升级并回填历史。 |
| `services/` | 按下表定位原文处理、模型调用、校对、归属确认与跨会议查询。 |

## 业务服务

| 流程 | `services/` 下的实现 |
| --- | --- |
| 会议与原文 | `meeting_service.py` 管理会议、原文版本和审计。`transcript_file.py` 读取 TXT、DOCX，`transcript.py` 规范化逐字稿、识别发言人并生成带字符偏移的分段。 |
| 纪要生成与导出 | `minutes_service.py` 管理生成租约、分项重生成与编辑。`llm_client.py` 分段抽取决定、交付进展、任务和散会时仍未解决的议题，截断时二分。云端多窗结果交给 `minutes_merge.py` 核对去重与取代关系、保留出处并标记最终决定。`summary_builder.py` 从已确定结论选取核心结论，归并后优先展示取代旧案的决定，并根据保留卡片重建讨论概述。`mock_extractor.py` 提供离线抽取，`export_service.py` 从保存稿导出 DOCX、XLSX 或 Markdown。 |
| 出处与日期 | `grounder.py` 将引文定位到指定文档版本的 Unicode 码点区间。`verifier.py` 核对条目与原话。`datetime_parser.py` 按会议当日计算自然日、周数与星期期限，工作日等缺少日历依据的期限保留原话。`date_warnings.py` 在会议改期后保存相对期限的复核建议。 |
| 转写与校对 | `audio_file.py` 校验音频容器，`asr_client.py` 调用转写服务并合并连续发言。`speech_service.py` 管理上传、重试和校对确认。用户确认后才写入生效原文。 |
| 后台任务与系统信息 | `background.py` 使用两个工作线程执行转写、纪要生成和归属建议，持久化进度、结果及错误。`system_service.py` 提供健康、时间和能力查询。 |
| 一步归属 | `project_llm.py` 推荐归属并核验项目名称和目标条目。单纯再次确认时，模型应建议空修改。`allocation_service.py` 在用户确认后记录本场出处和历史，按同一会议的 `draft_key` 复用待建项目。 |
| 项目跟进与撤回 | `project_store.py` 读取项目详情、卡片关联及幂等记录。`project_ledger.py` 写入任务、结论和变更事件。`meeting_progress.py` 按会议日期、分钟和 ID 重放会议贡献。`project_cleanup.py` 撤回已解除关联或已删除会议的贡献，`stale_items.py` 处理重生成后失去当前来源的条目。 |
| 多源决策 | `material_files.py` 解析多格式材料，`materials.py` 保存版本与纪要快照。`decisions.py` 占用请求编号并核对发布版本。`decision_model.py` 指引模型按材料记录日期判断状态、分别引用冲突双方的约束，校验引文坐标及双边材料归属，再生成最长 350 字的播报稿。 |
| 语音问答 | `realtime.py` 双向转发 PCM、处理打断并调用正式研判，`mock_realtime.py` 提供离线协议模拟。`answer_speech.py` 合成并缓存已发布答案的朗读音频，支持损坏 WAV 缓存自动重合成，上游限流返回 `429/42901`。 |

## 排查项目状态

会议卡片保留该场会议记录的状态、负责人和期限。项目的后续进展通过只读关联展示。来源条目仍在但字段已改，先查归属行的 `needs_resync`。来源已移除或类型已变，查 `stale_items`。选择保留或撤回时，服务端会在事务内核对整组事件编号，不能只比较第一条。

[T1 调用示例](../../docs/开发流程/stage1/stage1-api.md) · [T1 与 T2 字段契约](../../docs/开发流程/stage2/stage2-api.md) · [T3 接口](../../docs/开发流程/stage3/stage3-api.md) · [数据库](../../db/README.md) · [测试索引](../tests/README.md)
