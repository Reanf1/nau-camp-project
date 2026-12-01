# 可回查原文的会议纪要与多源决策工作台（nau-camp-project）

面向团队日常会议整理与项目推进的本地工作台，解决「逐字稿太长看不清定了什么、谁要做什么、整理错了不好核对和保存」的核心痛点。

当前仓库已完成 **阶段一（赛题 T1：会议纪要与行动项提取助手）** 完整开发与实机验收，前后端全链路真实跑通（支持 SQLite 零配置启动与 MySQL 8.0 兼容），阶段二（T2 项目多轮追踪）与阶段三（T3 多源决策分析）按 PRD 规划分阶段推进。

---

## 核心功能（阶段一 / T1 已完成）

- **会议录入与快速提取**：支持粘贴逐字稿或上传 UTF-8 `.txt` 文件；点击「提取信息」以免思考模式快速抽取会议主题、会议时间（日期 + 整点）与参会人；内置日期与整点一体化弹窗选择器，支持列表搜索、编辑主题与二次确认软删除。
- **结构化纪要提取与确定性核对**：遵循「模型做自然语言语义理解，程序做确定性核对」原则，自动提炼四大板块——**会议摘要**、**已确定结论**、**行动项清单**（含任务内容、负责人、单栏截止时间、任务状态）、**待确认事项**（按类型颜色区分待确认结论 / 待确认议题 / 待确认行动项）。缺失负责人/截止时间明确标为「未提及」或「待确认」，拦截凭空编造人名、编造数字、否定翻转与未拍板结论误晋升。
- **原文溯源与防嵌套高亮**：点击任意「查看出处 · 第 N 段」精准滚动并暖黄高亮对应版本原文；会议摘要支持悬停子句预览与点击锁定；下方卡片仅高亮外围边框，避免编辑态出现黄色嵌套；按完整 Unicode 码点切片，含 emoji 与生僻字不错位。
- **人工校对闭环与防误操作**：默认只读展示，支持新增/编辑/删除/确认卡片、待确认卡「保留待确认」或转正、手动绑定/解绑原文出处；「本次修改记录」预览草稿差异、「保存修改」带乐观锁（`revision_no`）防并发覆盖；修改事项保存后不自动重写摘要，而是展示琥珀色「摘要待同步」提醒条。
- **分项重新生成与原文多版本**：顶栏「重新生成 ▾」支持按需选择**「重新生成摘要」「重新生成事项」「重新生成全部」**（均支持填写可选补充提示）；修改原文后保留历史版本，点击旧纪要出处或绑定出处时自动切回对应版本原文。
- **审计留痕与三格式导出**：按每次保存独立成卡展示「历史修改记录」（不暴露原始 JSON）；支持导出已保存纪要为可读的 **Word（`.docx`）**、**Excel（`.xlsx`，4 张工作表）** 与 **Markdown（`.md`）**，统一按 `YYYY-MM-DD_会议主题` 命名。

---

## 技术栈与环境要求

| 层级 | 技术选型 |
| --- | --- |
| **前端** | Vue 3 + TypeScript + Vite 8 + Element Plus |
| **后端** | FastAPI + Pydantic v2 + SQLAlchemy 2.0 + `openai` SDK + `python-docx` + `openpyxl` |
| **数据库** | 默认本地 SQLite（WAL 模式，免配置自动建表迁移），兼容 MySQL 8.0 |
| **模型接入** | 支持任意 OpenAI 兼容接口（如阿里云百炼、DeepSeek 等），内置 `mock` 离线模式 |

- **Python**：`3.11+`（推荐 `3.12` / `3.13`）
- **Node.js**：`20.19+` 或 `22 LTS`

---

## 快速启动

### 方式一：Windows 一键脚本

1. **安装依赖并生成环境模板**：
   ```bat
   scripts\setup.bat
   ```
   脚本会自动创建 `backend\.venv`、安装后端依赖、复制 `backend\.env.example` 为 `backend\.env`（若不存在），并安装前端 `node_modules`。
2. **配置模型 API Key（可选）**：
   编辑 `backend\.env`（详见下方配置说明；不填 Key 默认以 `mock` 模式运行）。
3. **一键启动前后端**：
   ```bat
   scripts\start.bat
   ```

### 方式二：macOS / Linux 手动启动

