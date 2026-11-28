# db —— 数据库资产

建表 DDL 与演示数据。只在初始化 / 迁移时使用，不参与运行时逻辑；运行时的表结构以 `backend/app/models` 的 ORM 为准。

> 状态：目录待实现（骨架阶段）。SQLite 不需要本目录，见下方「两种用法」。

## 内容

| 文件 | 说明 |
| --- | --- |
| `schema.sql` | MySQL 8.0 建表脚本，7 张表，与 ORM 模型一一对应 |
| `seed.sql` | 演示数据：几场带原文与已生成纪要的会议，导入后打开页面即可看到完整效果 |

## 7 张表

| 表 | 作用 |
| --- | --- |
| `meeting` | 会议：主题、会议时间、参会人（JSON）、软删除标记 |
| `meeting_document` | 会议原文、内容哈希、字数与 token 数，一场会议一份 |
| `meeting_segment` | 分句片段与字符偏移，溯源高亮的定位基础 |
| `minutes` | 纪要头：摘要、`revision_no` 乐观锁、模型与提示词版本、token 统计 |
| `minutes_item` | 结论 / 问题 / 任务三类条目共用，`item_type` 区分 |
| `llm_call_log` | 模型调用留痕：耗时、token、重试 |
| `audit_log` | 编辑审计 |

## 两种用法

**SQLite（默认，零配置）**

不需要本目录的任何文件：启动时 `Base.metadata.create_all()` 自动建表，数据库文件落在 `backend/peixun.db`。

**MySQL 8.0（>= 8.0.13）**

`schema.sql` 自带建库与 `USE` 语句，直接执行即可：

```powershell
mysql -u root -p < db/schema.sql
mysql -u root -p peixun < db/seed.sql      # 可选：灌演示数据
```

或直接调用 `scripts/init-db.ps1`（`-WithSeed` 顺带导入演示数据），再把 `backend/.env` 的 `DATABASE_URL` 指向 MySQL。

## 约定

- 字段以 ORM 为准：改 `models/` 必须同步本目录 DDL，反过来也一样
- 字符集统一 `utf8mb4` / `utf8mb4_0900_ai_ci`，避免 emoji 与生僻字截断
- 主键用 `BIGINT`（SQLite 退化为 `INTEGER` 以复用自增）
- 时间分两种：`meeting_date` 存本地墙钟时间（不带时区），`created_at` / `updated_at` 存 UTC
- 软删除用 `meeting.deleted` 标记，不写物理删除；外键统一 `ON DELETE CASCADE`
- JSON 列（`participants`、`summary_source_refs`）在 MySQL 用 `JSON`，在 SQLite 用 `TEXT`
