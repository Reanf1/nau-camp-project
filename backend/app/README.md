# app —— 应用主体

FastAPI 应用本体：`main.py` 负责装配，其余子目录按职责分层。前端所有数据都从这里进出，是系统唯一的数据入口。

## main.py 的职责

只做装配，不写业务：

1. 创建 `FastAPI` 实例并注册 CORS（含局域网直连的正则兜底）
2. `trace_id` 中间件：生成或透传 `X-Trace-Id`，记录访问日志（替代 uvicorn 的 `access_log`）
3. 全局异常处理：`AppError` → 统一包体；`RequestValidationError` → 422；未捕获异常 → `50000`
4. lifespan 内执行 `Base.metadata.create_all()` 自动建表，并打印启动信息
5. 挂载 `api/v1` 路由（前缀 `/api/v1`），额外暴露 `/health`

> 当前 `main.py` 是最小实现：只挂了 `GET /api/v1/time`（返回服务器当前时间），上述 CORS、trace_id 中间件、异常处理与建表随模块补齐后接入。

## 子目录

| 目录 | 职责 |
| --- | --- |
| `core/` | 基础设施：`config.py` 读 `backend/.env` 的 `Settings` 单例；`logging.py` 统一日志格式并写入 `logs/backend.log`；`context.py` 存 trace_id；`errors.py` 定义 `ErrorCode` 与 `AppError` 族（含 `http_status`） |
| `db/` | 连接层：`base.py` 提供 `Base`、`utcnow()`、跨方言 `UTCDateTime`；`session.py` 提供 `engine`、`SessionLocal`、`get_db()`，SQLite 下开外键与 WAL，MySQL 走连接池 |
| `models/` | 7 张表的 ORM：`meeting.py`（会议／文档／分句片段）、`minutes.py`（纪要／条目／枚举）、`logs.py`（模型调用、审计）；`__init__.py` 汇总导出保证 `create_all` 不漏表 |
| `schemas/` | Pydantic 契约：`common.py` 统一响应与分页、`meeting.py`、`minutes.py`、`llm.py`（★ 模型输出的硬约束 `ExtractionResult`） |
| `services/` | 业务层：`minutes_service`（编排、按会议加锁、条目编辑）、`document_service`（解析归一化）、`segment_service`（分句与偏移）、`trace_service`（三级溯源匹配）、`postprocess`（三态兜底与相对时间）、`export_service`、`text_utils`、`markdown_utils` |
| `services/llm/` | 模型接入：`client.py`（mock / OpenAI 兼容）、`prompts.py`（模板与 `PROMPT_VERSION`）、`extractor.py`（分块→调用→归并→校验→溯源→兜底） |
| `api/` | 路由层：`v1/router.py` 聚合，`v1/meetings.py` 与 `v1/minutes.py` 只做参数校验、调 service、`ok()` 包装 |

## 分层规则

```text
api/       路由层：只做参数接收与响应包装
services/  业务层：编排、算法、模型调用
models/    数据层：SQLAlchemy ORM
schemas/   契约层：Pydantic 出入参
core/ db/  基础设施：配置 / 日志 / 异常 / 会话
```

依赖只能自上而下单向流动：`api → services → models / schemas → core / db`，反向 import 一律禁止；`main.py` 不被任何子目录引用。

## 关键约定

- 路由层不写业务逻辑，`services` 不出现 `Request` / `HTTPException`，`models` 只描述结构不写查询
- 配置只从 `settings` 取；时间列统一用 `UTCDateTime`；偏移量按 Unicode 码点计算
- 模型输出先过 `schemas/llm.py`，再进溯源与后处理；改提示词必须升 `PROMPT_VERSION`
- 事务边界在 `services`：一个业务动作一次提交，失败回滚后抛 `AppError` 子类
