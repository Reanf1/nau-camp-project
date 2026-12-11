# 可回查原文的会议纪要与多源决策工作台（nau-camp-project）

面向团队日常会议整理与项目推进的本地工作台，解决「逐字稿太长看不清定了什么、谁要做什么、整理错了不好核对和保存」的核心痛点。

当前版本为 **PRD v3.9**。**阶段一（单场会议纪要）、阶段二（录音校对、跨会议项目跟进与后台任务队列）与阶段三（多源决策分析与全双工实时语音问答）已全部开发并完成双线独立验收**。

---

## 核心功能（阶段一 / T1 已完成）

- **会议录入与快速提取**：支持粘贴逐字稿、上传 UTF-8 `.txt` / Word `.docx` 或上传录音转写校对。点击「提取信息」以免思考模式抽取会议主题、精确到分钟的会议时间（`YYYY-MM-DDTHH:mm`）与参会人（保留已手填时间，有冲突时提供一键采用）；内置日期与时分一体化弹窗选择器（支持先选小时再选分钟或直接输入如 `23:34`），支持列表搜索、编辑主题与二次确认软删除。
- **结构化纪要提取与确定性核对**：遵循「模型做自然语言语义理解，程序做确定性核对」原则，自动提炼四大板块——**会议摘要**、**已确定结论**、**行动项清单**（含任务内容、负责人、单栏截止时间、任务状态）、**待确认事项**（按类型颜色区分待确认结论 / 待确认议题 / 待确认行动项）。缺失负责人/截止时间明确标为「未提及」或「待确认」，拦截凭空编造人名、编造数字、否定翻转与未拍板结论误晋升。
- **原文溯源与防嵌套高亮**：点击任意「查看出处 · 第 N 段」精准滚动并暖黄高亮对应版本原文；会议摘要支持悬停子句预览与点击锁定；下方卡片仅高亮外围边框，避免编辑态出现黄色嵌套；按完整 Unicode 码点切片，含 emoji 与生僻字不错位。
- **人工校对闭环与防误操作**：默认只读展示，支持新增/编辑/删除/确认卡片、待确认卡「保留待确认」或转正、手动绑定/解绑原文出处；「本次修改记录」预览草稿差异、「保存修改」带乐观锁（`revision_no`）防并发覆盖；修改事项保存后不自动重写摘要，而是展示琥珀色「摘要待同步」提醒条。
- **分项重新生成与原文多版本**：顶栏「重新生成 ▾」支持按需选择**「重新生成摘要」「重新生成事项」「重新生成全部」**（均支持填写可选补充提示）；修改原文后保留历史版本，点击旧纪要出处或绑定出处时自动切回对应版本原文。
- **审计留痕与三格式导出**：按每次保存独立成卡展示「历史修改记录」（不暴露原始 JSON）；支持导出已保存纪要为可读的 **Word（`.docx`）**、**Excel（`.xlsx`，4 张工作表）** 与 **Markdown（`.md`）**，统一按 `YYYY-MM-DD_会议主题` 命名。

## 阶段二 · 录音校对与项目跟进

