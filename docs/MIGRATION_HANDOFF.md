# Mac mini 开发迁移与当前进度交接说明

> **交接时间**：2026-11-30  
> **目标目录**：`/Volumes/APPLE/工作/nau-camp-project`（rean 的 Mac mini）  
> **Git 仓库**：`Reanf1/nau-camp-project`（`main` 分支）  
> **当前 PRD 版本**：`docs/PRD.md` **v3.4**

---

## 1. 当前已完成并验收通过的基线（阶段一 v1.2）

以下功能与测试均已在提交前完成验证（不含未完成的 v3.4 精修代码）：

- **后端（FastAPI + SQLAlchemy 2.0 + Pydantic v2，15 个接口 + 9 张表）**：
  - 会议主题、日期、整点时间（`00:00`–`23:00`）必填，支持 `PATCH /api/v1/meetings/{id}` 编辑会议，生成纪要时由模型识别并回填真实参会人（排除“第一场会议”“会议形式”等标题）。
  - 同一发言人连续多句合并为一段，精确/规范化/近似匹配支持局部引文定位，全量 `pytest` **110 passed**。
  - 置信度 85 分分级与 `confirmation_source`（`ai_confirmed` / `manual_confirmed` / `unconfirmed`），合并 `pending_items` 且“建议优先检查”置顶，行动项单栏截止时间 `due_time_display`，空项报错 `42210` 带精准定位元信息。
  - 已实测兼容 **SQLite**（默认）和 **MySQL 8.0**。
- **前端（Vue 3 + TypeScript + Vite）**：
  - 新建/编辑会议共用表单，列表与工作台统一显示 `YYYY-MM-DD HH:00`，摘要与条目默认只读、点击编辑展开，右侧「会议原文」自动去除与上方发言人重复的前缀（按 Unicode 码点切片高亮，支持 emoji/生僻字）。
  - `vue-tsc` 0 错误、`vite build` 通过、`node --test tests/stage1.test.mjs` **8 passed**。
- **百炼（DashScope）实测可用模型配置**（详见 `backend/.env.example`，密钥保存在本地 `backend/.env`，绝不提交 Git）：
  - **LLM（启用）**：`deepseek-v4.1-flash`（OpenAI 兼容接口 `https://dashscope.aliyuncs.com/compatible-mode/v1`，支持 `extra_body={"enable_thinking": False}` 与流式 `usage`/`cached_tokens`）
  - **ASR（启用，阶段二/三用）**：`qwen-audio-3.1-asr-flash`
  - **TTS（启用，阶段三用）**：`qwen-audio-3.1-tts-plus`
  - **备用（已实测可用，默认 disabled）**：`qwen3.8-omni-flash-realtime`、`tongyi-embedding-vision-plus-2026-03-06`、`qwen3.7-text-rerank`

---

## 2. 协作分工与用户硬性要求

1. **沟通语言**：全程使用通俗易懂的日常中文，不在界面和文档中堆砌晦涩工程术语。
2. **遇阻必须先沟通**：遇到模型报错、方案分歧或意外问题时，**不擅自换模型、不擅自改方案**，先和用户沟通确认再动。
3. **开发与验收分工**：
   - 总控 / 文档 / 测试验收：Antigravity（Gemini 4 Neon）
   - 编码实现：优先使用 Codex `gpt-6.2-astra`（`ultra`，如遇异常先和用户确认，且同一开发任务尽量复用既有子线程，不随意新开过多子线程）
4. **安全与仓库规范**：严禁读取打印或提交 `backend/.env` 中的密钥；`*.db*`、`backend/.env`、`docs/讲义/` 始终保持在 `.gitignore` 中。

---

## 3. 待实施任务：阶段一 v3.4 交互与核对精修清单（共 13 项，已获用户批准）

PRD 已更新至 **v3.4**，下一步从 **后端 5 项 → 后端验收（pytest + 真实百炼 + MySQL）→ 前端 8 项 → 联调重启服务** 顺序推进：