```bash
# 1. 后端初始化与启动
cd backend
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp -n .env.example .env   # 按需编辑 .env 填写 API Key
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 2. 另开终端启动前端
cd frontend
npm install
npm run dev
```

启动成功后访问：
- **前端工作台**：`http://127.0.0.1:5173`
- **后端健康检查**：`http://127.0.0.1:8000/health`
- **OpenAPI 接口文档**：`http://127.0.0.1:8000/docs`

---

## 模型配置说明（`backend/.env`）

默认配置为 `LLM_MODE=mock`（离线可跑通全流程与单测）。接入真实大模型时，修改 `backend/.env`（参考 [backend/.env.example](backend/.env.example)）：

```dotenv
LLM_MODE=openai
LLM_PROVIDER=dashscope
LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
DASHSCOPE_API_KEY=填写你自己的真实APIKey
LLM_MODEL=deepseek-v4.1-flash
LLM_ENABLE_THINKING=false
LLM_TEMPERATURE=0.2
```

- 如需切换其他 OpenAI 兼容服务（如 DeepSeek / OpenAI / 本地 Ollama），修改 `LLM_PROVIDER`、`LLM_BASE_URL`、`LLM_API_KEY` 与 `LLM_MODEL` 即可。
- 如需切换 MySQL 8.0，修改 `DATABASE_URL=mysql+pymysql://user:pass@127.0.0.1:3306/peixun?charset=utf8mb4`（启动时自动建表与迁移）。
- **安全提醒**：`backend/.env`、`backend/peixun.db*`、`logs/*.log` 均已加入 `.gitignore`，严禁将个人密钥或未脱敏数据提交到代码仓库。

---

## 脱敏测试样例与快速体验

项目根目录的 [samples/](samples/README.md) 提供了 3 份可直接上传的脱敏会议逐字稿：

1. [01_筹备讨论_常规与多任务.txt](samples/01_筹备讨论_常规与多任务.txt)：常规多方筹备会，覆盖多人协作、跨轮指派、排除特定人员与相对时间换算；
2. [02_版本复盘_中英混排与排除.txt](samples/02_版本复盘_中英混排与排除.txt)：中英文混排研发复盘会，覆盖数字指标、引导语过滤、缺截止时间与负责人待定；
3. [03_评优研讨_纯讨论无待办.txt](samples/03_评优研讨_纯讨论无待办.txt)：纯讨论无待办会议，覆盖 0 行动项展示与带补充提示的分项重新生成。

推荐 3 分钟体验路径：打开前端 → 点击「新建会议」→ 切换「上传 .txt」选择样例 → 点击「提取信息」→「创建并生成纪要」→ 点击「查看出处 · 第 N 段」验证高亮定位 → 编辑卡片保存观察「摘要待同步」提示 → 点击「重新生成 ▾ → 重新生成摘要」→ 点击「导出 ▾」下载 Word / Excel / Markdown。

---

## 自动化测试验证

```bash
# 后端全量测试（360 项）
cd backend && .venv/bin/python -m pytest -q

# 前端类型检查、构建与单测（41 项）
cd frontend && npm run type-check && npm run build && node --test tests/stage1.test.mjs
```

---

## 项目结构与核心文档

```text
nau-camp-project/
├── backend/                  # FastAPI 后端服务（api / services / models / schemas / core / db）与 360 项 pytest
├── frontend/                 # Vue 3 + TypeScript 前端工作台与 41 项单测
├── db/                       # SQLite / MySQL 8.0 兼容建表脚本 schema.sql
├── samples/                  # 3 份脱敏 UTF-8 .txt 测试样例与说明
├── docs/
│   ├── PRD.md                # 产品需求文档（v3.6）
│   ├── stage1-api.md         # 阶段一 REST API 契约文档
│   ├── stage1-test-report.md # 阶段一完整测试记录（含实机与异常验证）
│   └── ai-collaboration.md   # 一页纸 AI 协作说明
├── logs/                     # 运行日志目录（日志文件不提交）
└── scripts/                  # Windows 一键初始化与启停脚本（setup.bat / start.bat）
```

- [产品需求文档（PRD v3.6）](docs/PRD.md)
- [阶段一接口文档](docs/stage1-api.md)
- [阶段一测试记录](docs/stage1-test-report.md)
- [一页纸 AI 协作说明](docs/ai-collaboration.md)
- [脱敏测试样例目录](samples/README.md)