- **录音转写、长会议与后台任务队列**：新建会议与编辑原文均支持「粘贴文本 / 上传文档 / 上传录音」，上传前进行格式与文件头/内容深度校验（拦截伪装音频、截断 WAV、二进制伪装 TXT 与损坏 DOCX）。默认支持最大 **100 MiB、60 分钟**会议录音，录音转写、纪要生成与 AI 归属建议均接入后台任务队列（顶栏「任务队列」查看活跃数量、分段进度、失败重试与跳转回原会议，切页不丢任务）。录音支持百炼云端文件转写与声学说话人分离，支持逐段核听（播完单句自动暂停）、多次替换说话人到原文及已保存录音的「查看/重校原录音」。
- **会议内一步归属写入与失源处置**：在会议详情「事项归属」页签中，可对正式结论与行动项选择归入已有项目、新建项目或暂不归属，并按「写入方式 | 目标结论/任务」直接新建或更新项目条目（支持结论关联推进已有任务），支持冷启动与存量项目的 AI 归属建议。点击「查看出处」在当前页侧边原文栏直接高亮定位，确认归属后一次原子写入项目台账并生成项目历史。若修改原文并重新生成纪要导致项目内已有条目失去原纪要来源，项目详情与事项归属页均会逐条提示，支持一键「保留」或「撤回」并写入项目历史。
- **修改会议日期的相对期限提醒**：修改会议日期后，纪要正文自动核对依赖相对时间表达式（如「下周五」「明天」）的行动项并展示原话、当前截止时间与按新日期推算的建议时间，支持定位编辑或关闭提醒，不自动覆盖原文与已确认卡片。
- **按会议时间截断的项目进度**：会议详情「项目进度」页签严格按 `(会议时间, 会议 ID)` 截断，纯只读展示「截止本次会议前的项目发展（相关会议、结论变化、任务变化）」与「本场会议带来的变化」，不受后续会议或项目页人工编辑影响。
- **以项目为中心的 4 页签台账与并发保护**：项目详情提供 `基本情况 | 结论 | 任务 | 修改历史` 四个平级页签。任务支持 `进行中 / 已完成 / 未开始 / 已取消` 四种状态并按该顺序展示；点击任意结论或任务可展开查看其跨会议完整发展过程；支持项目内手动新增/修改/删除任务与结论（编辑带 `expected_revision` 乐观锁与冲突合并提示，配合未保存离开保护），以及手动关联/移除会议。
- **T1 与 T2 清晰边界**：T2 项目变化不再反向改写 T1 会议纪要与导出（T1 卡片仅只读展示关联项目的最新进展）。删除项目保留原会议与纪要；移除关联或删除会议会撤回该场会议产生的任务与结论，在项目修改历史条目下逐项展示被删除或恢复的字段变化，且移除最后一场关联会议后项目继续保留。

## 阶段三 · 多源决策分析与全双工实时语音问答

- **独立的多源材料管理（3–5 份，锁定版本）**：无需依赖 T2 项目台账，支持一键导入已保存的 T1 会议纪要（源纪要更新后提醒一键同步）、在线粘贴文本以及上传 `.txt` / `.md` / `.docx` / `.xlsx`（自动读取公式计算缓存值与百分比格式）/ `.pdf`（按页提取带 `[第 N 页]`，加密/损坏/纯扫描件返回 `42214` 提示）。满 5 份仍支持编辑、重传与同步，材料编辑带 `expected_version` 乐观锁防并发覆盖；归档或改版后历史分析依然永久回查分析时锁定的历史版本。
- **五步多源研判与五项确定性保护**：由 `deepseek-v4.1-flash-1017` 后台流式研判并按阶段展示进度（`整理材料 → 模型分析 → 核对出处`，绝不提前泄露未核对草稿），固定输出五段结构化卡片：**综合判断与下一步建议（区分「推断」与「建议」）、核心事实（标「客观事实」）、支持依据、双边冲突点（左右对照不同材料原话）、前置缺失条件**。后端逐条核验码点出处与双边跨材料证据，剔除假出处进提醒并在撑不起原结论时自动标为「依据不足」；`request_id` 严格防重，分析期间材料变动触发 `40904` 拦截旧结果。
- **短音频提问、答案朗读（TTS）与全双工实时语音（`qwen-audio-3.1-realtime-flash`）**：
  - 支持打字提问与「上传短音频提问」（云端 ASR 转写自动去除说话人前缀并回填输入框，人工改字后再提交）；
  - 已发布答案支持点击「语音朗读」（阿里云百炼 `qwen3-tts-flash` + 本地哈希缓存 + 播放/暂停/停止，朗读失败不影响看文字与出处）；
  - 内置基于 `qwen-audio-3.1-realtime-flash` 的 **WebSocket 全双工实时语音对话**：支持声学静音判停（可调静音时长 `silence_duration_ms`）、智能语义判停与手动按键发送，支持播报中途插话三步打断（上游 `response.cancel` + 立即清空本地 24kHz PCM 队列 + 同步已播进度），并在语音提问时通过 `analyze_topic_materials` 工具调用触发后台严谨多源研判，正式五段卡片即时落库渲染、语音同步自然播报。


