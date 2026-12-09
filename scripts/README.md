# scripts —— 初始化与启停脚本

提供 Windows 批处理（`setup.bat`、`start.bat`）与 macOS / Linux 启动脚本（`start.sh`），不含业务逻辑；支持默认端口与自定义端口启动，停止旧服务前会核验进程归属，不会误杀无关程序。

## Windows：`setup.bat` 初始化环境

```bat
scripts\setup.bat            :: 只装依赖
scripts\setup.bat build      :: 装依赖并构建前端
```

依次执行：
1. 检查 Python 3.11+（优先 `py -3`，其次 `python`）
2. 不存在时创建 `backend\.venv`
3. 安装 `backend\requirements.txt`（默认源失败自动切清华镜像重试）
4. `backend\.env` 不存在时从 `.env.example` 复制一份
5. 检查 Node.js 版本满足 Vite 8 要求（`20.19+` 或 `22.12+`，推荐 Node 24）
6. 执行 `npm install` 安装前端依赖；传 `build` 参数时额外构建 `frontend\dist`

## Windows：`start.bat` 先停止，再启动

```bat
scripts\start.bat
scripts\start.bat 8001 5174
```

- **严格归属校验后停止**：核验 `.run\*.pid` 与目标端口监听进程的命令行或可执行路径是否属于本项目根目录（`%ROOT%`）且为本项目服务进程，绝不仅凭泛化的 `vite`/`uvicorn` 关键词误杀其他项目进程；若端口被外部程序占用，直接报错提示占用进程并退出。
- **代理端口联动**：启动前端时传入 `VITE_API_PROXY_TARGET=http://127.0.0.1:<后端端口>`，使 [vite.config.ts](../frontend/vite.config.ts) 准确代理到对应后端实例。
- **双端就绪探测**：依次验证后端 `/api/v1/time`、前端首页 `/` 与经前端代理的 `/api/v1/time` 均返回 `200`。

## macOS / Linux：`start.sh` 一键启动

```bash
chmod +x scripts/start.sh
./scripts/start.sh
./scripts/start.sh 8001 5174
```

以独立会话方式在后台启动前后端（绑定 `0.0.0.0`），同样具备 Node 版本校验、进程归属核验、`VITE_API_PROXY_TARGET` 联动与代理就绪检查。

## 进程与产物

| 内容 | 位置 |
| --- | --- |
| 后端 PID | `.run/backend.pid` |
| 前端 PID | `.run/frontend.pid` |
| 后端日志 | `logs/backend.log` |
| 前端日志 | `logs/frontend.log` |
| 前端构建产物 | `frontend/dist` |

`.run/`、`frontend/dist`、`logs/*.log` 均已加入 `.gitignore`。

## Windows 批处理维护约定

- `.bat` 必须保持**纯 ASCII + CRLF + 无 BOM**（仓库根目录 [.gitattributes](../.gitattributes) 已固定 `*.bat text eol=crlf`）。
- 批处理内不要用 `if (...) else (...)` 包住 `call` 或 `npm`，统一使用 `goto` 标签。
- 控制台提示使用英文，避免 `chcp 65001` 下 `cmd.exe` 解析多字节字符错位。