### A. 后端精修（5 项，仅改 `backend/` 与 `docs/stage1-api.md`）

1. **新增快速提取接口 `POST /api/v1/meetings/extract-metadata`**（对应需求 #1）：
   - 支持 JSON `{"raw_text": "..."}` 或 `multipart/form-data` `.txt` 文件；空输入返 `42210`（“会议原文不能为空”），超限返 `41300`。
   - 返回 `{ title, meeting_date, meeting_hour, participants }`（均支持 `null` / `[]`；严禁把“第一场会议”“会议形式”“会议时间”“地点”等标题提取为人名）。
   - **免思考快速模式**：DashScope 下强制 `extra_body={"enable_thinking": False}`，`temperature=0.1`，`max_tokens=256`，`response_format={"type": "json_object"}`；`mock` 模式在 `mock_extractor.py` 实现确定性规则提取；记录 `llm_call_log`（`biz_type="metadata_extract"`）。
2. **`DocumentOut` 增加 `created_at`**（对应需求 #9）：
   - 序列化为 UTC ISO 字符串，供右栏显示「导入时间」。
3. **修复合并段跨轮分工丢负责人 Bug（`backend/app/services/verifier.py`）**（对应需求 #5）：
   - 根因 1：`accepts_offer(reply, offer)` 对整个合并多句发言跑 `deferred(body)` / `NEGATION.search(body)`，导致后半句注意事项（如“记住，场地和嘉宾没确定之前，海报不要对外发布。”、“至少确认她有没有意向以及时间方不方便。”）误杀前半句明确拍板（“可以，你负责联系。”、“那你先出个初稿，周五中午十二点前发群里。”）。需按句切分，仅针对匹配当前分工的拍板句/子句判定，且 `verify()` 中已获明确 `directive` 的行动项不被同段其他警告句误判为 `tentative`。
   - 根因 2：若模型在 `content` 写出“李航负责…”/“由王悦…”但把 `owner` 置空，使用 `assigned_by_evidence()` 核对原文，支持则自动回填 `owner` 与 `owner_status="explicit"`；不支持则正确标 `tbd`（避免显示“未提及”与正文矛盾）。
4. **修复摘要跨栏重复、主体不清，并支持左栏黄色双向高亮**（对应需求 #3、#11）：
   - `本次会议主要讨论` 为简洁主题概述，绝不照抄 `核心结论` / `行动待办`；`build_summary()` 做跨栏目去重（例如“本周五下午三点原地再碰一次”不跨栏重复）；`行动待办` 概括中补清负责人主体；`其他重要信息` 仅保留未决/风险/限制。
   - `Ref` 增加向后兼容可选字段 `anchor_texts: list[str] | None = None`（直接存于现有 `summary_source_refs_json`，无需数据库迁移）。`build_summary()` 与 `minutes_service.py` 按 `(document_id, segment_index, char_start, char_end)` 对 `summary_source_refs` 去重，并把对应摘要子句写入 `anchor_texts`（保证为最终 `summary` 的精确子串），`grounder.validate_manual()` 保留合法 `anchor_texts`。
5. **确保 `AI确认` 条目一键人工确认**（对应需求 #4）：
   - 验证 `PATCH /api/v1/minutes/{id}` 对 `ai_confirmed` 条目传 `{ id, confirm: true }` 后转为 `manual_confirmed`、`confidence=100`、`review_hint=None`、递增 `revision_no` 并记录完整 `audit_log`。

### B. 前端精修（8 项，仅改 `frontend/`）