---

## 技术栈与环境要求

| 层级 | 技术选型 |
| --- | --- |
| **前端** | Vue 3 + TypeScript + Vite 8 + Element Plus |
| **后端** | FastAPI + Pydantic v2 + SQLAlchemy 2.0 + `openai` SDK + `websockets` + `python-docx` + `openpyxl` + `pypdf` |
| **数据库** | 默认本地 SQLite（WAL 模式，免配置自动建表迁移），兼容 MySQL 8.0 |
| **模型接入** | 支持任意 OpenAI 兼容接口（如阿里云百炼、DeepSeek 等），内置 `mock` 离线模式 |

- **Python**：`3.11+`（推荐 `3.12` / `3.13`）
- **Node.js**：Vite 8 要求 `20.19+` 或 `22.12+`（前端单测需 `22.18+`，推荐 Node.js 24）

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

### 方式二：macOS / Linux 一键或手动启动

```bash
# 一键启动（默认 8000 / 5173，也支持 ./scripts/start.sh 8001 5174）
./scripts/start.sh

# 或分步手动初始化与启动
cd backend && python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt
cp -n .env.example .env   # 按需编辑 .env 填写 API Key
.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
# 另开终端
cd frontend && npm install && npm run dev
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
LLM_MODEL=deepseek-v4.1-flash-1017
LLM_ENABLE_THINKING=false
LLM_TEMPERATURE=0.2
ASR_MODE=cloud
ASR_PROVIDER=dashscope
ASR_MODEL=qwen-audio-3.1-asr-flash-filetrans
TTS_MODE=cloud
TTS_PROVIDER=dashscope
TTS_MODEL=qwen3-tts-flash
TTS_VOICE=Cherry
REALTIME_VOICE_MODE=cloud
REALTIME_VOICE_PROVIDER=dashscope
REALTIME_VOICE_MODEL=qwen-audio-3.1-realtime-flash
REALTIME_VOICE_VOICE=longanqian_v3.1
```

- 录音默认也可使用离线模拟。上例开启百炼文件转写和声学说话人分离。浏览器按服务下发的限制校验录音，默认最大 **100 MiB、最长 3600 秒（60 分钟）**。
- 如需切换其他 OpenAI 兼容服务（如 DeepSeek / OpenAI / 本地 Ollama），修改 `LLM_PROVIDER`、`LLM_BASE_URL`、`LLM_API_KEY` 与 `LLM_MODEL` 即可。
- 如需切换 MySQL 8.0，修改 `DATABASE_URL=mysql+pymysql://user:pass@127.0.0.1:3306/peixun?charset=utf8mb4`（启动时自动建表与迁移）。
- **安全提醒**：`backend/.env`、`backend/peixun.db*`、`logs/*.log` 均已加入 `.gitignore`，严禁将个人密钥或未脱敏数据提交到代码仓库。

---

## 脱敏测试样例与快速体验

项目根目录的 [samples/](samples/README.md) 提供了阶段一、阶段二与阶段三的全套脱敏样例：

