# frontend —— 前端应用

Vue 3 + TypeScript + Vite + Element Plus 单页应用：展示「AI协同开发实战训练营」首页，并通过后端接口获取、显示服务器当前时间。

> 状态：最小可运行版本（单页布局 + 时间接口），路由、会议列表与纪要编辑器待补。

## 命令

```powershell
npm install          # 安装依赖
npm run dev          # 开发服务器，http://127.0.0.1:5173
npm run build        # vue-tsc 类型检查 + 生产构建，产物在 dist/
npm run type-check   # 只做类型检查
```

## 结构

```text
frontend/
├── index.html             # 挂载点 + 页面标题
├── vite.config.ts         # 5173（strictPort）、监听 0.0.0.0、/api 代理到 8000
├── tsconfig.json
└── src/
    ├── main.ts            # 创建应用，挂 Element Plus（中文 locale）
    ├── App.vue            # 顶栏标题 + 内容区 + 页脚
    ├── api/
    │   ├── client.ts      # axios 实例：统一拆包与报错
    │   └── time.ts        # GET /api/v1/time
    ├── components/
    │   └── CurrentTimePanel.vue  # 时间面板：本地走时 + 30 秒校准
    ├── types/index.ts     # 与后端接口对应的 TS 类型
    ├── styles/main.css    # 布局、配色与响应式
    └── vite-env.d.ts
```

## 页面

单页布局，三块：

| 区块 | 内容 |
| --- | --- |
| 顶栏 | `AI协同开发实战训练营` 标题、技术栈副标题、右侧标签 |
| 主区 | 时间面板：`HH:mm:ss` 大字 + 日期星期 + 接口/时区标签 + 刷新按钮 |
| 页脚 | 接口说明 |

## 时间是怎么来的

1. 进入页面调用 `GET /api/v1/time`，拿到 `{ iso, date, time, timestamp, timezone }`
2. 以后端时间戳为基准，本地每秒推进一秒（避免每秒打一次接口）
3. 每 30 秒重新请求一次做校准，也可以点「刷新」手动对齐
4. 接口失败时面板下方显示错误提示与排查建议，已有数据不会被清空

## 约定

- 代理：开发期 `/api` 由 Vite 代理到 `http://127.0.0.1:8000`，代码里只写相对路径，不写死域名
- 端口：`strictPort: true`，5173 被占用直接启动失败，避免局域网地址对不上
- 拆包：`api/client.ts` 拦截器把 `{code, message, data}` 拆成 `data`，业务代码直接拿对象
- 报错：非 0 的 `code` 与网络异常都在拦截器里统一抛 `Error`，页面只负责展示
- 类型：`src/types` 与后端 `backend/app/schemas` 保持同步，改接口两边一起改
- Element Plus 目前是整包引入（`app.use(ElementPlus)`），体积偏大；后续可改按需引入
