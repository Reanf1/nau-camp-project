# 用请求编号排查问题

先记下出错时间、操作和页面返回的 `trace_id`。JSON 响应也会在 `X-Trace-Id` 头返回同一编号。导出文件、录音回听和朗读音频直接返回字节，请看响应头。

| 文件 | 能查到什么 |
| --- | --- |
| `logs/backend.log` | 启动与迁移信息，请求方法、路径、状态、耗时、追踪编号以及服务异常 |
| `logs/frontend.log` | [启动脚本](../scripts/README.md)运行 Vite 时的输出、编译和代理错误 |

启动脚本会创建并追加日志。单独手动运行 Vite 或 Uvicorn 时也请看当前终端。模型调用记录保存在 `llm_call_log`，编辑审计保存在 `audit_log`。台账历史以项目事件为准。

## 按请求查找

从仓库根目录执行。把示例中的编号换成出错请求的实际值。Web 端一次操作可能触发多次 HTTP 请求，后台任务编号和单次请求的追踪编号需要分开记录。

### macOS / Linux

```bash
grep -F 'trace_id=a1b2c3d4e5f6' logs/backend.log
tail -n 50 logs/backend.log
tail -n 50 logs/frontend.log
```

### Windows PowerShell

```powershell
Select-String -Path .\logs\backend.log -SimpleMatch 'trace_id=a1b2c3d4e5f6' -Encoding utf8
Get-Content .\logs\backend.log -Tail 50 -Encoding utf8
Get-Content .\logs\frontend.log -Tail 50 -Encoding utf8
```

## 区分常见错误

- 页面打不开，先看前端端口和代理，再检查后端 `/health` 与数据库状态。
- 录音或生成失败，先看任务队列里的具体错误。转写、文本生成与朗读有各自的模式和配额，参见[配置模板](../backend/.env.example)。
- 旧页保存收到 409，按页面提示读最新版本。不要靠重复提交旧请求强行覆盖。
- 保留排查需要的最少信息。日志可能包含文件名、内部路径或业务内容，分享前先脱敏。不要粘贴密钥、配置文件、完整会议内容或用户数据库。运行日志不提交，清理前先停止相关服务。
