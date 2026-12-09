# logs —— 运行日志

服务运行时唯一的日志落盘位置，只有两个文件，排查问题从这里入手。

| 文件 | 写入方 | 内容 |
| --- | --- | --- |
| `backend.log` | 启动脚本重定向后端 uvicorn 输出 | 启动信息、访问日志、业务异常与完整堆栈 |
| `frontend.log` | 启动脚本重定向前端 Vite 输出 | Vite 启动信息、编译错误、HMR 输出 |

服务启动后自动创建并追加写入，无需手工准备。

日志统一是 **UTF-8**：后端由 `PYTHONIOENCODING=utf-8` 固化，前端是 Node 默认输出。
Windows PowerShell 5.1 的 `Get-Content` 默认按 ANSI 解码，看中文会乱码，记得加 `-Encoding utf8`。

所有 API 响应头均返回 `X-Trace-Id`（响应体同时包含 `trace_id`），模型调用明细同步写入数据库 `llm_call_log` 表，编辑审计写入 `audit_log` 表。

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
- 排查顺序：先看前端响应中的 `trace_id`（或 `X-Trace-Id`），再结合 `logs/backend.log` 与数据库 `llm_call_log` / `audit_log` 表定位
- 日志只用于排查，不作为业务数据源；审计信息统一写入数据库 `audit_log` 表