- **阶段一单场样例（3 份 `.txt`）**：[01_筹备讨论_常规与多任务.txt](samples/01_筹备讨论_常规与多任务.txt)、[02_版本复盘_中英混排与排除.txt](samples/02_版本复盘_中英混排与排除.txt)、[03_评优研讨_纯讨论无待办.txt](samples/03_评优研讨_纯讨论无待办.txt)；
- **阶段二多轮推进样例（4 份连续会议 `.txt`）**：[04_多项目立项启动会.txt](samples/04_多项目立项启动会.txt) → [05_多项目进度同步与合规启动会.txt](samples/05_多项目进度同步与合规启动会.txt) → [06_三项目联合周例会.txt](samples/06_三项目联合周例会.txt) → [07_阶段复盘与收官推进会.txt](samples/07_阶段复盘与收官推进会.txt)（覆盖 3 个项目、9 项任务从立项到完成/延期/取消的完整演进）；
- **阶段二双人短录音样例**：[08_短录音示例_双人核听.wav](samples/08_短录音示例_双人核听.wav)（8.35 秒合成双人普通话，用于体验录音转写、逐段核听与批量替换说话人）；
- **阶段三多源决策与语音问答样例**：[09_T3客户上线需求说明.md](samples/09_T3客户上线需求说明.md)、[10_T3研发排期与资源评估.md](samples/10_T3研发排期与资源评估.md)、[11_T3交付清单与验收条件.txt](samples/11_T3交付清单与验收条件.txt) 与 [12_T3语音提问示例_两周上线.wav](samples/12_T3语音提问示例_两周上线.wav)（覆盖两周 vs 三周工期冲突、缺失验收条件、短音频改字提问、TTS 朗读与全双工实时语音打断）。

完整体验路径见 [samples/README.md](samples/README.md)。

---

## 自动化测试验证

后端测试使用 `/tmp` 隔离数据库，前端单测使用模拟服务响应；并已完成主控 + 独立 Codex 双线真实云端与真实无头 Edge 浏览器三分辨率回归验收（覆盖 T1 单场纪要、T2 多轮项目台账与后台队列、T3 多源冲突研判、TTS 缓存朗读与 `qwen-audio-3.1-realtime-flash` 全双工插话打断）。

```bash
# 后端全量测试（370 项）
cd backend && .venv/bin/python -m pytest -q

# 前端类型检查、构建与单测（109 项）
cd frontend && npm run type-check && npm run build && node --test tests/*.test.mjs
```

---

## 项目结构与核心文档

```text
nau-camp-project/
├── backend/                  # FastAPI 后端服务（api / services / models / schemas / core / db）与 370 项 pytest
├── frontend/                 # Vue 3 + TypeScript 前端工作台与 109 项单测（0 原生 <select>）
├── db/                       # SQLite / MySQL 8.0 兼容建表与迁移脚本（001–006）
├── samples/                  # T1（01–03）、T2（04–08）与 T3（09–12）全套脱敏文本与短录音样例
├── docs/
│   ├── PRD.md                # 产品需求文档（v3.9）
│   ├── stage1-api.md         # 阶段一 REST API 契约文档
│   ├── stage2-api.md         # 阶段二接口、录音校对与项目台账契约
│   ├── stage3-api.md         # 阶段三多源决策与实时语音 WebSocket 契约
│   ├── stage1-test-report.md # 阶段一测试记录与验收报告（11 项）
│   ├── stage2-test-report.md # 阶段二测试记录与验收报告（14 项）
│   ├── stage3-test-report.md # 阶段三测试记录与验收报告（12 项）
│   └── ai-collaboration.md   # 一页纸 AI 协作说明
├── logs/                     # 运行日志目录（日志文件不提交）
└── scripts/                  # Windows（setup.bat / start.bat）与 macOS/Linux（start.sh）启停脚本
```

- [产品需求文档（PRD v3.9）](docs/PRD.md)
- [阶段一接口文档](docs/stage1-api.md)
- [阶段二接口与台账契约](docs/stage2-api.md)
- [阶段三多源决策与实时语音契约](docs/stage3-api.md)
- [阶段一测试记录](docs/stage1-test-report.md)
- [阶段二测试记录](docs/stage2-test-report.md)
- [阶段三测试记录](docs/stage3-test-report.md)
- [一页纸 AI 协作说明](docs/ai-collaboration.md)
- [脱敏测试样例目录](samples/README.md)
