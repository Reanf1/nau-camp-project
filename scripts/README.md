# 安装、启动与停止

以下命令在仓库根目录执行。首次使用先看[环境要求和模型配置](../README.md)。默认后端端口 8000，前端 5173。两端监听 `0.0.0.0`，仅在可信网络运行。

## 安装一次

| 系统 | 操作 |
| --- | --- |
| Windows | 在命令提示符运行 `scripts\setup.bat`。加参数 `build` 可同时验证前端构建。 |
| macOS / Linux | 按[首次安装步骤](../README.md)创建 `backend/.venv`、安装 Python 依赖、复制空密钥模板并执行 `npm ci`。还需 Bash、curl 和 lsof。 |

Windows 安装脚本优先使用 `py -3`，找不到启动器时才使用 `python`。首次安装前，请确认选中的 Python 版本至少为 3.11。如果已安装 3.13，但 `py -3 --version` 仍显示 3.10，可以先在同一个 CMD 窗口运行 `set PY_PYTHON3=3.13`。

脚本会复用已有的虚拟环境和本机配置。首次安装时，它会创建虚拟环境，安装后端依赖，再从模板生成 `backend/.env`。如果默认软件源不可用，脚本会换用镜像重试。脚本检查 Node.js 版本后，会在前端目录执行 `npm install`。

## 启动或重启

| 系统 | 默认端口 | 自选端口，后端在前 |
| --- | --- | --- |
| Windows | `scripts\start.bat` | `scripts\start.bat 8001 5174` |
| macOS / Linux | `bash scripts/start.sh` | `bash scripts/start.sh 8001 5174` |

1. 脚本检查当前目录的旧进程编号和所选端口。只对识别为本项目后端或 Vite 开发服务的进程执行停止。构建、语法检查和测试命令不应被当成开发服务。
2. 启动后端，探测 `/api/v1/time`。再把后端地址传给前端的 `VITE_API_PROXY_TARGET`，检查首页和通过前端代理访问的时间接口。
3. 看到两端就绪后打开脚本打印的工作台地址。默认是 [http://127.0.0.1:5173](http://127.0.0.1:5173/)。两端在后台运行，关闭网页不等于停止服务。

**同一目录换端口也会检查原 PID。** 想同时保留日常服务和验收服务，请用独立目录、临时数据库与独立存储，另选一对空闲端口。端口被其他程序占用时，先核对提示，避免强制结束不明进程。

## 停止和排查

- Windows 可在对应的 `peixun-backend` 和 `peixun-frontend` 控制台按 Ctrl+C。如需通过任务管理器停止，先按下表核对 PID 和路径。
- macOS / Linux 可从项目根目录运行下面两行，检查命令与目录。确认两者属于本目录的服务后，对核实过的进程使用 `kill 进程号` 正常停止。PID 文件可能过期，切勿直接照搬其中的数字。

```bash
ps -p "$(cat .run/backend.pid)" -o pid=,command=
ps -p "$(cat .run/frontend.pid)" -o pid=,command=
```

| 文件 | 用途 |
| --- | --- |
| `.run/backend.pid`、`.run/frontend.pid` | 两个监听进程的编号 |
| `logs/backend.log`、`logs/frontend.log` | 启动、请求和构建日志，见[日志排查](../logs/README.md) |
| `frontend/dist/` | 前端构建产物，开发启动不依赖此目录 |

## 维护脚本

Windows 批处理使用 ASCII、CRLF、无 BOM，控制台提示用英文。避免用 `if (...) else (...)` 包住 `call` 或 `npm`，保持现有标签跳转写法。行尾约定见 [.gitattributes](../.gitattributes)。

改动后用含中文和空格的项目路径试启动、重启和代理访问。用模拟命令核对同名前缀的其他目录、`python -m py_compile`、`node --check` 和 `vite --mode test build`，测试判断时不要向模拟进程发信号。
