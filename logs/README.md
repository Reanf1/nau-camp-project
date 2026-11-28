# logs —— 运行日志

服务运行时唯一的日志落盘位置，只有两个文件，排查问题从这里入手。

| 文件 | 写入方 | 内容 |
| --- | --- | --- |
| `backend.log` | `backend/run.py`（uvicorn 日志并入） | 启动信息、访问日志（带 trace_id）、业务异常与完整堆栈 |
| `frontend.log` | 启动脚本重定向前端 stdout | Vite 启动信息、编译错误、HMR 输出 |

后端日志按大小滚动，历史文件为 `backend.log.1` 这类后缀。服务启动后自动创建，无需手工准备。

日志统一是 **UTF-8**：后端由 `PYTHONIOENCODING=utf-8` 固化，前端是 Node 默认输出。
Windows PowerShell 5.1 的 `Get-Content` 默认按 ANSI 解码，看中文会乱码，记得加 `-Encoding utf8`。

每行格式（接入 `app/core/logging.py` 后统一为；当前最小实现还没有 trace_id 字段）：

```text
2026-11-26 16:45:36 | INFO    | a1b2c3d4e5f6 | app.api.v1.meetings          | --> POST /api/v1/meetings -> 200 (12ms)
2026-11-26 16:45:38 | WARNING | a1b2c3d4e5f6 | app.services.minutes_service | 业务异常 code=42201 msg=原文过短
```

即 `时间 | 级别 | trace_id | 模块 | 消息`，同一次请求的所有日志可用 trace_id 串起来。

## 常用命令

```powershell
# 实时跟踪后端日志
Get-Content .\logs\backend.log -Tail 50 -Wait -Encoding utf8

# 只看错误与异常堆栈
Select-String -Path .\logs\backend.log -Pattern 'ERROR|CRITICAL|Traceback' -Encoding utf8

# 按接口过滤
Select-String -Path .\logs\backend.log -Pattern 'GET /api/v1/time' -Encoding utf8

# 按 trace_id 串起一次请求（响应头 X-Trace-Id 即为该值）
Select-String -Path .\logs\backend.log -Pattern 'a1b2c3d4e5f6' -Encoding utf8

# 前端日志（Vite 输出）
Get-Content .\logs\frontend.log -Tail 80 -Encoding utf8
```

## 约定

- 日志不进版本库：`.gitignore` 忽略 `logs/*.log`，只保留本 README
- 日志是**追加写**：重启不会清空，需要清空时先停止服务再删文件，下次启动自动重建
- 不要手工编辑正在写入的日志
- 当前为最小实现：访问日志由 uvicorn 自己输出，没有 trace_id；接入 `app/core/logging.py` 后改由中间件统一记录，每行带上 trace_id
- 排查顺序：先搜 `ERROR` / `Traceback` 定位时间点，再用 trace_id 关联同一次请求的前后日志
- 日志只用于排查，不作为业务数据源；审计信息应写进数据库的 `audit_log` 表