1. **新建会议弹窗「提取信息」按钮**（需求 #1）：放在「取消」左侧，调用 `POST /api/v1/meetings/extract-metadata`，自动回填主题、日期、整点与参会人，并提示“已提取，可继续修改”。
2. **洁净表单提示 + 分组整点网格选择器**（需求 #2）：去掉行内报错末尾的多余数字错误码（如 `· 42210`）；将 `meeting_hour` 的 24 行 `<select>` 替换为按 **上午（08:00–11:00）/ 下午（12:00–18:00）/ 晚间（19:00–23:00）/ 凌晨（00:00–07:00）** 分组的 4 列整点网格面板。
3. **左侧摘要与条目黄色双向高亮 + 摘要出处去重**（需求 #3、#11）：点击任意「查看出处」按钮时，右栏暖黄色高亮原句，同时左栏用相同暖黄色 `<mark>` 高亮对应摘要子句（依据 `ref.anchor_texts`）或结论/行动项正文。
4. **`AI确认` 卡片显示「确认」+ 卡片按钮顺序统一 + 点击确认即刻落库 + 底部悬浮保存条**（需求 #4、#6、#10）：
   - 所有卡片右上角按钮顺序从左到右统一为：**`删除 | 编辑 | 确认`**。
   - `AI确认` 和 `待确认` 卡片均显示「确认」按钮（`人工确认` 隐藏）；点击「确认」即刻调用 `PATCH` 落库（若同时有其他未保存改动则妥善提示或合并处理）。
   - 多项未保存编辑时，工作台底部显示悬浮保存条，无需滚回顶部。
5. **可读卡片级「修改记录」抽屉（`AuditDrawer.vue`）**（需求 #7）：
   - 根据 `before_json` / `after_json` 渲染人话前后差异（例如：`会议主题：旧 → 新`、`行动项 2 · 负责人：未提及 → 李航`、`待确认行动项 → 行动项清单（人工确认）`、新增/删除标签），原始 JSON 折叠在次要展开项中。
6. **工作台顶栏与工具栏重排 + 全局改名「编辑主题」**（需求 #8、#12）：
   - 顶栏元信息去掉“纪要版本”，显示：`会议时间 · ...` · `参会人 · ...` · `模型 · ...` · `最后修改时间 · YYYY-MM-DD HH:MM`。
   - 顶栏右侧按钮：`编辑主题` + `修改记录`（会议列表卡片也同步把「编辑会议」改为「编辑主题」并展示最后修改时间）。
   - 工具栏顺序（左 → 右）：尚无纪要时显示 `生成摘要`（有内容后隐藏）；已有纪要时依次为 `重新生成` → `导出 ▾` → `保存修改`。
7. **右栏「会议原文」元信息更新**（需求 #9）：
   - 去掉“原文 v1”，改为：`导入时间 · YYYY-MM-DD HH:MM` · `句数 · N` · `字数 · M`；多版本原文切换改用易懂文案（`最新原文` / `原纪要对应原文`）。
8. **未保存新增卡片「取消」免弹窗**（需求 #13）：
   - 新增的空白未保存卡片在编辑态显示「完成」「取消」，点「取消」直接丢弃，不弹删除确认框（已入库条目删除仍保留二次确认）。

---

## 4. Mac mini 本地初始化检查项

1. 后端环境：在 `backend/` 下创建 Python 3.13（或 3.11+）虚拟环境 `.venv`，执行 `pip install -r requirements.txt` 并运行 `pytest`。
2. 模型密钥：复制 `backend/.env.example` 为 `backend/.env`，填入本地 `DASHSCOPE_API_KEY`（如启用 MySQL 则配置 `DATABASE_URL`）。
3. 前端环境：在 `frontend/` 下执行 `npm install`，验证 `npm run type-check`、`npm run build` 和 `node --test tests/stage1.test.mjs`。
4. 可选人工同步项（因在 `.gitignore` 中未随 Git 上传）：
   - 课程参考讲义 `docs/讲义/`（4 份 `.pptx`）及 `AI训练营录屏课件整理.pptx`
   - 如需沿用 Windows 上的旧测试记录，可手动拷贝 `backend/peixun.db`
