# logs —— 运行日志

服务运行时唯一的日志落盘位置，只有两个文件，排查问题从这里入手。

| 文件 | 写入方 | 内容 |
| --- | --- | --- |
| `backend.log` | 后端 `run.py` 或启动脚本重定向的 `uvicorn app.main:app` | 启动信息、带 `trace_id=` 的请求访问日志、业务异常与完整堆栈 |
| `frontend.log` | 启动脚本重定向前端 Vite 输出 | Vite 启动信息、编译错误、HMR 输出 |

服务启动后自动创建并追加写入，无需手工准备。

日志统一是 **UTF-8**：后端由 `PYTHONIOENCODING=utf-8` 固化，前端是 Node 默认输出。
Windows PowerShell 5.1 的 `Get-Content` 默认按 ANSI 解码，看中文会乱码，记得加 `-Encoding utf8`。

所有 HTTP 接口响应头均返回 `X-Trace-Id`：
- **普通 JSON 接口**：响应头 `X-Trace-Id` 与 JSON 响应体 `trace_id` 返回同一编号；
- **文件与音频二进制流接口**（如纪要导出 `.docx`/`.xlsx`/`.md`、录音 `Range` 回听、TTS 语音朗读音频）：响应体为原始文件/音频字节，请直接从 HTTP 响应头 `X-Trace-Id` 获取编号。

模型调用明细同步写入数据库 `llm_call_log` 表，编辑审计写入 `audit_log` 表，无论通过 `python backend/run.py` 还是 `./scripts/start.sh` / `scripts\start.bat`（`uvicorn app.main:app`）启动，`logs/backend.log` 均会记录 `trace_id=<编号>` 访问日志行。

## 常用排查命令

### macOS / Linux

```bash
# 实时跟踪后端日志
tail -n 50 -f logs/backend.log

# 按 trace_id（或响应头 X-Trace-Id）串起整次请求
grep "trace_id=a1b2c3d4e5f6" logs/backend.log

# 只看错误与异常堆栈
grep -E "ERROR|CRITICAL|Traceback" logs/backend.log
```

### Windows PowerShell

```powershell
# 实时跟踪后端日志
Get-Content .\logs\backend.log -Tail 50 -Wait -Encoding utf8

# 只看错误与异常堆栈
Select-String -Path .\logs\backend.log -Pattern 'ERROR|CRITICAL|Traceback' -Encoding utf8

# 按接口过滤
Select-String -Path .\logs\backend.log -Pattern 'GET /api/v1/time' -Encoding utf8

# 按 trace_id 串起一次请求（响应头 X-Trace-Id 即为该值）
Select-String -Path .\logs\backend.log -Pattern 'trace_id=a1b2c3d4e5f6' -Encoding utf8

# 前端日志（Vite 输出）
Get-Content .\logs\frontend.log -Tail 80 -Encoding utf8
```

## 约定

- 日志不进版本库：`.gitignore` 忽略 `logs/*.log`，只保留本 README
- 日志是**追加写**：重启不会清空，需要清空时先停止服务再删文件，下次启动自动重建
- 不要手工编辑正在写入的日志
- 排查顺序：先取响应体 `trace_id` 或响应头 `X-Trace-Id`，再结合 `logs/backend.log` 与数据库 `llm_call_log` / `audit_log` 表定位
- 日志只用于排查，不作为业务数据源；审计信息统一写入数据库 `audit_log` 表
