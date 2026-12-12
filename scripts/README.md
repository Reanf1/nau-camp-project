# scripts —— 初始化与启停脚本

提供 Windows 批处理（`setup.bat`、`start.bat`）与 macOS / Linux 启动脚本（`start.sh`），不含业务逻辑；支持默认端口与自定义端口启动，停止旧服务前会同时核验**本仓库根目录归属**与**具体服务入口（`uvicorn app.main:app` / `run.py` 或 `vite`）**，不会误杀同仓库的 `pytest` 或外部程序。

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

- **严格归属与服务入口校验后停止**：核验 `.run\*.pid` 与目标端口监听进程既属于本项目根目录（`%ROOT%`），又匹配对应服务入口（后端 `uvicorn ... app.main:app` / `run.py`，前端 `vite`），绝不因泛化的 `python`/`node` 名称误停测试脚本或其他项目进程；若端口被外部程序占用，直接报错提示占用进程并退出。
- **代理端口联动**：启动前端时传入 `VITE_API_PROXY_TARGET=http://127.0.0.1:<后端端口>`，使 [vite.config.ts](../frontend/vite.config.ts) 准确代理到对应后端实例。
- **双端就绪探测**：依次验证后端 `/api/v1/time`、前端首页 `/` 与经前端代理的 `/api/v1/time` 均返回 `200`。

## macOS / Linux：首次安装与 `start.sh` 一键启动

系统前置依赖：`bash`、`lsof`、`curl`、Python `3.11+`、Node.js `20.19+` 或 `22.12+`（推荐 Node 24）。

1. **首次克隆后初始化环境**（仅首次需要）：
   ```bash
   (cd backend && python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt && cp -n .env.example .env)
   (cd frontend && npm ci)
   ```
2. **一键启动或重启服务**：
   ```bash
   chmod +x scripts/start.sh
   ./scripts/start.sh              # 默认 8000 / 5173
   ./scripts/start.sh 8001 5174    # 自定义后端与前端端口
   ```

以独立会话方式在后台启动前后端（绑定 `0.0.0.0`），具备虚拟环境与 `node_modules` 检查、Node 版本校验、进程根目录+服务入口双重核验、`VITE_API_PROXY_TARGET` 联动与代理就绪检查。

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
