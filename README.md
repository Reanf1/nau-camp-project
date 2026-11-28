# 可追溯的会议纪要与多源决策工作台（nau-camp-project）

面向团队日常会议与项目推进的轻量级本地工作台，解决“会议逐字稿太长看不清结论与待办、多轮会议任务变动难追踪、多份资料口径冲突难判断”的核心痛点。

当前仓库已完成基础骨架搭建与产品需求文档（PRD v2.3）定稿，按三阶段渐进式迭代开发。

## 三阶段功能规划

- **阶段一：单场会议纪要与行动项**
  - 原文清洗、多版本管理与按句字符定位
  - 自动提炼会议摘要、已确定结论、待确认议题与行动项三要素（缺失信息明确标为“待确认”或“未提及”）
  - 点击结论/行动项精准高亮对应原文版本，支持人工修改保存、二次确认改稿覆盖重生成、历史重开及 Word / Excel / Markdown 三格式导出
- **阶段二：项目多轮会议与任务追踪**
  - 项目内沉淀多场历史会议与统一任务清单
  - 短音频上传与云端 ASR 语音转文字、播放核对与人工改错确认
  - 跨会议差异比对生成更新建议，经人工勾选确认后统一更新并保留修改前后快照与来源会议
- **阶段三：多源决策分析与语音问答**
  - 在决策主题下管理 3–5 份关联材料（一键导入已保存纪要快照，或粘贴/上传 `.txt` / `.md` / `.docx` / `.xlsx` / `.pdf`）
  - 文字提问与按住说话单轮语音提问（提交前可手动改字）
  - 输出五段式分析（核心事实、支持依据、冲突点、前置缺口、建议下一步），支持材料历史版本回跳与云端 TTS 语音朗读

## 技术栈

| 层级 | 技术选型 |
| --- | --- |
| **前端** | Vue 3 + TypeScript + Vite 8 + Element Plus |
| **后端** | FastAPI + Pydantic v2 + SQLAlchemy 2.0 |
| **数据存储** | 默认 SQLite 零配置启动，兼容 MySQL 8.0 |
| **AI 与语音** | OpenAI 兼容 LLM、独立配置的云端 ASR / TTS（均支持 `mock` 离线模式） |

## 环境要求

- **Python**：`3.11+`（推荐 `3.12`）
- **Node.js**：`20.19+` 或 `22 LTS`

## 快速开始（Windows）

### 1. 初始化依赖与环境配置

```bat
scripts\setup.bat
```

脚本会自动创建 `backend\.venv`、安装后端 Python 依赖、若缺少 `backend\.env` 则从 `backend\.env.example` 复制模板，并安装前端 `node_modules`。

### 2. 配置 API Key（可选）

默认运行在 `mock` 模式，无需密钥即可启动验证基础链路。如需接入真实大模型及云端语音服务，请编辑 `backend\.env`（参考 [backend/.env.example](backend/.env.example)）：

- `LLM_MODE=openai` 并填写 `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL`
- `ASR_MODE=cloud` 并填写 `ASR_BASE_URL`、`ASR_API_KEY`、`ASR_MODEL`
- `TTS_MODE=cloud` 并填写 `TTS_BASE_URL`、`TTS_API_KEY`、`TTS_MODEL`、`TTS_VOICE`

> 注意：`backend\.env` 已加入 `.gitignore`，切勿将真实密钥提交到代码仓库。

### 3. 一键启动前后端

```bat
scripts\start.bat
```

启动成功后可访问：
- 前端页面：`http://127.0.0.1:5173`
- 后端接口文档：`http://127.0.0.1:8000/docs`
- 当前骨架时间接口：`http://127.0.0.1:8000/api/v1/time`

## 目录结构

```text
nau-camp-project/
├── backend/              # FastAPI 后端服务与 pytest 测试
│   ├── app/              # 后端应用主体（api / services / models / schemas / core / db）
│   ├── tests/            # 自动化测试用例
│   ├── requirements.txt  # Python 依赖清单
│   ├── run.py            # 统一启动入口
│   └── .env.example      # 脱敏环境变量模板
├── frontend/             # Vue 3 + TypeScript 前端应用
├── db/                   # 数据库说明与 MySQL 建表脚本
├── docs/                 # 文档目录
│   ├── PRD.md            # 产品需求文档（v2.3）
│   └── 材料/              # 项目原始资料与环境导览文档
├── logs/                 # 运行日志目录（日志文件不提交）
└── scripts/              # Windows 初始化与启停脚本（setup.bat / start.bat）
```

## 相关文档

- [产品需求文档（PRD v2.3）](docs/PRD.md)
- [后端应用说明](backend/app/README.md)
- [前端应用说明](frontend/README.md)
- [数据库设计说明](db/README.md)
- [启停脚本说明](scripts/README.md)
- [项目原始资料目录](docs/材料/)
