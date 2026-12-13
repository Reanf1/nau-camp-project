# 数据库与迁移

应用启动时由 `Database.migrate()` 按 001 至 006 的顺序创建或升级数据库。SQLite 和 MySQL 8.0 共用这些 SQL 文件。迁移器同时处理方言差异、旧表补列及历史回填。已应用的版本和 SHA-256 校验和保存在 `schema_migration` 中。入口见 [session.py](../backend/app/db/session.py) 和 [ledger_migration.py](../backend/app/db/ledger_migration.py)。

## 迁移顺序

| 版本 | 实际 SQL 文件 | 作用 |
| --- | --- | --- |
| 001_phase1_base | [schema.sql](schema.sql) | 阶段一基线，建立会议、版本化原文、纪要、日志及幂等记录。此版本的脚本位于本目录根部。 |
| 002_phase2_projects | [002_phase2_projects.sql](migrations/002_phase2_projects.sql) | 增加项目、会议关联、事项归属、录音、项目任务与结论，以及早期审批记录。迁移器为旧库补齐归属版本与存疑段落标志。 |
| 003_project_ledger | [003_project_ledger.sql](migrations/003_project_ledger.sql) | 建立项目事件表。迁移器同步放宽会议时间到分钟，补齐软删除与归属目标字段，并将旧审批历史回填为事件。 |
| 004_system_meeting_deletion | [004_system_meeting_deletion.sql](migrations/004_system_meeting_deletion.sql) | 将既有删除会议级联事件的来源从 `manual` 更正为 `system`。 |
| 005_background_tasks_and_guards | [005_background_tasks_and_guards.sql](migrations/005_background_tasks_and_guards.sql) | 增加后台任务、归属识别占位、改期提醒和已保留的失源贡献。 |
| 006_phase3_decisions | [006_phase3_decisions.sql](migrations/006_phase3_decisions.sql) | 增加决策主题、材料与只读版本、已发布研判；迁移器为语音提问补充主题外键。 |

## 表结构

空库完成 006 后共有 **28 张业务与基础设施表**。原文与台账通过来源条目和指定文档版本相连。

| 用途 | 表及关系 |
| --- | --- |
| 会议与原文 | `meeting` 存会议日期、分钟、参会人及软删除标志。`meeting_document` 按会议保存多个版本，同一会议最多一个生效版本。`meeting_segment` 按文档保存段号、发言人、字符区间与存疑标志。 |
| 会议纪要 | `minutes` 每场会议一条，保存摘要、来源文档、修订号及生成租约。`minutes_item` 保存结论、行动项与问题，含确认状态、期限和原文引用。 |
| 版本、审计与幂等 | `schema_migration` 登记迁移版本，`audit_log` 记录编辑前后快照，`llm_call_log` 记录模型调用，`idempotency_record` 按操作范围与请求编号保存响应。 |
| 项目与归属 | `project` 存项目及台账版本。`meeting_project` 连接会议与项目，区分候选和确认关系。`meeting_draft_project` 以会议和 `draft_key` 唯一定位已建项目。`meeting_item_allocation` 为每个纪要条目保存一条归属记录，含建议与已确认目标。 |
| 项目台账 | `project_task` 保存任务，`project_fact` 保存业务上的项目结论。`project_event` 记录来源、变更前后快照与撤回明细，用于历史查询和按会议时间重建进度。 |
| 旧审批历史 | `project_review`、`task_change`、`fact_change` 保留早期批次与任务、结论变更，供旧库迁移回填。当前的一步归属直接写台账和项目事件。 |
| 录音和后台执行 | `speech_job` 保存音频路径、转写轮次、校对稿和关联文档。`background_task` 记录转写、纪要生成或归属识别的进度与结果。`meeting_suggestion_lease` 按会议互斥执行同步与后台归属识别。 |
| 人工复核 | `minutes_date_warning` 按行动项保存会议改期后的建议期限。`kept_stale_contribution` 按项目事件记录用户已确认保留的失源贡献。 |
| 主题材料与研判 | `decision_topic` 保存主题及材料集版本。`topic_material` 的有效状态由归档时间决定，`material_revision` 按材料和版本唯一保存正文、分句与码点坐标。`decision_answer` 固定材料快照和核验结果，按主题和请求编号唯一。 |

## 复核与备份

归属行的 `needs_resync` 由来源事项和已确认内容比较得出。失去来源的条目按项目、会议和目标分组，`event_ids` 取该组当前有效事件。两者均复用现有表。前端核对流程见[归属契约](../docs/开发流程/stage2/stage2-api.md)，回归场景见[台账测试](../backend/tests/test_project_ledger.py)。

SQLite 备份前先停服务，复制数据库、仍存在的同名 WAL 等附属文件和整个存储目录。恢复到单独目录后核对原文、录音与项目历史。不要把备份或带数据的演示目录提交到仓库。

## 连接方式

**SQLite** 默认连接为 `sqlite:///./peixun.db`，相对文件路径以 `backend/` 为基准。连接启用外键与 WAL。本地验证可从仓库根目录运行以下命令，在临时目录单独建库并保存录音。

```sh
cd backend
workdir=$(mktemp -d /tmp/nau-db.XXXXXX)
DATABASE_URL="sqlite:///$workdir/meeting.db" STORAGE_DIR="$workdir/storage" \
LLM_MODE=mock ASR_MODE=mock TTS_MODE=mock REALTIME_VOICE_MODE=mock \
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

**MySQL 8.0** 先创建 `utf8mb4` 数据库，并为应用账号授予建表、改表和读写权限。将 `DATABASE_URL` 设为 `mysql+pymysql://用户名:密码@主机:3306/数据库名` 后，从 `backend/` 运行 `.venv/bin/python run.py`。连接使用 `utf8mb4` 和 UTC 会话时区，启动迁移会取得 MySQL 命名锁。
