# scripts —— 初始化与启停脚本

两个纯 CMD 批处理，双击或在命令行里执行都行，不含业务逻辑；业务代码改动不需要动这里。

> 状态：`setup.bat`、`start.bat` 已实现；`stop.bat`、`init-db.bat`、`test.bat`、`verify-live.bat` 待补。

## setup.bat：初始化环境

```bat
scripts\setup.bat            :: 只装依赖
scripts\setup.bat build      :: 装依赖并构建前端
```

依次做六件事：

1. 找 Python（优先 `py -3`，其次 `python`），找不到直接报错
2. `backend\.venv` 不存在时创建虚拟环境
3. `pip install -r requirements.txt`；默认源失败会自动切清华镜像重试一次
4. `backend\.env` 不存在时从 `.env.example` 复制一份
5. `npm install` 安装前端依赖
6. 只有传了 `build` 参数时才执行 `npm run build`，产物在 `frontend\dist`

重复执行是安全的：已有的 venv、node_modules 都不会重建或删除。

## start.bat：先停止，再启动

```bat
scripts\start.bat
scripts\start.bat 8001 5174
```

三个阶段：

1. **停止** 按 `.run\backend.pid`、`.run\frontend.pid` 杀进程树；再按端口兜底清理；确认端口真正释放才继续
2. **启动** 后端 `uvicorn app.main:app`、前端 `npm run dev`，各自在最小化窗口里运行，输出追加进 `logs\`
3. **就绪** 轮询后端 `/api/v1/time` 与前端首页，都通过后才打印访问地址；失败会打印日志尾部

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| 第 1 个 | 8000 | 后端端口 |
| 第 2 个 | 5173 | 前端端口 |

脚本会打开两个最小化窗口 `peixun-backend` / `peixun-frontend`，服务就在里面跑；关掉窗口或再次执行脚本都会先停止服务。

## 进程与产物

| 内容 | 位置 |
| --- | --- |
| 后端 PID | `.run\backend.pid`，记录真正监听端口的 python 进程 |
| 前端 PID | `.run\frontend.pid`，记录真正监听端口的 node 进程 |
| 后端日志 | `logs\backend.log` |
| 前端日志 | `logs\frontend.log` |
| 前端构建产物 | `frontend\dist`，由 `setup.bat build` 生成 |

`.run\`、`frontend\dist`、`logs\*.log` 都在 `.gitignore` 里。

## 编码约定（都是踩过的坑）

- `.bat` 必须**纯 ASCII + CRLF + 无 BOM**
  - 文件里写中文再配合 `chcp 65001`，cmd.exe 按字节解析会错位，把后面的注释行当成命令执行
  - 本项目就因此触发过 `Maximum setlocal recursion level reached` 的无限递归
- 批处理里不要用 `if (...) else (...)` 包住 `call` 或 `npm`，统一改成 `goto` 标签，行为才稳定
- 不要 `echo %cmdcmdline%`：命令行里的 `<` `>` 会被当成重定向
- 控制台提示一律用英文；中文只出现在日志和网页里

## 待补

`stop.bat`（只停不起）、`init-db.bat`（建 MySQL 库表）、`test.bat`（跑 pytest）、`verify-live.bat`（HTTP 端到端验证）。
