# 产品需求文档（PRD）：可回查原文的会议纪要与多源决策工作台

> **文档版本** v3.8，阶段二项目跟进、录音校对与后台队列工作台（T1+T2 已完成收口，准备进入 T3）
> **最后更新** 2026-12-09
> **回归结果** 后端 251 项 pytest，前端 65 项单测（全站 0 个原生 `<select>`）。阶段二完整接口、数据字段与台账规则以[阶段二接口契约](stage2-api.md)为准，实测记录见[阶段二测试报告](stage2-test-report.md)。
> **代码主目录**：`nau-camp-project/`（独立 GitHub 仓库 `Reanf1/nau-camp-project`，`main` 分支）  
> **工程参考**：`docs/材料/environment.html`、`backend/app/README.md`、`db/README.md`、`frontend/README.md`、`scripts/README.md`、`backend/tests/README.md`

---

## 1. 背景、原始需求与产品定位

### 1.1 原始需求与核心痛点

本项目解决团队日常开会、连续推进项目，以及对照多份资料做决定时的常见麻烦：

> “每次开会都有逐字稿，但内容太长，很难看清到底定了什么、谁要做什么。有时只有会议录音，需要先转成文字、改完错字再整理。会议多了以后，同一件事分散在好几场会里，一场会里又可能同时聊两件不同的事。我希望既保留每场会的原始记录，又能把相关内容归到具体项目里，看清现在进展到哪、之前怎么变的；遇到几份互相矛盾的资料时，也能帮我把事实、冲突和缺的条件理清楚，再给出有根据的建议。”

围绕这些需求，产品分三个阶段逐步实现：

| 使用场景 | 常见痛点 | 产品做法 | 对应阶段 |
| --- | --- | --- | --- |
| **单场会议整理** | 逐字稿太长，已定的事、没定的事和待办混在一起；AI 整理错了不好核对和修改 | 自动整理出**会议摘要、已确定结论、待确认议题、行动项清单**，每条都能点回原文高亮查看；支持人工修改、改原文后重新生成、本地保存重开和三格式导出 | **阶段一：单场会议纪要** |
| **连续多轮推进** | 只有录音缺文字且转写容易出错；一个项目跨多场会推进，一场会又可能同时聊两个项目；数字含义（如场地人数上限 vs 实际报名人数）和没解决的风险容易被覆盖 | 设置**两步人工把关**（先边听录音边改错字，再确认归属和项目更新）：支持短音频转文字和说话人替换、**会议与项目多对多关联**、统一记录项目的**任务清单 + 关键事实/数字/风险**，经人工确认后一次性更新并保留全部变化记录 | **阶段二：项目多轮跟进** |
| **多份资料做决定** | 做重要判断时，要同时看会议纪要、需求文档、排期表等好几份资料，不同资料里的矛盾和缺漏很难一眼看清 | 在同一个决策主题下导入已有纪要和多格式文档（3–5 份），支持打字或按住说话提问（提交前可改错字），按五步理清**核心事实、支持依据、冲突点、缺哪些条件、综合判断与下一步建议**，每条依据都能点回原文件并支持语音朗读 | **阶段三：多源决策分析** |

### 1.2 产品定位与核心原则

本产品定位为**「可回查原文的会议纪要与多源决策工作台」**，坚持四条原则：

1. **一套底座，三阶段逐步扩展**：先在「会议」看清“定了什么、谁要做什么”，再在「项目」持续记清“每件事现在怎样、之前怎么变的”，最后在「决策主题」核对“综合几份资料能不能拍板、还缺什么条件”。三个模块共享纪要和原文定位能力，也可以各自单独使用（开单场会不用先建项目，做决策分析也不依赖项目清单）。
2. **AI 出建议，人来做把关**：
   - **阶段一**：AI 生成的结果保存前必须过三关——「查格式 → 对原文 → 保护缺失信息」。既要能定位到原句，也要确认原句真的支持这条说法；找不到可靠原文的内容单独放进「待核对区」，最终以人工修改保存为准。
   - **阶段二**：做好两步人工把关——第一步先在录音校对页核对否定词、数字单位、专有名词、漏句和说话人名字，确认后再整理纪要；第二步在归属和项目更新页由人确认“归到哪个项目”“要不要新建项目”“哪些任务和状态需要更新”，**未经确认绝不直接覆盖项目里的已有记录**。
   - **阶段三**：核心事实和材料冲突都必须能点回原文件对应位置；明确分开“客观事实”和“推断/建议”；资料不够，或去掉假出处后撑不起原结论时，老老实实说明缺什么条件或标明“依据不足”。
3. **支持纠错，不丢历史记录**：发现错误时能按出错环节直接去改（转写错、整理理解错、项目归错、后来有新进展）；通过保留历史原文、只读材料版本和“隐藏不真删”的做法，保证以前同步过的项目记录和做过的决策分析，任何时候都能点回当时的原文。
4. **本地轻量、接口可自由切换**：面向单机个人使用，默认用 SQLite 免配置直接跑（同时兼容 MySQL 8.0）。大模型（LLM）、语音转文字（ASR）和语音朗读（TTS）三个外部服务在 `backend/.env` 中独立配置，并保留离线模拟模式（`mock`）方便开发和测试。

### 1.3 本期不做范围与后续方向

为了把核心功能做稳做好，以下内容本期暂不做：

- 专用硬件接入、通过声纹确认真实身份、分离重叠声音的独立音轨；
- **随时可插话的连续实时语音对话**（免按键自由开口、判断停顿多久算说完、插话时立刻停播并衔接上下文等——留到 §8.2 后续扩展，本期阶段三坚持稳妥好用的「按住说话 → 转文字 → 人工改字 → 提交分析 → 点击朗读」单轮方式）；
- 多人登录、权限分级、多设备云同步和分布式部署；
- 向量数据库和重型检索系统（阶段三每次看 3–5 份资料，直接把全文整理给模型看最稳妥；以后资料变多再加检索）；
- 全自动跨会议合并任务、自动分配负责人或自动催办（阶段二按任务编号和已确认归属匹配，拿不准的一律让人选）；
- 纯扫描图片型 PDF 的文字识别（OCR）（阶段三提取可复制文字的 PDF，纯图片 PDF 会友好提醒用户先转文字或手动粘贴）。

---

## 2. 页面结构与核心使用流程

### 2.1 顶部导航与页面清单

顶部放三个一级入口，兼顾「按会议看」「按项目看」「按决策主题看」，数据互通：

| 一级入口 | 页面地址 | 主要功能 | 所属阶段 |
| --- | --- | --- | --- |
| **会议** | `/meetings`<br>`/meetings/:id` | **会议列表**：按标题搜索、按已确认关联项目筛选、新建会议弹窗（粘贴文本 / 上传 `.txt`·`.docx` / 上传录音三模式，支持一键「提取信息」快速回填与分钟级时间选择）、编辑主题与二次确认删除。<br>**左右分栏工作台**：设「会议纪要」「事项归属」「项目进度」三个页签；含生成/分项重生成、修改原文与录音重校、查看出处侧边高亮、改期相对期限提醒、顶栏后台「任务队列」与 Word/Excel/Markdown 三格式导出 | **阶段一、二（已完成）** |
| **项目** | `/projects`<br>`/projects/:id` | **项目列表与新建项目**（防同名重复创建）。<br>**4 页签项目详情页**：`基本情况 | 结论 | 任务 | 修改历史`；支持展开每条结论/任务的跨会议发展过程、项目内手动新增/编辑（带乐观锁）/删除条目、手动关联/移除会议，以及对改稿产生的失源条目一键「保留」或「撤回」 | **阶段二（已完成）** |
| **决策主题** | `/topics`<br>`/topics/:id` | **主题列表与新建主题**。<br>**主题详情页**：左侧管理 **3–5 份有效材料**（一键导入已有纪要，或粘贴/上传 `.txt`/`.md`/`.docx`/`.xlsx`/`.pdf`）；右侧支持打字或按住说话提问、提交前改字、处理进度提示、五段式结果、原文证据抽屉和语音朗读 | **阶段三** |

### 2.2 核心业务流程图

```mermaid
flowchart TD
    subgraph P1["阶段一：单场会议纪要"]
        A1["文字建会（主题、日期、整点及原文必填，参会人选填）"] --> A2["清洗文本并按完整字符分句"]
        A2 --> A3["AI 整理四类内容"]
        A3 --> A4["三道检查：查格式 -> 对原文 -> 保护缺失项"]
        A4 --> A5["人工修改、二次确认改稿重生成、保存与三格式导出"]
    end

    subgraph P2["阶段二：项目多轮跟进（两步人工把关）"]
        B1["上传短音频 -> 云端语音转文字"] --> B2["把关一：边听边改错字与说话人名字 -> 确认入库"]
        B2 --> B3["生成单场会议纪要（复用阶段一）"]
        B3 --> B4["生成项目归属建议（多项目 / 建议建新项目 / 待确认）"]
        B4 --> B4B["人工确认事项归属（含确认新建项目）"]
        B4B --> B5["按已确认归属比对项目变化：任务 + 事实/数字/风险"]
        B5 --> B6["把关二：核对原文依据并确认 -> 一次性更新当前状态与历史"]
    end

    subgraph P3["阶段三：多源决策分析"]
        C1["准备 3–5 份锁定版本的材料（导入纪要或上传文档）"] --> C2["打字提问，或按住说话转文字 -> 提交前人工改字"]
        C2 --> C3["长度检查 + 五步分析 + 五项保护规则"]
        C3 --> C4["版本复查通过后发布五段结果 -> 查看出处并按需朗读"]
    end

    A5 -. "把本场纪要归属到项目并比对" .-> B4
    A5 -. "一键导入已保存的纪要" .-> C1

    style P1 fill:transparent,stroke:#4e8ef7,stroke-width:1.5px
    style P2 fill:transparent,stroke:#3fb984,stroke-width:1.5px
    style P3 fill:transparent,stroke:#e6a23c,stroke-width:1.5px
```

### 2.3 核心页面交互与防误操作规则

1. **未保存提醒与删除二次确认（全产品通用）**：
   - 新建会议页、原文编辑区、纪要编辑区、录音校对区、材料编辑区只要有未保存的改动，离开页面或关闭前都会弹窗提醒，提供**「保存后离开 / 放弃修改 / 继续编辑」**三个选项；如果保存失败，停留在当前页并保留草稿。
   - 删除会议、删除纪要条目、归档材料、修改已有纪要的原文、覆盖重新生成纪要，操作前都必须弹**二次确认框**防止误点。
2. **阶段一 · 左右分栏纪要页（`/meetings/:id`）**：
   - **左栏（约 58%）**：顶部返回入口显示「← 返回」，元信息展示会议主题、会议时间（精确到小时，如 `2026-12-01 15:00`）、参会人、模型名称、最后修改时间（不显示技术性“纪要版本”），顶栏右侧依次提供**「编辑主题」「重新生成 ▾（重新生成摘要 / 重新生成事项 / 重新生成全部）」「导出 ▾（Word / Excel / Markdown）」「历史修改记录」**按钮（每种重生成弹窗均清晰说明覆盖与保留范围，并支持填写可选补充提示辅助 AI 提炼；重生成摘要前若有未保存草稿会先提示「先保存再继续 / 基于上次已保存内容继续 / 继续编辑」）。下方工具栏左侧展示保存状态，右侧在尚无纪要时显示「生成摘要」（有内容后自动隐藏），已有纪要时显示**「本次修改记录」「保存修改」**（存在未保存改动时底部同步展示悬浮操作条）。修改并保存下方事项卡片时，系统**不自动改写会议摘要**，而是在工具栏下方展示醒目的琥珀色提醒条（「事项已更新，会议摘要尚未同步，可点击「重新生成 ▾ → 重新生成摘要」按需刷新」），与「原文已改，待重新生成」提示机制保持一致。主体为四块清爽内容：**会议摘要**、**已确定结论**、**行动项清单**和合并后的**「待确认事项」**（用不同颜色标签区分待确认结论 / 待确认议题 / 待确认行动项，描述具体未决事务而非复述整段对话原文，正文不拼接「（待确认）」「（未确定）」尾缀）。
   - **默认只读 + 简洁卡片操作 + 草稿确认与统一保存**：摘要和所有条目初始默认只读展示：只读态下 `AI确认` 与 `待确认` 卡片右上角只显示**「编辑 | 确认」**，`人工确认` 卡片只显示**「编辑」**；进入编辑态后，正式区已有卡片显示**「删除 | 取消 | 确认」**，已有待确认卡片显示**「删除 | 取消 | 保留待确认 | 确认」**（支持仅修改文案而仍留在待确认区，或直接确认转正），未保存的新增空白卡片显示**「取消 | 确认」**（初次填写点「取消」直接移除不弹删除确认框，已填好后再次编辑点「取消」还原本次修改）。待确认事项区同时支持**「＋ 添加待确认议题」**与**「＋ 添加待确认行动项」**（首次确认先留在待确认区，再次确认转正）。点击「确认」校验非空后，先在本地草稿中应用该卡片改动并标为「人工确认」（`manual_confirmed`，置信度 100%，待确认条目同步移入对应正式区）并退出编辑态，不立即提交整份纪要；用户可继续处理其他卡片、通过「本次修改记录」核对全部改动后，再点「保存修改」一次性落库。每条结论与行动项带置信度（0–100）和确认方式：置信度 **≥ 85** 且通过原文核对的自动归入正式区标「AI确认」，**< 85** 或未拍板/核对存疑的归入「待确认事项」且带「建议优先检查」的置顶。
   - **高对比度跳转按钮、悬停预览与清晰高亮**：所有「查看出处」跳转按钮采用与纸面明显区分的配色（摘要与各卡片出处均按段合并去重，标为 `查看出处 · 第 N 段`，激活态深森绿底白字）；**鼠标悬停在会议摘要的「查看出处」按钮上时，左侧摘要对应子句即刻暖黄色高亮预览**；第一次点击「查看出处」时，右侧切到对应版本原文并滚动以暖黄色高亮原句，左侧**会议摘要保持对应子句暖黄色高亮**，下方各条目卡片**仅高亮卡片外围边框**（不高亮卡片内文字与编辑框，避免编辑时出现黄色嵌套）；**再次点击同一「查看出处」按钮取消选中和高亮**。保存时如果存在空内容，顶部错误条指明具体位置并提供一键跳转，自动展开编辑态、标红并聚焦到空输入框；所有表单校验文案仅展示通俗中文提示，不暴露内部数字错误码。
   - **本次修改记录与历史修改记录抽屉**：点击「本次修改记录」可即时预览当前未保存草稿与上次已保存版本的人话行级/卡片级差异；点击「历史修改记录」按**每一次保存独立成卡**（按时间倒序展示操作类型、时间与本次变更项数，区分「编辑主题」「编辑纪要」「替换原文」「重新生成摘要」「重新生成事项」「重新生成全部」）查看已落库记录。同一张卡片的多项变更按卡片分组展示（确认时自动合并冗余的置信度/复核提醒变化，出处变更仅列新增或移除的段号，仅改卡片不再自动改写摘要故无虚假摘要噪音，也不在历史记录中暴露原始 JSON）；点击右上角「×」或抽屉外页面遮罩均可直接关闭返回会议。
   - **右栏（约 42%）**：顶部展示**导入时间、段数、字数**（不显示技术性“原文 v1”标签），正文默认只读展示当前生效原文（合并同一人连续发言，正文中不重复显示上方已标出的发言人姓名）。点「编辑原文」改稿保存后，系统给纪要标上“原文已改，待重新生成”（`needs_regenerate = true`），并在右栏顶部提供易懂的版本切换标签（`最新原文` / `原纪要对应原文`）。点左侧任意条目的「查看出处」时，系统自动切到该条目对应的那版原文再高亮，绝不拿旧位置去切新原文。
3. **阶段二 · 录音核听、一步归属写入与 4 页签项目台账（现行实现）**：
   - **录音转写与逐段核听**：新建会议与编辑原文均支持上传音频（默认上限 100 MiB / 60 分钟，7 种格式在入队前做文件头与帧结构校验，坏文件直接返 `422`）。云端采用百炼文件转写与声学说话人分离，支持逐段核听（单句播完自动暂停）、总播放器连续播放、多次批量替换说话人姓名到原文、存疑段号标注，以及已保存录音的「查看/重校原录音」。
   - **后台任务队列**：录音转写/重试、纪要生成与 AI 归属建议均接入持久化后台队列（`?background=true`），顶栏「任务队列」抽屉实时展示活跃数、分段进度、失败重试与一键回到原会议页签。
   - **会议内一步归属写入（「事项归属」页签）**：对正式结论与行动项选择归入已有项目、新建项目（本页草稿，点击「确认归属」时才原子建项；同组待新建项目主从联动，并实时出现在下方「归入已有项目 → 目标项目」列表中，拦截空名与重名）或暂不归属，并按「写入方式 | 目标结论/任务」直接新建或更新项目条目（支持已确定结论关联推进已有任务），点击「查看出处」在当前页侧边原文栏直接高亮，支持 AI 识别归属建议与未保存离开保护。
   - **按会议时间截断的只读进度（「项目进度」页签）**：严格按 `(会议时间, 会议 ID)` 截断，只读展示截止本场会议前的项目发展与本场会议带来的变化，不受后续会议或项目页人工编辑影响。
   - **4 页签项目台账（`/projects/:id`）与清晰 T1↔T2 边界**：提供 `基本情况 | 结论 | 任务 | 修改历史` 四页签；任务按「进行中 / 已完成 / 未开始 / 已取消」固定顺序展示，条目编辑带 `expected_revision` 乐观锁；修改会议日期后在纪要正文展示相对期限提醒，改原文重生成后在项目详情与事项归属页提供失源条目一键「保留 / 撤回」。T2 项目改动不反向改写 T1 会议纪要与导出；删除项目保留全部 T1 会议记录，移除关联或删除会议自动撤回该场贡献并按剩余历史重建，在项目历史独立卡片中逐项展示字段差异，移走最后一场关联会议后项目仍保留。
4. **阶段三 · 决策主题分析页（`/topics/:id`）**：
   - **材料管理区**：显示 `N / 5` 份有效材料（少于 3 份时置灰“开始分析”并提醒至少 3 份；满 5 份时拦住新增第 6 份，但依然允许修改、重传或同步已有材料）。导入的会议纪要后来被改过时，卡片会提醒“原纪要有更新”，由用户决定要不要点「同步新版本」。
   - **提问与进度反馈**：支持打字或按住说话提问（语音转出的字先填回输入框，人工改完错字再点「提交分析」）。提交后界面按请求编号显示当前进度（`整理材料 → 模型分析 → 核对出处 → 完成/失败`），在最终核对完成前**绝不把未核对的草稿直接展示成正式答案**。
   - **五段结果与语音朗读**：固定展示核心事实、支持依据、冲突点（左右对比两份矛盾材料）、缺哪些条件、综合判断与建议下一步（清楚标出哪些是客观事实、哪些是推断或建议）。如果去掉假出处后撑不起原结论，顶部显眼提示「依据不足」；提供播放/暂停/停止的语音朗读按钮（只朗读已经核对并保存好的答案）。

---

## 3. 分阶段功能需求

> **字段名称统一说明**：
> - `source_refs`：全文统一的原文/材料出处引用数组；
> - `action_items`：AI 返回结果里的行动项列表；`item_type = action_item`：纪要表里的行动项条目；`project_task`：项目任务清单里的持久任务；`project_fact`：项目关键事实/数字/风险记录。

### 3.1 阶段一：单场会议纪要与行动项

| 编号 | 功能模块 | 详细说明与验收要点 |
| --- | --- | --- |
| `P1-01` | 会议管理、快速提取信息、必填项与编辑主题 | 支持新建、列表查看（按标题搜索、展示最后修改时间；阶段二起可按已确认关联的项目筛选）、查看详情、**编辑主题**和软删除。<br>- **必填项与日期小时一体化选择器**：文字模式新建会议时**会议主题、会议时间（精确到具体小时，如 `2026-12-01 15:00`；采用统一日期时间输入与弹出面板，点左侧选日历日期、点右侧选具体小时，底栏带「此刻」「确定」按钮）和会议原文均为必填项**；校验报错只显示通俗中文提示（不拼接内部错误码），保留已填表单内容，不建库也不调模型。<br>- **一键「提取信息」（免思考快速模式）**：新建会议弹窗底部操作按「取消 | 提取信息 | 仅创建会议 | 创建并生成纪要」排布，点击「提取信息」（`POST /v1/meetings/extract-metadata`）粘贴文本或上传 `.txt` / `.docx` 后可关闭大模型思考模式快速提取主题、日期、整点与参会人并自动回填表单，用户确认或微调后再创建。<br>- **参会人识别（去粗糙正则）**：参会人为选填；若未手动填写，不在分句时用冒号正则盲抽（避免把“第一场会议：”“会议形式：”等标题误当人名），改为提取信息或生成纪要时由大模型结合对话上下文识别真实参会人列表并回填，同时支持随时通过「编辑主题」手动增改。<br>- **编辑主题与删除保护**：列表卡片「打开会议」旁及工作台顶部均提供「编辑主题」按钮（`PATCH /v1/meetings/{meeting_id}`），可修改主题、会议时间（日期+小时）与参会人并记入可读修改记录；删会议前必须弹二次确认框，确认后做隐藏删除（`deleted = true`），刷新或重启后历史数据都在。 |
| `P1-02` | 原文入库、多版本保存与按句定位 | 支持粘贴文字或上传 `.txt` / `.docx`。Word 由服务端按顺序读取非空段落和表格行。保存前先做不改原意的清洗（统一换行、去掉多余空格、合并连续重复的发言人前缀），计算内容哈希、字数和大致 Token 数，再按句切分并记录每句在全文里的起止位置 `[char_start, char_end)`（按完整字符计数，保证含表情符号和生僻字时也不错位，同一段文本多次切分结果完全一致）。<br>- **超长文本处理**：超过系统上限返回 `41300`；在上限内但超出单次模型长度时，自动按句分段提取再合并去重。<br>- **同一时间只生效 1 版原文**：一场会议可以保留多个历史原文版本，但数据库通过 `UNIQUE(active_meeting_id)` 在 SQLite 和 MySQL 中都保证同一时刻最多只有 1 份生效。已有纪要时修改原文必须经前端二次确认（传 `confirm_overwrite = true`），在一次数据库保存中完成：把旧版设为历史、写入新版和分句、给纪要打上 `needs_regenerate = true`、并将本会议关联项目下还没处理完（`pending`/`partially_resolved`）的更新建议标为过期（`stale`）；正在生成纪要时禁止改原文（返 `40902`）。阶段二的录音校对确认也共用这条保存规则。 |
| `P1-03` | 结构化摘要、自动整理纪要与覆盖重生成 | 调用大模型（`mock` 或云端兼容模型）根据当前生效原文整理出清晰内容：① **结构化会议摘要**（包含会议主题、会议时间、本次会议主要讨论内容、核心结论概况、主要待办/行动项概况及其他重要信息，附出处）；② **已确定结论**（明确拍板的事，置信度 ≥ 85 且通过核对，标「AI确认」）；③ **行动项清单**（包含任务内容、负责人、单栏截止时间、任务状态、置信度与确认方式，置信度 ≥ 85 且通过核对，标「AI确认」）；④ **待确认事项**（合并原待确认议题与待核对区，收录未拍板分歧、随口提议、置信度 < 85 或原文核对存疑的结论/议题/行动项，带类型颜色标签与置信度，建议优先检查项置顶）；同时在会议参会人为空时由模型识别并回填真实 `participants[]`。<br>- **首次生成 vs 二次确认重新生成**：用 `mode`（`ensure` / `regenerate`）区分。默认 `ensure` **只在已有已保存（`status = 'saved'`）纪要时直接复用**；如果首次生成失败（`failed`）或超时解锁，可以直接用 `ensure` 重试，正在处理且未超时返 `40902`。点「重新生成」（`regenerate`）必须弹二次确认并传 `confirm_overwrite = true`（没确认返 `40908`），成功后在一次数据库保存中统一完成：隐藏旧条目（保留记录 ID 不影响历史关联）、把旧条目的有效项目归属标为 `superseded`（保留历史但退出有效查询）、会议归属版本 `allocation_revision` 加 1、写入新条目、绑定新版原文和摘要、纪要版本 `revision_no` 加 1、**清除待重生成标记（`needs_regenerate = false`）**、记入修改记录 `audit_log`，并把本会议关联项目下剩余待处理的建议标为过期（`stale`）。<br>- **失败不丢旧稿**：重生成中途报错或超时，完整保留原来的已保存纪要、原归属和原 `needs_regenerate` 标记，旧稿照常可读、可改、可导出。 |
| `P1-04` | 三道质量检查、置信度分级与口语兼容 | AI 输出入库前必须连过三关：<br>1. **格式检查**：按 Pydantic / JSON Schema 严格检查字段类型、可选值、必填项、置信度（0–100）、空值和空数组；阶段一格式不对时把报错发回给模型自动修 1 次，还错就返 `50201` 不入库。<br>2. **原文核对与口语兼容（不编造、不误杀）**：按「完全匹配 → 忽略空格标点匹配 → 近似匹配」定位原句，必须满足“定位唯一且切出的字与引文一致”和“无编造数字、无否定翻转、不把明确说‘今天不定/暂不定’的提议当已确定结论”；同时支持真实中文口语指派（如“赵宁，你明天下午五点前确认一下”）、带时段的截止时间（如“周四晚上八点前”“周五中午十二点前”）和自然拍板句，避免把明确任务误踢进待确认区。<br>3. **置信度 85 分分级、单栏时间与确认标记**：<br>- 每条条目记录 `confidence`（0–100）和 `confirmation_source`（`ai_confirmed` / `manual_confirmed` / `unconfirmed`）：**置信度 ≥ 85** 且通过原文核对的结论/行动项进入正式区并标为 `ai_confirmed`（AI确认）；**置信度 < 85**、未拍板议题或核对存疑的条目统一进入「待确认事项」并标为 `unconfirmed`（待确认）。<br>- 负责人与截止时间保持简洁一致：**有明确值就显示具体人名或具体时间（支持精确到小时，如 `2026-12-03 20:00` 或保留原话），没有就显示「未提及」**（界面不再把截止日期和原话拆成两栏）；绝不把未参与任务的参会人瞎填成负责人；有会议时间时自动按北京时间（周一为一周开始）把“明天下午五点前”“本周三前”“下周五”等换算为标准时间；模型自报存疑或缺失关键字段的条目打上「建议优先检查」并置顶展示。 |
| `P1-05` | 高对比度跳转按钮与左右联动高亮 | 所有「查看出处」跳转按钮采用与纸面明显区分的配色（摘要与各卡片出处均按句合并去重，激活态深色反白）。点任意条目的「查看出处」时，系统按该条记录的 `document_id` 切到对应版本原文并滚动以暖黄色高亮原句；左侧**会议摘要保留对应子句暖黄色高亮（含悬停预览）**，下方卡片**仅保留卡片外围边框高亮**（不高亮卡片正文与编辑框，避免编辑时黄色嵌套）。前端统一按完整字符数组（`Array.from(text).slice(...)`）切片，含表情符号和生僻字也不错位。 |
| `P1-06` | 常见异常与边界处理 | 完整覆盖 7 类常见异常（见下方表格）：空输入、没有待办、随口建议、缺负责人、缺截止时间、重复/同时操作、模型或网络出错。 |
| `P1-07` | 默认只读、草稿确认与统一保存、分组修改记录与防覆盖 | - **默认只读与简洁按钮序**：摘要和所有条目初始默认只读，只读态下待确认/AI确认卡片显示**「编辑 \| 确认」**、人工确认卡片显示**「编辑」**；编辑态下已有卡片显示**「删除 \| 取消 \| 确认」**，初次新建空白卡片显示**「取消 \| 确认」**（点「取消」直接移除不弹删除确认）。待确认区支持分别添加待确认议题与待确认行动项。<br>- **草稿确认与统一保存**：点击卡片「确认」先在本地草稿确认并退出编辑态（待确认卡片转入对应正式区，置信度 100%），所有改动通过「本次修改记录」预览后，点击「保存修改」一次性提交落库；仅改卡片未改摘要时保留摘要正文与出处，仅刷新统计数。<br>- **精准定位空项、按次分组修改记录与防覆盖保存**：保存前前端逐项校验，若有空内容，顶部错误条写明具体位置并提供「定位到该项」，自动切编辑态、红框标出并滚动聚焦。历史修改记录按**每次保存独立成卡**并按卡片分组对比（不暴露原始 JSON）。保存必带当前版本号 `revision_no` 防双窗口互相覆盖（落后返 `40901` 并保留草稿）；成功时在一次保存内版本号加 1、记入 `audit_log`，如果删除了条目就同步把它的项目归属标为 `superseded` 且 `allocation_revision` 加 1，同时把本会议关联项目下未处理的更新建议标为 `stale`。正在生成纪要时禁止编辑保存（`40902`）。 |
| `P1-08` | 生成中防并发与超时保护 | 同一场会正在生成纪要时加处理锁，记下本次尝试编号 `generation_attempt_id`、目标原文 `target_document_id`、原文哈希 `source_content_hash`、起始版本号 `base_revision_no` 和 180 秒超时时限 `lease_expires_at`：期间重复生成、改原文或人工编辑都返 `40902`；模型返回后在一次数据库保存中核对这四项全对得上才写入，防止迟到的超时结果覆盖新稿；程序意外中断超过 180 秒自动解锁允许重试。 |
| `P1-09` | 三格式可读导出（Word / Excel / Markdown） | 导出**已保存的最新纪要**（不含已删条目）为 `.docx`、`.xlsx`、`.md`，文件统一按 **`YYYY-MM-DD_会议主题`** 命名（清理非法文件名字符并支持 UTF-8 下载头），去掉“纪要版本”和机器字符坐标（来源定位统一展示为 `第 N 段`，任务状态展示为「未完成 / 进行中 / 已完成 / 已取消」）：<br>- **Word**：规范中文字体与页边距，头部展示会议主题/时间/参会人，摘要与结论/待确认事项采用清晰分段与引用摘录（不挤进窄列网格），行动项使用 5 列宽比例合理的专业表格；<br>- **Excel**：固定 4 张表（`摘要` / `已确定结论` / `待确认事项` / `行动项`），配置明确列宽、自动换行、自适应行高、表头底色与冻结首行，摘要按栏目分行展示，行动项含序号、任务内容、负责人、截止时间、状态、置信度、确认方式、来源段号与原文依据摘录，缺失项明写“未提及 / 待确认”；<br>- **Markdown**：采用自然标题、无 `<br>` 列表摘要、带 `>` 原文依据引用的结论/待确认清单与简洁行动项表格，打开即读。<br>- 页面有未保存改动时，先弹窗提示「先保存再导出」或「导出上次已保存版本」。 |
| `P1-10` | 模型调用规范与排查日志 | 结构化提取默认用低随机性参数（`temperature = 0.2`）并设输出长度上限，按模型接口能力开启 `response_format` / JSON Schema。<br>- **按错误类型决定是否重试**：阶段一/二在单次超时时限内，只对断网、临时限流（按 `Retry-After` 等待）和临时服务端报错做拉开间隔的自动重试（最多 2–3 次），格式错带报错信息修 1 次；遇到密钥错、参数错或超长直接报错不白等。阶段三严守同一请求编号最多调 1 次模型（见 `P3-05` / `P3-08`）。<br>- **完整排查日志**：每次调用记入 `llm_call_log`，记录排查编号 `trace_id`、尝试次数 `attempt_no`、业务类型、供应商与模型名、提示词版本、首字等待时间 `ttft_ms`（流式可用时）、总耗时 `latency_ms`、结束原因 `finish_reason`、输入/输出 Token、缓存命中 `cached_tokens`（没返回就留空）、错误类型、错误说明和部分返回内容。 |

#### 阶段一 7 类边界场景处理表

| 边界场景 | 遇到什么情况 | 系统怎么处理 |
| --- | --- | --- |
| **1. 空输入** | 原文为空、全是空格或换行 | 返回 `42210` 提醒“会议原文不能为空”；保留已填表单元数据，不入库，不调模型 |
| **2. 通篇无待办** | 只是同步信息或讨论，没布置任务 | `action_items` 返回空列表，其他板块照常展示、保存和三格式导出 |
| **3. 随口建议** | 有人提了一嘴但明确没定（如“先记着今天不定”） | 不进已确定结论，也不把提议人当负责人；需要后续讨论的放进待确认议题 |
| **4. 缺负责人** | 没提 → “未提及”；待定 → “待确认” | 负责人留空，保留任务主体，绝不从参会人名单里瞎猜 |
| **5. 缺截止时间** | 没提 → “未提及”；说法模糊或没填会议日期 → “待确认” | 具体日期留空并保留原话 `due_date_raw`，绝不瞎编日期 |
| **6. 重复/同时操作** | 连点生成，或生成中改原文/点保存 | 处理中返 `40902`；已有纪要未经二次确认绝不覆盖；双窗口冲突返 `40901` 保留草稿 |
| **7. 模型/网络出错** | 断网、限流、超时、返回非 JSON 或缺字段 | 临时网络/限流在时限内间隔重试；格式错带报错修 1 次；还失败返 `50201`/`50301`/`50401` 并保住原文 |

---

### 3.2 阶段二：项目多轮会议与任务/状态跟进

| 编号 | 功能模块 | 详细说明与验收要点 |
| --- | --- | --- |
| `P2-01` | 项目管理与会议多对多关联 | 支持创建、查看和管理多个项目。**每场会议只存一套原文和纪要，但会议和项目是多对多关系（`meeting_project`）**：同一个项目可以按时间顺序汇总 3–5 场乃至更多连续会议（第 4 场及后续会议照常持续积累）；同一场会（比如同时聊了“分享会检查”和“物资借还工具”）也可以关联多个项目。从某项目页新建会议时，默认记一条候选关联（`relation_source = 'candidate'`）；全局「会议」列表按 `?project_id=` 筛选时默认查已确认关联（可切换含候选）。 |
| `P2-02` | 短音频上传与云端语音转文字 | 支持上传短音频（格式、大小和时长上限由配置下发）。音频保存到本地后自动调用**云端语音转文字接口**（测试可切 `mock`）并记入 `speech_job`；在等待时间内转完就直接返回初稿（及可选说话人轮次时间点），超时返回 `job_id` 方便刷新查询或手动重试。 |
| `P2-03` | 把关一：边听边改错字、替换说话人与确认入库 | 转写完成进入 `pending_review`，原录音和初始转写稿 `raw_text` 永远原样保留。<br>- **校对工具**：提供音频播放（有时间点时点哪句听哪句，没有时整段播放）、可编辑文本框、**说话人一键批量替换**（把「说话人 1/2」或 `Speaker 1/2` 批量替换成真实姓名）以及「听不清/不确定」标记。<br>- **重点核对清单**：提醒重点查否定词、数字和单位、专有名词、漏句及说话人分错；依赖“不确定”片段整理出的纪要条目会自动标上“转写存疑·建议复核”。<br>- **确认入库**：点「确认校对稿」才把改好的文字按 `P1-02` 规则存成新版生效原文并分句；没确认前禁止直接生成纪要（返 `40905`）。 |
| `P2-04` | 项目双清单（任务清单 + 关键事实/数字/风险） | 每个项目维护总版本号 `state_revision`（初始 0）和两份简洁的结构化清单：<br>1. **项目任务清单（`project_task`）**：项目内唯一编号 `T-001`、标题、描述、负责人及三种状态、截止时间及三种状态、最新进展备注、状态（`todo`/`in_progress`/`done`/`cancelled`）、版本号 `revision_no`、首次来源行动项 `origin_minutes_item_id`（全局唯一）。取消任务只改状态，不删记录。<br>2. **项目关键事实/数字与风险（`project_fact`）**：项目内唯一编号 `F-001`、类型（`arrangement` 关键安排 / `metric` 关键数字 / `risk` 未决风险 / `scope` 目标范围）、统计项标识 `metric_key`（`fact_type = 'metric'` 时必填并统一转小写下划线，其他类型留空）、标题、当前值、状态（`active`/`resolved`/`conflict`/`archived`）、冲突说明 `conflict_notes`、版本号 `revision_no`。<br>- **数字区分与风险保护**：数据库通过 `UNIQUE(project_id, metric_key)` 保证同项目下同一统计项不会建出两条重复记录（例如“场地容量 `venue_capacity = 60`”和“正式报名 `registered_count = 56`”标识不同，分开保存、互不覆盖；早期的“80 人计划”留在历史里）；同一统计项后续走更新或标冲突，之前归档过的同统计项再次出现时恢复原记录为 `active` 并留快照，不重复新建；部分完成但风险还在（如“设备测过，网络仍不稳定”）时，保持网络风险为开放状态（`active`）。 |
| `P2-05` | 事项归属建议、核对与新建项目防重 | 纪要保存后，用户触发「识别并确认项目归属」：<br>- **每条事项只归一个项目**：系统为本场会议有效正式条目（没删且不在待核对区）生成归属建议：归进已有项目、采纳「新建独立项目」建议（带稳定建议编号 `draft_key`，同批或分批采纳同一 `draft_key` 都指向同一个项目）、或留为 `unassigned`（归属待确认）。每条条目确认后**最多只归属 1 个项目**（一句话混了两件独立工作的，先在纪要拆成两条再分别归属）。<br>- **一次确认保存（`allocations:confirm`）**：必传小写 UUID `request_id`、`expected_minutes_revision`、`expected_allocation_revision`、可选 `new_projects[]`（有 `assign_new` 时必填）和 `allocations[]`（`assign_existing` 必传 `project_id` 且不能传 `draft_key`；`assign_new` 必传 `draft_key` 且不能传 `project_id`；`unassign` 两个都不传）。保存时：① **先查 `scope = "allocation_confirm:{meeting_id}"` + `request_id` 的成功记录**（同编号改参数返 `40906`）；② 核对纪要已保存、`needs_regenerate = false`、纪要版本与归属版本都未变（变了返 `40903`）；③ 核对每条 `minutes_item_id` 确实属于本场会议当前纪要、没被隐藏且不在待核对区（越界或选错返 `42213`），且**如果这条行动项之前已经在旧项目建过 `project_task`，禁止在普通归属页直接改走或取消归属**（返 `40903`，提示走 `tasks/{task_id}:migrate` 迁移）；④ 按 `(meeting_id, draft_key)` 唯一映射每个建议最多建 1 个新项目（分批采纳同 `draft_key` 直接复用已建项目，允许项目重名），写入或升级为已确认的 `meeting_project(confirmed)` 和 `meeting_item_allocation(confirmed)`，**绝不允许出现指向候选关系的已确认归属**；⑤ 推进 `meeting.allocation_revision`，把受影响项目的未处理更新批次标为 `stale`，记入 `audit_log` 和防重记录。 |
| `P2-06` | 把关二：按项目比对变化与统一人工确认 | 选定 `(project_id, meeting_id)` 后，触发 `reviews:generate`：<br>- **比对前检查（不通过就不存 0 条建议缓存）**：必须同时满足 ① 纪要已保存且没待重生成（否则返 `40903`）；② 该会议与该项目已有已确认关联（`meeting_project.relation_source = 'confirmed'`），且本场会议至少有 1 条有效已确认归属该项目的正式条目（仅候选关联或没有已确认条目均返 `42215`）。<br>- **批次复用、占位与失败恢复**：① 优先复用已存在的未完结活跃批次（`pending` / `partially_resolved` 且 `expected_state_revision == project.state_revision`），防止分次确认后再点比对多生重复建议；② 如果同一组合 `(project_id, meeting_id, minutes_revision, allocation_revision, base_state_revision)` 已有 0 条建议的 `resolved` 记录且项目版本没变，直接返回该记录不重调模型；③ 如果已有未超时的 `generating` 记录返 `40902`；④ 如果已有 `failed` 或已超时的 `generating` 记录，在原记录上按条件重新改为 `generating` 并刷新超时时间继续重试（不撞唯一键）；⑤ 否则新建 `generating` 占位，只拿本场会议里已确认归属该项目的条目和对应原文调模型比对；模型返回后在短事务内再核对三层版本（纪要版本、`needs_regenerate=false`、归属版本、项目版本）都没变，才写入 `task_change` 和 `fact_change` 并标为 `pending`（0 条建议标为 `resolved`）。<br>- **变更内容**：任务支持 `create`/`progress_update`/`complete`/`modify`/`cancel`（本项目内优先按 `T-xxx` 匹配，有多个相似任务时列出候选快照让人选，同任务多处改动合并成 1 条）；事实/数字/风险支持 `create`/`update`/`resolve`/`mark_conflict`/`archive`（冲突时保留两边出处，当前值维持原已确认内容）。每条建议都必带核对过的 `source_refs`（含 `document_id`）；新增任务必带有效来源行动项。<br>- **一次性确认（`project-reviews/{review_id}:resolve`）**：先查 `scope = "project_resolve:{review_id}"` + `request_id` 的成功记录；在锁住会议、纪要、项目、批次的短事务内，核对批次归属、三层版本一致、`needs_regenerate = false`、选中的每条 `change_id` 属于本批次且仍是 `pending`、目标任务/事实属于本项目且各自版本没被改过、同批没有两条建议指向同一个目标任务或目标事实、也没有两条新建事实撞同一个 `metric_key`；**如果本次全是拒绝操作，只改建议和批次状态，不推进 `project.state_revision`**；有实际修改时一次性保存全部变更、记下前后快照、推进 `project.state_revision` 与本批次 `expected_state_revision`、记下防重记录；有任意一条过期就整批撤回返 `40903`，有目标或统计项冲突就整批撤回返 `40907`。 |
| `P2-07` | 防连点、分次确认与断网重发保护 | 1. 活跃批次与 0 建议批次复用保证连点或分次确认后再点比对不会重复建建议；`project_task.UNIQUE(origin_minutes_item_id)` 和 `project_fact.UNIQUE(project_id, metric_key)` 从数据库层彻底防重。<br>2. 归属确认、项目更新确认、任务跨项目迁移和人工补录，都按各自业务范围 `scope` + 小写 UUID `request_id` 记入 `idempotency_record`：**一律先查成功记录，再查版本是否过期**——断网没收到回复时原样重发直接返回上次成功结果，同编号改参数返 `40906`。<br>3. 同一批次分次确认时，已经确认的修改会同步推进本批次的 `expected_state_revision`，不影响同批还没审的建议；如果其他会议改了本项目，或者本场会改了原文/重生成了纪要/改了归属，就把受影响的未完结批次里剩余建议标为过期（`stale`）。 |
| `P2-08` | 四类纠错入口、错归任务迁移与晚到转写防护 | 发现错误按出错位置直接改：<br>1. **转写错了**：回录音校对页改错字并重新确认 → 切新版生效原文、标 `needs_regenerate = true`、未完结批次标 `stale` → 重生成纪要后重新归属比对。<br>2. **整理理解错了**：在纪要页改完保存（版本号加 1；如果删了条目同步把它的归属标为 `superseded` 并推高归属版本）→ 未完结批次标 `stale` → 重新比对。<br>3. **项目归错了**：还没同步进项目的直接改归属即可；**如果来源行动项之前已经在旧项目建好了 `project_task`**，调用跨项目迁移接口（带 `request_id` 防重），在**一次人工确认保存内**完成：① 核对原项目、目标项目和任务版本一致；如果来源行动项仍有效（没被隐藏删除且不在待核对区），确保目标项目与来源会议存在或同时建立已确认关联 `meeting_project(confirmed)` 并同步更新 `meeting_item_allocation`、推进 `allocation_revision`（如果来源条目已被隐藏删除，则只迁任务本身、不复活旧归属）；② 把原 `project_task`（保留原 `id` 和 `origin_minutes_item_id` 不变）的 `project_id` 迁到目标项目，并在目标项目内分配新的 `task_code`；③ 在旧项目追加一条保留原 `task_code`、原快照和原文出处的 `migrated_out` 迁出记录，保证旧项目历史依然完整可查；④ 同时推进两个项目的 `state_revision`、把受影响的未完结批次标为 `stale` 并保存防重记录。<br>4. **后来有新进展或人工更正**：可以通过新会议同步，也可以在项目页通过人工补录/更正入口（必填来源说明、带版本检查和 `request_id`）直接追加并留快照。<br>- **音频报错与迟到转写保护**：格式不支持（`41500`）、超大小（`41300`）、云端转写失败（`50202`）或超时（`50401`）都保留已传录音和 `job_id`，支持重试或改为手动贴字；服务重启中断转写超过 90 秒自动恢复可重试。**转写结果写回数据库前必须同时检查：仍是当前 `attempt_id`、状态仍是 `transcribing`、且未超过超时时限**；超时晚到或晚于人工确认到达的旧转写结果一律丢弃，绝不覆盖新内容。 |

---

### 3.3 阶段三：多源决策分析与语音问答

| 编号 | 功能模块 | 详细说明与验收要点 |
| --- | --- | --- |
| `P3-01` | 决策主题与 3–5 份多格式材料管理 | 创建决策主题，在主题下管理 3–5 份有效关联材料，支持四种来源：① **一键导入已保存的会议纪要**（保存快照并记下源纪要 ID 和版本，源纪要改过后支持手动点「同步新版本」）；② **在线粘贴和上传 `.txt` / `.md`**；③ **上传 `.docx` / `.xlsx`**（单文件默认 ≤10 MB，超限返 `41300`；Word 按顺序提标题、段落和 Markdown 表格，Excel 按表名提 Markdown 表格并跳过空表；空文件返 `42210`，损坏返 `42214`）；④ **上传 `.pdf`**（按页提文本并在每页前固定加 `[第 N 页]`；加密、损坏或纯扫描图片 PDF 返 `42214` 提醒先转文字或粘贴）。<br>- 所有格式统一转成标准文本，记清来源信息（文件名、类型、上传时间、版本、页码/工作表/段落）并按完整字符分句。<br>- 同主题材料改动排队保存：满 5 份时仍允许修改、重传或同步已有材料；重复导入同一份未归档纪要直接返回已有材料不重复建；新增超过 5 份或少于 3 份点开始分析都返 `42211`。 |
| `P3-02` | 材料只读版本与历史永久可查 | 每次新建、编辑、重传文件或同步纪要都生成只读新版本（`v1, v2, ...`）；删除材料采用归档（写 `archived_at`），归档后不参与新分析，但历史版本永久只读可查（带 `is_archived: true`），保证以前做过的分析点出处时依然能看到当时的内容。 |
| `P3-03` | 打字提问与按住说话（提交前可改错字） | 支持直接打字或**按住说话**单轮语音提问：松手上传短音频调用云端语音转文字，**先把转出的字填回输入框让用户改错字**，再由用户点「提交分析」（提交时同步把改后的最终问题存进 `speech_job.final_text` 并标为 `confirmed`）。没给麦克风权限或转写失败时提醒用户，可直接改用打字提问。 |
| `P3-04` | 长度预算检查、五步分析与五段展示 | 后端按锁定版本的 3–5 份有效材料组织提问内容：`SYSTEM`（严禁编造、分开事实和推断建议、有矛盾必须指出来不替用户选边、资料不够说明缺什么、每条关键内容附出处）+ `USER`（用户最终问题）+ `CONTEXT`（逐份标明材料编号、标题、类型、版本、页码/工作表/段落和句号）。<br>- **长度检查**：发给模型前先按模型最大输入长度算好总字数并留出回答空间；超长返回 `41300` 引导用户精简，**绝不偷偷砍掉可能包含矛盾的段落**。<br>- **五步分析逻辑**：按「① 提取事实 → ② 按主体/时间/标准比对 → ③ 找出冲突 → ④ 列出缺的条件 → ⑤ 给出综合判断与下一步建议」生成，界面固定用五段展示（① **核心事实** `core_facts`，标 `fact`；② **支持依据** `supporting_evidence`；③ **冲突点** `conflicts`；④ **前置缺口** `missing_info_gaps`；⑤ **综合判断与建议下一步** `next_actions`，直接回答用户问题并清楚标为 `inference` 推断或 `recommendation` 建议）。 |
| `P3-05` | 五项保护规则与依据不足处理 | 回答正式发布前必须过五项检查：<br>1. **拦截假出处、逐边核对冲突、不足时改标「依据不足」**：逐条核对引用的 `material_revision_id` 确实属于本次分析、**`material_id` 与该版本实际所属材料一致**、且切出的字与引文完全一致；无效或瞎编的引用从正式事实和冲突里撤出，放进 `unverified_warnings` 且前端不显示假链接；**跨材料冲突分左右两方（`side_a_refs[]` 与 `side_b_refs[]`）逐边核对，过滤后必须两边各自至少留有 1 条合法证据、且两边合计涉及 ≥2 份不同材料（不同 `material_id`）**（任一边证据全没了，或所有合法证据全在同一边，都移进 `unverified_warnings`）；**如果撤掉无效证据后，剩下的合法事实撑不起原来的综合判断，后端自动把结论标为 `insufficient_evidence`（依据不足）并提示人工复核**。<br>2. **材料冲突并列展示**：保留双方出处，不替用户拍板。<br>3. **资料不够实话实说**：在「前置缺口」列出还缺什么具体条件，允许 `core_facts` 或 `next_actions` 为空。<br>4. **格式出错不暗中重调模型**：严守同一 `request_id` 最多调 1 次模型（见 `P3-08`），首次 JSON/结构校验失败就直接记 `50201` 失败记录并保留问题和材料，由用户主动点重试（前端生成新 `request_id`）。<br>5. **锁定历史版本回查**：点任意合法出处，都打开本次分析锁定的那一版材料并高亮片段。 |
| `P3-06` | 后端流式接收、进度查询与一次性发布 | - **流式接收与进度查询**：模型接口支持时，后端用流式（SSE）接收内容并记录首字等待时间 `ttft_ms`、总耗时、结束原因 `finish_reason`、Token 用量和可用 `cached_tokens`。正式发布前，前端可通过 `GET /v1/topics/{topic_id}/decisions/requests/{request_id}` 查询进度（`preparing` / `calling_llm` / `verifying` / `succeeded` / `failed`），**发布前绝不提前展示未核对的半成品文本**；结束后返回 `answer_id` 或错误码。<br>- **一次性短事务发布与迟到拦截**：完整内容收齐并通过 `P3-05` 五项检查后，进入一次简短数据库保存，并与材料修改共用主题锁排队执行：**检查防重记录仍是 `processing` 且未超时 → 再查 `decision_topic.material_set_revision` 没被中途改动 → 写入 `decision_answer` → 记下成功结果**；如果中途材料被改过，就撤回不存答案并记 `40904` 提示用最新材料重跑；如果已经超时被标为 `failed`，则直接丢弃迟到结果绝不发布。 |
| `P3-07` | 云端语音朗读（TTS）与失败保护 | 阶段三已发布的分析结果支持点「语音朗读」听中文播报（阶段二不含朗读）：<br>- 前端调 `POST /api/v1/speech/tts` 只传 `{ decision_answer_id, voice?, format? }`（不开放任意文字合成），后端按固定五段顺序拼好朗读文本，通过云端语音朗读接口取回完整音频（默认 `audio/mpeg`，带 `Content-Type` 和 `Content-Length`）；前端用标准 `<audio>` 控件支持播放/暂停/停止/重播。<br>- 按内容+模型+音色+格式算哈希保存在 `backend/storage/tts_cache/` 复用缓存；`TTS_MODE=mock` 返回内置短音频方便离线测试。<br>- 云端朗读没配置、超时或失败（`50301`/`50401`/`50203`）给出清楚提示，不影响看文字和查出处。 |
| `P3-08` | 提问防重复、超时结束与断流重取 | 提交分析必带小写 UUID `request_id` 记入 `idempotency_record`（`scope = "decision_qa:{topic_id}"`）：调模型前先占位标为 `processing`（带 120 秒超时时限 `lease_expires_at`），保证双击、同时提交或断网重发**同一 `request_id` 严格最多只调 1 次大模型**（首次限流直记 `42901` 失败记录、首次格式错直记 `50201` 失败记录，都不暗中二次调模型）；未超时重发返 `40902` 引导查进度；**超时后，后续查进度或同编号重发会先把过期 `processing` 标为 `failed`（`50401` 超时记录），挡住迟到结果并返回 `50401`**；已结束的请求原样重发直接返回上次结果，同编号改参数返 `40906`；用户主动点重试一律用新 `request_id`。 |

#### 共享语音转写任务（`speech_job`）在阶段二与阶段三的用法对比

| 环节 | 阶段二：会议录音（`meeting_audio`） | 阶段三：按住说话提问（`topic_question`） |
| --- | --- | --- |
| **绑定对象** | 绑定 `meeting_id`，`topic_id` 留空 | 绑定 `topic_id`，`meeting_id` 留空 |
| **上传后处理** | 保存录音后调云端转文字（默认超时 90 秒），返回 `pending_review`、初稿 `raw_text` 和可选说话人轮次时间点；超时返 `50401` 和 `job_id` | 同左，转完把文字填回问题输入框 |
| **确认与保存** | 改完错字、做好说话人替换并点「确认校对稿」，写入 `final_text` 标为 `confirmed`，复用 `P1-02` 存为新版生效原文并分句 | 提交分析时带上 `speech_job_id`，核对同一主题后把改好的最终问题写回 `final_text` 并标为 `confirmed`（可重跑复用） |
| **失败与迟到保护** | 转写失败（`50202`）保留原录音和 `job_id`，可一键重试或改手动贴字；服务重启中断超 90 秒解锁可重试；**写回前必须核对仍是当前 `attempt_id`、`status='transcribing'` 且未超时，晚到的旧结果一律丢弃** | 麦克风无权限或转写失败直接改用键盘打字 |

---

## 4. 数据模型设计

### 4.1 总体数据关系图（ER 图）

在兼容现有骨架 **7 张基础表** 的基础上，按阶段一 → 阶段二（多对多关联 + 事项归属 + 轻量项目事实/风险）→ 阶段三逐步扩展：

```mermaid
erDiagram
    "会议(meeting)" ||--o{ "会议原文(meeting_document)" : "多版本原文(1:N)"
    "会议原文(meeting_document)" ||--o{ "原文分句(meeting_segment)" : "分句位置(1:N)"
    "会议(meeting)" ||--o| "会议纪要(minutes)" : "当前纪要(1:1)"
    "会议原文(meeting_document)" |o--o{ "会议纪要(minutes)" : "绑定版本(bound)"
    "会议纪要(minutes)" ||--o{ "纪要条目(minutes_item)" : "结论/议题/待办(1:N)"
    "会议纪要(minutes)" |o--o{ "模型调用日志(llm_call_log)" : "调用记录(logs)"
    "会议(meeting)" |o--o{ "语音转写任务(speech_job)" : "会议录音(P2·二选一)"

    "项目(project)" ||--o{ "会议项目关联(meeting_project)" : "多对多(M:N)"
    "会议(meeting)" ||--o{ "会议项目关联(meeting_project)" : "多对多(M:N)"
    "纪要条目(minutes_item)" |o--o| "事项项目归属(meeting_item_allocation)" : "最多归1个项目(0..1)"
    "项目(project)" |o--o{ "事项项目归属(meeting_item_allocation)" : "归入项目(alloc)"
    "项目(project)" ||--o{ "项目任务(project_task)" : "任务清单(owns)"
    "项目(project)" ||--o{ "项目事实与风险(project_fact)" : "事实与风险(owns)"
    "项目(project)" ||--o{ "项目更新批次(project_review)" : "按项目比对(review)"
    "会议(meeting)" ||--o{ "项目更新批次(project_review)" : "来源会议(meeting)"
    "项目更新批次(project_review)" ||--o{ "任务变更记录(task_change)" : "建议与历史(1:N)"
    "项目更新批次(project_review)" ||--o{ "事实变更记录(fact_change)" : "建议与历史(1:N)"
    "项目任务(project_task)" |o--o{ "任务变更记录(task_change)" : "目标任务(target)"
    "项目事实与风险(project_fact)" |o--o{ "事实变更记录(fact_change)" : "目标事实(target)"
    "纪要条目(minutes_item)" |o--o| "项目任务(project_task)" : "首次来源(origin)"

    "决策主题(decision_topic)" ||--o{ "主题材料(topic_material)" : "有效材料(分析需3-5份)"
    "会议纪要(minutes)" |o--o{ "主题材料(topic_material)" : "导入纪要(import)"
    "主题材料(topic_material)" ||--o{ "材料版本(material_revision)" : "历史版本(1:N)"
    "决策主题(decision_topic)" |o--o{ "语音转写任务(speech_job)" : "语音提问(P3·二选一)"
    "决策主题(decision_topic)" ||--o{ "决策分析记录(decision_answer)" : "问答历史(1:N)"
    "语音转写任务(speech_job)" |o--o{ "决策分析记录(decision_answer)" : "关联语音(voice)"
```

### 4.2 阶段一基础表（迁移 `001_phase1_base`，兼容现有 7 张表）

| 数据表 | 核心字段说明 | 约束与防误删保护 |
| --- | --- | --- |
| `meeting`（会议） | `id`、`title`（必填）、`meeting_date`（必填，本地日期 `YYYY-MM-DD`）、`meeting_hour`（必填，整点小时 `00:00`–`23:00`）、`participants`（选填，留空时由模型从对话上下文识别回填）、`allocation_revision`（归属版本号，初始 0）、`model_name`、`deleted`（软删除标记）、时间字段 | 阶段一不依赖项目表；禁止真删除 |
| `meeting_document`（会议原文） | `id`、`meeting_id`、`version`（从 1 递增）、`active_meeting_id`（生效版填 `meeting_id`，旧版为 `NULL`）、`raw_text`、`normalized_text`、`content_hash`、`char_count`、`estimated_tokens`、时间字段 | 禁止连带真删（`RESTRICT`）；`UNIQUE(meeting_id, version)` 与 `UNIQUE(active_meeting_id)` 在 SQLite 和 MySQL 中都保证每场会最多 1 份生效原文 |
| `meeting_segment`（原文分句） | `id`、`document_id`、`segment_index`、`speaker`、`text`、`char_start`、`char_end`、`uncertain`（**阶段二可选**，不确定标记） | 随原文删除（`CASCADE`）；`UNIQUE(document_id, segment_index)`；按完整字符计数 |
| `minutes`（会议纪要） | `id`、`meeting_id`（唯一）、`document_id`（可空）、`status`（`pending`/`generating`/`saved`/`failed`）、`needs_regenerate`、`generation_attempt_id`、`target_document_id`、`source_content_hash`、`base_revision_no`、`lease_expires_at`、`last_generation_error`、`summary`、`summary_source_refs`、`revision_no`、模型与统计字段 | `RESTRICT`；人工保存与覆盖重生成都把 `revision_no` 加 1 |
| `minutes_item`（纪要条目） | `id`、`minutes_id`、`item_type`（`conclusion`/`question`/`action_item`）、`ordinal`、`content`、`owner`、`owner_status`、`due_date`、`due_date_raw`、`due_date_status`、`due_time_display`（单栏展示时间，可空）、`status`、`confidence`（0–100 整数）、`confirmation_source`（`ai_confirmed`/`manual_confirmed`/`unconfirmed`）、`source_refs`、`evidence_status`（`verified`/`needs_review`/`manual`）、`review_hint`（优先检查提示，可空）、`is_manually_edited`、`deleted_at` | `RESTRICT`；删除或重生成只写 `deleted_at`，保留 ID 不破坏阶段二历史关联 |
| `llm_call_log`（模型调用日志） | `id`、`trace_id`、`attempt_no`、`biz_type`（`minutes_extract`/`item_allocate`/`project_diff`/`decision_qa`）、`minutes_id`（可空）、`biz_id`、`provider`、`model_name`、`prompt_version`、`ttft_ms`（可空）、`latency_ms`、`finish_reason`、`prompt_tokens`、`completion_tokens`、`cached_tokens`（可空）、`retried`、`status`、`error_category`、`error_message`、`response_excerpt` | 独立保存，不受人工编辑或重生成影响 |
| `audit_log`（修改记录） | `id`、`biz_type`、`biz_id`、`action`（`edit` / `regenerate_overwrite` / `allocation_update` / `task_migrate` / `manual_project_change`）、`before_json`、`after_json`、`trace_id`、`created_at` | 记录每次人工编辑、重生成、改归属、迁任务和人工补录的前后内容 |

### 4.3 阶段二扩展表（迁移 `002_phase2_projects`，含多对多归属与轻量项目状态）

> **旧库平滑升级规则**：新库直接建下列多对多和项目状态表；如果存在早期单项目旧库（带 `project.task_set_revision`、`meeting.project_id`、旧 `task_review` 与旧 `task_change`），升级脚本按四步无损迁移：① 把 `project.task_set_revision` 迁为 `project.state_revision`；② 把非空 `meeting.project_id` 回填为 `meeting_project(relation_source='confirmed')`；③ 把旧 `task_review` 迁为 `project_review`（`allocation_revision=0`、`base_state_revision=base_task_set_revision`、`expected_state_revision=expected_task_set_revision`），并给旧 `task_change` 补填对应 `project_id` 保持历史完整；④ 为已有 `project_task.origin_minutes_item_id` 回填 `meeting_item_allocation`：来源条目未隐藏且不在待核对区的写 `confirmed`，来源条目已隐藏删除的历史任务写 `superseded`（不破坏有效归属规则）。验证新旧查询结果一致后再切换主读写。

| 数据表 | 核心字段说明 | 约束与防误删保护 |
| --- | --- | --- |
| `project`（项目） | `id`、`name`、`description`、`state_revision`（项目状态总版本号，初始 0）、`deleted`、时间字段 | 只有任务清单、关键事实/风险或跨项目迁移产生实际改动时才加 1 |
| `meeting_project`（会议与项目关联） | `id`、`meeting_id`、`project_id`、`relation_source`（`candidate`/`confirmed`）、`confirmed_at`、时间字段 | `UNIQUE(meeting_id, project_id)`；外键均 `RESTRICT`；支撑 `?project_id=` 筛选 |
| `meeting_draft_project`（新建项目建议映射） | `id`、`meeting_id`、`draft_key`、`project_id`、`created_at` | `UNIQUE(meeting_id, draft_key)`；外键均 `RESTRICT`；保证同批或分批采纳同一 `draft_key` 复用同一个新建项目 |
| `meeting_item_allocation`（事项项目归属） | `id`、`meeting_id`、`minutes_item_id`、`project_id`（可空，待确认时为 `NULL`）、`proposed_new_project_name`（可空）、`draft_key`（可空）、`status`（`suggested`/`confirmed`/`unassigned`/`superseded`）、`confirmed_at`、时间字段 | `UNIQUE(minutes_item_id)`（每条最多归 1 个项目）；外键均 `RESTRICT`；保存事务内强核对条目属于本会当前纪要、未隐藏且不在待核对区，且 `confirmed` 时对应 `(meeting_id, project_id)` 已有已确认关联；条目重生成或删除时原行置 `superseded` 退出有效查询 |
| `speech_job`（语音转写任务） | `id`、`purpose`（`meeting_audio`/`topic_question`）、`meeting_id`（可空）、`topic_id`（**阶段三添加**，可空）、`request_id`（小写 UUID，唯一）、`audio_path`、`audio_sha256`、`mime_type`、`file_size`、`status`（`uploaded`/`transcribing`/`pending_review`/`confirmed`/`failed`）、`attempt_id`、`lease_expires_at`、`raw_text`、`raw_segments_json`、`speaker_map_json`、`final_text`、`provider`、错误码与说明 | 外键均 `RESTRICT`；程序保证会议录音与主题提问二选一；**写回转写结果时必须核对当前 `attempt_id`、`status='transcribing'` 且未超时，防止迟到结果覆盖** |
| `project_task`（项目任务清单） | `id`、`project_id`、`task_code`（如 `T-001`）、`origin_minutes_item_id`（可空，唯一）、`title`、`description`、负责人及三种状态、截止时间及三种状态、`progress_note`、`status`（`todo`/`in_progress`/`done`/`cancelled`）、`revision_no`、`last_source_meeting_id` | `UNIQUE(project_id, task_code)`、`UNIQUE(origin_minutes_item_id)`；外键均 `RESTRICT`；错归时迁移原记录并重新分配目标项目内的 `task_code` |
| `project_fact`（项目关键事实/数字与风险） | `id`、`project_id`、`fact_code`（如 `F-001`）、`fact_type`（`arrangement`/`metric`/`risk`/`scope`）、`metric_key`（`fact_type='metric'` 时必填且转小写下划线，其他类为 `NULL`）、`title`、`current_value`、`status`（`active`/`resolved`/`conflict`/`archived`）、`conflict_notes`、`revision_no`、`last_source_meeting_id`、`origin_minutes_item_id`（可空） | `UNIQUE(project_id, fact_code)` 与 **`UNIQUE(project_id, metric_key)`**（SQLite 与 MySQL 都允许多个 `NULL` 且保证非空统计项唯一）；外键均 `RESTRICT`；已归档统计项再出现时恢复原记录不重复建 |
| `project_review`（项目更新批次） | `id`、`project_id`、`meeting_id`、`minutes_id`、`minutes_revision`、`allocation_revision`、`base_state_revision`、`expected_state_revision`、`status`（`generating`/`pending`/`partially_resolved`/`resolved`/`stale`/`failed`）、`lease_expires_at` | `UNIQUE(project_id, meeting_id, minutes_revision, allocation_revision, base_state_revision)`；外键均 `RESTRICT`；**严禁真删除任何包含 `applied` 记录的批次**，保护历史 |
| `task_change`（任务变更建议与历史） | `id`、`review_id`（可空，人工补录或迁出记录可只挂项目）、`project_id`、`ordinal`、`change_type`（`create`/`progress_update`/`complete`/`modify`/`cancel`/`migrated_out`/`manual_edit`）、`target_task_id`（可空）、`candidates_json`、`needs_target_selection`、`source_minutes_item_id`（可空）、`expected_task_revision`、`source_refs`（含 `document_id` 或人工来源说明）、`proposed_payload`、`before_snapshot`、`after_snapshot`、`change_reason`、`status`（`pending`/`applied`/`rejected`/`stale`）、`resolve_request_id`、`resolved_at` | `UNIQUE(review_id, ordinal)`；外键均 `RESTRICT`（禁止真删除破坏已生效历史）；`applied` 行构成完整任务和迁出历史 |
| `fact_change`（事实/数字/风险变更与历史） | `id`、`review_id`（可空，支持人工补录）、`project_id`、`ordinal`、`change_type`（`create`/`update`/`resolve`/`mark_conflict`/`archive`/`restore`/`manual_edit`）、`target_fact_id`（可空）、`proposed_metric_key`（可空，用于拦截同批重复新建同统计项）、`expected_fact_revision`、`source_minutes_item_id`（可空）、`source_refs`、`proposed_payload`、`before_snapshot`、`after_snapshot`、`change_reason`、`status`（`pending`/`applied`/`rejected`/`stale`）、`resolve_request_id`、`resolved_at` | `UNIQUE(review_id, ordinal)`；外键均 `RESTRICT`；`applied` 行构成项目状态与数字变化历史 |

### 4.4 阶段三扩展表与辅助表（迁移 `003_phase3_decisions`，先建决策主题再补 `speech_job.topic_id`）

| 数据表 | 核心字段说明 | 约束与防误删保护 |
| --- | --- | --- |
| `decision_topic`（决策主题） | `id`、`title`、`description`、`material_set_revision`（材料集版本号，初始 0）、`deleted`、时间字段 | 有效材料每次新增、修改、重传或归档都同步加 1 |
| `topic_material`（主题材料） | `id`、`topic_id`、`kind`（`minutes_snapshot`/`requirement`/`schedule`/`document`/`other`）、`source_minutes_id`（可空）、`current_version`、`archived_at` | 与分析发布共用主题锁排队执行，保证“已有更新不拦截、导入先去重、新增不超 5 份” |
| `material_revision`（材料只读版本） | `id`、`material_id`、`version`、`title`、`source_filename`、`source_format`（`paste`/`minutes`/`txt`/`md`/`docx`/`xlsx`/`pdf`）、`normalized_text`、`content_hash`、`char_count`、`segments_json`、`source_minutes_revision` | `UNIQUE(material_id, version)`；版本保存后不可修改 |
| `decision_answer`（决策分析记录） | `id`、`topic_id`、`speech_job_id`（可空）、`request_id`（小写 UUID）、`question_text`、`material_set_revision`、`material_snapshot_json`、`judgment_status`（`sufficient`/`insufficient_evidence`）、`result_json`（五段结果 + 核对后的出处 + `unverified_warnings`）、模型与提示词版本 | `UNIQUE(topic_id, request_id)`；在一次简短保存中完成材料版本复查、答案写入和成功记录 |
| `idempotency_record`（防重复提交记录） | `id`、`scope`、`request_id`（小写 UUID）、`request_hash`、`status`（`processing`/`succeeded`/`failed`）、`stage`（可空，供阶段三查进度：`preparing`/`calling_llm`/`verifying`）、`response_status`、`response_body_json`、`lease_expires_at` | `UNIQUE(scope, request_id)`；阶段一随基础表建好，统一支撑阶段二/三防重复提交、进度查询和断网重发 |
| `schema_migration`（迁移记录） | `version`（`001_phase1_base` / `002_phase2_projects` / `003_phase3_decisions`）、`applied_at`、`checksum` | 记录已执行过的数据库升级，防止重复建表或漏字段 |

### 4.5 统一的出处引用格式（`source_refs[]`）

- **阶段一 / 阶段二**：`{ "document_id": 12, "segment_index": 5, "char_start": 108, "char_end": 146, "quote": "...", "match_level": "exact" }`
- **阶段三**：`{ "material_id": 3, "material_revision_id": 9, "version": 2, "segment_index": 4, "char_start": 88, "char_end": 130, "quote": "...", "match_level": "exact" }`
- **核心核对规则**：`match_level` 只能是 `exact` / `normalized` / `fuzzy` / `manual`；`char_start < char_end`，且按完整字符切出的原文必须与 `quote` 一致（阶段三还要核对 `material_id` 与该 `material_revision_id` 实际所属材料一致）。

### 4.6 双数据库兼容与并发保存原则

1. **同时兼容 SQLite 与 MySQL 8.0**：本地默认用 SQLite（开启外键和 WAL 模式），保持 `db/schema.sql` 与 ORM 模型一致（`utf8mb4`、兼容主键；不依赖 MySQL 8.0.16 之前尚未生效的 `CHECK` 约束）。普通唯一键、允许空值的唯一键（如 `UNIQUE(active_meeting_id)`、`UNIQUE(project_id, metric_key)`）和复合外键在两个数据库里都能直接用；跨表状态核对统一在保存事务内完成。所有 `request_id` 入库前统一转为小写 UUID。
2. **慢操作不占数据库锁**：调大模型（含流式接收）、云端语音转文字/朗读、解析文档都在数据库事务外执行；拿到完整结果并核对通过后再做一次简短写入——**MySQL 用行锁（`SELECT ... FOR UPDATE`）或带版本号条件更新，SQLite 用短写事务（`BEGIN IMMEDIATE`）配合版本号条件更新**，出错自动撤回并返回规范错误码。

---

## 5. 技术架构、接口清单与错误处理

### 5.1 技术栈与代码分层

- **前端**：Vue 3.5+ + TypeScript 6 + Vite 8 + Element Plus 2.14+ + Vue Router。`frontend/src/api/client.ts` 保持 `baseURL: '/api'`，业务路径写 `/v1/...`（本地 Vite 代理到 `127.0.0.1:8000`）。普通请求超时 15 秒，模型/语音/文档解析超时 60–120 秒；导出和音频接口出错时自动把报错文件流还原成统一 JSON 错误。
- **后端**：FastAPI + Pydantic v2 + SQLAlchemy 2.0 + `openai` SDK + `httpx` + `python-docx` + `openpyxl` + `pypdf` + `pytest`。
- **代码分层**：按 `api/ → services/ → models/ & schemas/ → core/ & db/` 单向调用，不反向引用；`main.py` 只做初始化和挂载路由。

### 5.2 核心 REST API 清单

| 模块 | 方法与路径（相对 `/api`） | 主要功能与关键参数 |
| --- | --- | --- |
| **系统** | `GET /health`（无 `/api` 前缀） | 服务与数据库健康检查 |
| | `GET /v1/time` | 保留现有服务器时间接口 |
| | `GET /v1/system/capabilities` | 返回 `llm`、`asr`、`tts` 各自模式、可用状态、流式支持以及文本/音频/文档上限 |
| **项目（阶段二）** | `GET/POST /v1/projects`<br>`GET/PATCH/DELETE /v1/projects/{project_id}` | 列表、新建、编辑及删除项目；详情返回项目版本和关联会议及其待同步标记，任务与事实由各自清单接口读取 |
| **会议（阶段一/二）** | `GET/POST /v1/meetings`<br>`POST /v1/meetings/extract-metadata`<br>`GET/PATCH/DELETE /v1/meetings/{meeting_id}` | 会议列表（`?project_id=` 查 `meeting_project` 关联、`?q=` 搜标题，默认不含已删）；新建会议（主题、`meeting_date`、`meeting_hour` 必填，参会人选填；文字模式传文本或上传 `.txt` / `.docx`，录音模式先建会再上传）；**快速提取元信息**（免思考模式提取主题、日期、整点与参会人）；详情；**编辑主题（修改主题、日期、小时、参会人并同步系统摘要头两行、记审计日志）**；二次确认软删除 |
| | `POST /v1/meetings/{meeting_id}/documents`<br>`GET /v1/meetings/{meeting_id}/document`<br>`GET /v1/meetings/{meeting_id}/documents/{document_id}` | 提交/修改原文（已有纪要需 `confirm_overwrite=true`，生成中返 `40902`，改完使未完结项目批次过期）；查当前生效原文和分段；按 `document_id` 只读回查历史版本（已删会议带 `is_deleted`） |
| | `GET /v1/meetings/{meeting_id}/audit-logs` | 查询会议及纪要的人工修改、分项重生成、替换原文和编辑主题记录 |
| **纪要（阶段一）** | `POST /v1/meetings/{meeting_id}/minutes:generate`<br>`GET /v1/meetings/{meeting_id}/minutes` | 生成或分项重生成纪要（`{ mode?: "ensure"\|"regenerate", scope?: "all"\|"summary"\|"items", confirm_overwrite?: boolean, guidance?: string }`：`ensure` 只复用 `saved`；`regenerate` 没确认返 `40908`，支持 `summary` 结合当前已保存事项重写摘要、`items` 基于最新原文重写结论/行动项/待确认并置 `summary_needs_regenerate=true`、`all` 全部重写并清双提示，失败保旧稿与原标记）；查纪要详情（含 `needs_regenerate` 与 `summary_needs_regenerate`） |
| | `PATCH /v1/minutes/{minutes_id}` | 保存人工修改：必带 `revision_no`（生成中 `40902`）；支持改摘要和按 ID 增改删/确认条目（支持新增待确认行动项 `confirmation_source="unconfirmed"`）；仅改卡片不自动重写摘要，改为置 `summary_needs_regenerate=true` 提示按需重生成摘要；冲突返 `40901` |
| | `GET /v1/minutes/{minutes_id}/export?format=docx\|xlsx\|md` | 导出已保存最新纪要为 Word、Excel 或 Markdown |
| **语音（阶段二/三）** | `POST /v1/meetings/{meeting_id}/audio`<br>`POST /v1/topics/{topic_id}/question-audio` | 上传会议短音频或语音提问音频（带小写 UUID `request_id`）并自动调云端语音转文字 |
| | `GET /v1/speech/jobs/{job_id}`<br>`GET /v1/speech/jobs/{job_id}/audio`<br>`POST /v1/speech/jobs/{job_id}:transcribe` | 查转写结果（含可选句级时间点）、播放已传音频、转写失败重试（写回时必核对 `attempt_id` 与未超时） |
| | `POST /v1/meetings/{meeting_id}/audio/{job_id}:confirm` | 提交改完错字的文本、说话人替换表 `speaker_map` 和可选不确定标记，复用 `P1-02` 写入生效原文与分句（已有纪要需 `confirm_overwrite=true`） |
| | `POST /v1/speech/tts` | 只传 `{ decision_answer_id, voice?, format? }`，调云端朗读返回完整音频并按哈希缓存（`mock` 返回内置音频） |
| **归属与项目同步（阶段二）** | `POST /v1/meetings/{meeting_id}/allocations:suggest`<br>`GET /v1/meetings/{meeting_id}/allocations`<br>`POST /v1/meetings/{meeting_id}/allocations:confirm` | 生成/查询事项项目归属建议；人工确认归属必传 `{ request_id, expected_minutes_revision, expected_allocation_revision, new_projects?: [{ draft_key, name, description? }], allocations: [{ minutes_item_id, decision: "assign_existing"\|"assign_new"\|"unassign", project_id?, draft_key? }] }`，先查成功记录，一次保存内完成跨表核对、按 `(meeting_id, draft_key)` 防重建项目、写已确认关联与推高 `allocation_revision` |
| | `GET /v1/projects/{project_id}/tasks`<br>`GET /v1/tasks/{task_id}/history`<br>`GET /v1/projects/{project_id}/facts`<br>`GET /v1/projects/{project_id}/history` | 只读查询项目任务清单、单任务变化历史（含迁出记录）、项目关键事实/数字/风险当前值及项目完整变化时间线 |
| | `POST /v1/projects/{project_id}/manual-changes`<br>`POST /v1/tasks/{task_id}:migrate` | **人工项目写入接口**：① `manual-changes` 用于人工补录或更正任务/事实/风险（必带 `request_id`、`expected_state_revision`、`entity_type: "task"\|"fact"`、变更内容与必填来源说明 `change_reason`）；② `tasks/{task_id}:migrate` 用于错归任务跨项目一次迁移（必带 `request_id`、`target_project_id`、`expected_source_state_revision`、`expected_target_state_revision`、`expected_task_revision`、`change_reason`，旧项目留 `migrated_out` 历史并同时推进两边 `state_revision`） |
| | `POST /v1/projects/{project_id}/meetings/{meeting_id}/reviews:generate`<br>`GET /v1/projects/{project_id}/meetings/{meeting_id}/reviews/latest` | 检查纪要已保存且非待重生成、已有已确认关联且至少有 1 条有效已确认事项（否则返 `40903`/`42215`）；优先复用 `expected_state_revision == project.state_revision` 的活跃批次，或返回 0 建议缓存 / 恢复失败或超时占位，仅拿本项目已确认条目比对并在重检三层版本后保存 |
| | `POST /v1/project-reviews/{review_id}:resolve` | 统一确认项目更新批次：必带 `{ request_id, task_decisions?: [{ change_id, decision: "apply_existing"\|"create_new"\|"reject", target_task_id? }], fact_decisions?: [{ change_id, decision: "apply_existing"\|"create_new"\|"reject", target_fact_id? }] }`；先查成功记录，锁表核对版本和归属、查 `40907` 目标或统计项冲突、一次性保存（纯拒绝不推进 `state_revision`） |
| **决策主题与材料（阶段三）** | `GET/POST /v1/topics`<br>`GET /v1/topics/{topic_id}` | 主题列表、新建主题、主题详情（含 `material_set_revision` 和有效材料数） |
| | `GET/POST /v1/topics/{topic_id}/materials`<br>`POST /v1/topics/{topic_id}/materials/upload`<br>`POST /v1/materials/{material_id}/upload`<br>`PATCH/DELETE /v1/materials/{material_id}` | 材料列表；粘贴或一键导入纪要；上传 `.txt`/`.md`/`.docx`/`.xlsx`/`.pdf` 新增材料；重传文件更新已有材料（满 5 份仍允许）；编辑或同步纪要新版本；归档材料 |
| | `GET /v1/materials/{material_id}/revisions/{version}` | 只读查看任意历史版本正文和分句（已归档带 `is_archived: true`） |
| **决策分析（阶段三）** | `POST /v1/topics/{topic_id}/decisions`<br>`GET /v1/topics/{topic_id}/decisions/requests/{request_id}`<br>`GET /v1/topics/{topic_id}/decisions`<br>`GET /v1/decisions/{answer_id}` | 提交问题分析（小写 UUID `request_id`、最终问题文本、可选 `speech_job_id`；同编号严格最多调 1 次模型）；**按 `request_id` 查发布前进度（`preparing`/`calling_llm`/`verifying`）或终态结果（`answer_id` / 错误码）**；查看已发布的历史分析列表与详情 |

### 5.3 统一返回格式与常见错误码

所有 JSON 响应统一返回 `{ "code": 0, "message": "ok", "data": ..., "trace_id": "..." }`：

| HTTP | 错误码 | 什么时候触发 | 页面怎么提示用户 |
| --- | --- | --- | --- |
| `404` | `40401 RESOURCE_NOT_FOUND` | 记录不存在或已删（历史只读回查除外） | 提示无法访问，提供返回列表按钮 |
| `409` | `40901 REVISION_CONFLICT` | 编辑纪要、任务或事实时，别人已经改过更新的版本 | 保留草稿，提示刷新合并 |
| `409` | `40902 OPERATION_IN_PROGRESS` | 生成纪要期间重复点生成/改原文/保存，或同一请求/批次正在处理 | 提示正在处理并自动刷新进度 |
| `409` | `40903 REVIEW_STALE` | 确认归属/项目更新或发起比对前，项目状态、纪要或归属已变、原文待重生成，或试图在普通归属页改走已建任务的条目 | 提示已过期或需走任务迁移，提供刷新/重新比对/迁移入口 |
| `409` | `40904 MATERIAL_SET_CHANGED` | 决策分析中途材料被改过 | 提示材料已更新，提供一键「用最新材料重跑」 |
| `409` | `40905 TRANSCRIPT_NOT_CONFIRMED` | 录音校对稿还没确认就点生成纪要 | 自动跳到校对区提醒先确认 |
| `409` | `40906 IDEMPOTENCY_CONFLICT` | 同一个 `request_id` 传了不一样的参数 | 提示重复请求参数不一致并刷新页面 |
| `409` | `40907 DUPLICATE_TARGET_ENTITY` | 同批确认中两条建议改同一个任务/事实，或两条新建事实撞同一个统计项 `metric_key` | 高亮冲突条目，请用户调整后再交 |
| `409` | `40908 OVERWRITE_CONFIRMATION_REQUIRED` | 已有纪要时改原文或重生成，没传二次确认标记 | 弹二次确认框，确认后再继续 |
| `413` | `41300 INPUT_TOO_LARGE` | 音频、原文、单文档或阶段三多材料总长度超上限 | 显示当前大小和允许上限，引导精简 |
| `415` | `41500 MEDIA_UNSUPPORTED` | 上传了不支持的音频或文档格式 | 显示允许上传的格式列表 |
| `422` | `42200 VALIDATION_ERROR` | 参数格式、模型配置或必填项不对 | 在对应字段给出错误提示 |
| `422` | `42210 EMPTY_TEXT` | 清洗后原文、材料、解析后文档或问题为空 | 标红提醒不能为空，保留其他已填内容 |
| `422` | `42211 INVALID_MATERIAL_COUNT` | 阶段三有效材料不到 3 份，或新增超过 5 份 | 提醒有效材料须保持在 3–5 份 |
| `422` | `42212 INVALID_EVIDENCE` | 原文位置越界或切出的字和引文对不上 | 提醒重新选定原文片段 |
| `422` | `42213 INVALID_CANDIDATE_SELECTION` | 选的条目/候选任务/项目不合法、跨会选错，或没来源行动项却想转新任务 | 高亮该条请用户重选 |
| `422` | `42214 UNREADABLE_DOCUMENT` | Word/Excel/PDF 损坏、加密或是纯扫描图片 PDF | 提示提不出文字，引导转文字或粘贴 |
| `422` | `42215 PROJECT_ALLOCATION_NOT_CONFIRMED` | 发起项目比对时还没确认项目关联，或该项目下没有任何已确认事项 | 引导先去事项归属区确认归属 |
| `429` | `42901 PROVIDER_RATE_LIMITED` | 阶段一/二间隔重试后仍限流，或阶段三单次调用首次遇到限流 | 提示稍后重试并保留输入 |
| `502` | `50201 LLM_OUTPUT_INVALID` | 阶段一/二自动修 1 次后格式仍错，或阶段三单次调用输出格式不对 | 保留输入和草稿，支持用户主动重试 |
| `502` | `50202 ASR_FAILED` | 云端语音转文字失败（返回 `job_id`） | 提供「重试转写」和「改为手动粘贴」 |
| `502` | `50203 TTS_FAILED` | 云端语音朗读合成失败 | 提示朗读失败，不影响看文字和出处 |
| `503` | `50301 PROVIDER_UNAVAILABLE` | 没配 API Key、密钥失效或接口连不上 | 提醒检查 `backend/.env` 或切 `mock` |
| `504` | `50401 PROVIDER_TIMEOUT` | 上游模型、转文字或朗读超时 | 保留草稿，提供查进度或新重试按钮 |
| `500` | `50000 INTERNAL_ERROR` | 服务端意外出错 | 给出友好提示和 `trace_id` 方便查日志 |

### 5.4 外部服务配置与仓库安全规范

1. **三类外部服务独立配置（`backend/.env`）**：
   - 大模型：`LLM_MODE`（`mock` / `openai`）、`LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL`、`LLM_TEMPERATURE`（结构化任务默认 `0.2`）、`LLM_MAX_TOKENS`、`LLM_STREAM_UPSTREAM`（默认 `true`）
   - 语音转文字：`ASR_MODE`（`mock` / `cloud`）、`ASR_PROVIDER`、`ASR_BASE_URL`、`ASR_API_KEY`、`ASR_MODEL`
   - 语音朗读：`TTS_MODE`（`mock` / `cloud`）、`TTS_PROVIDER`、`TTS_BASE_URL`、`TTS_API_KEY`、`TTS_MODEL`、`TTS_VOICE`
2. **默认兼容参考配置（以阿里云百炼为例，可随时切到 DeepSeek 等其他兼容服务）**：
   - **大模型**：`qwen-plus`（OpenAI 兼容 Chat Completions，支持结构化输出和流式用量/缓存统计）；
   - **短音频转文字**：`qwen-audio-3.1-asr-flash-filetrans`（百炼文件转写，使用声学说话人分离）；
   - **中文语音朗读**：`cosyvoice-v3-plus`（非实时 HTTP 接口，后端取回完整音频后按本地缓存给前端播放）；
   - 上线联调前须在目标地域和空间完成一次真实端到端测试。
3. **代码仓库与数据安全**：
   - 主仓库统一维护在 `nau-camp-project/`；
   - `backend/.env`、`backend/storage/`、`backend/peixun.db*`、`logs/*.log`、`.run/` 及本地私有参考资料目录全部写入 `.gitignore`，严禁把个人密钥或未脱敏会议资料传到远程仓库；脱敏样例统一放在 `samples/`。
   - 默认只监听本机地址 `127.0.0.1`。

---

## 6. 分阶段验收清单

### 6.1 阶段一验收清单（单场会议纪要）

| 编号 | 测试场景 | 怎样算通过 |
| --- | --- | --- |
| `TC-P1-01` | 常规会议整理、必填元数据与编辑会议 | 新建会议校验主题、会议日期与小时必填（左栏日期 + 右栏整点）；留空参会人由大模型识别真实人名回填（不把“第一场会议 / 会议形式”当人名）；支持「编辑会议」修改主题/时间/参会人；摘要含主题、时间、主旨、结论与待办概况 |
| `TC-P1-02` | 一次布置多项任务与口语指派 | 多条行动项各自独立，支持口语逗号指派（如“赵宁，你明天下午五点前确认”）与带小时截止时间，负责人、截止时间和原文出处不串行，置信度 ≥ 85 自动归入行动项清单并标「AI确认」 |
| `TC-P1-03` | 引文存在但原意不支持与置信度分级 | 如“王悦提议抽奖，陈晨说今天不定”：不进已确定结论、不指派王悦负责；置信度 < 85 或未拍板项统一进「待确认事项」（按类型颜色区分，建议优先检查置顶），点「确认」后结论归入已确定结论、行动项归入行动项清单并标「人工确认」 |
| `TC-P1-04` | 缺负责人（不瞎猜） | 没提负责人显示「未提及」、待定保留任务主体，绝不从参会人里瞎填 |
| `TC-P1-05` | 单栏截止时间与相对时间换算 | 行动项截止时间合并为单栏，有明确时间（含小时）准确换算并展示，没有直接显示「未提及」 |
| `TC-P1-06` | 没有待办与空输入拦截 | 全篇无待办时行动项为空列表且其他正常；主题/时间缺失或原文清洗后为空返 `42200`/`42210`、保住表单且不调模型 |
| `TC-P1-07` | 高对比度按钮与左右联动高亮 | 所有跳转按钮配色与底色区分明显；含表情符号、生僻字和重复句时点击「查看出处」，右侧按 `document_id` 精准滚动高亮原句，左侧对应条目/摘要句同步高亮激活；改原文未重生成时，点旧纪要仍高亮旧版原文 |
| `TC-P1-08` | 默认只读、编辑定位、未保存提醒与二次确认删除 | 摘要与条目初始默认只读，点「编辑」才可改且不能为空；保存遇到空内容时顶部指出具体位置并提供跳转聚焦；离开或导出有未保存改动时弹窗三选一，保存失败保草稿；删会议/删条目都弹二次确认；重启后修改还在且 `audit_log` 可查 |
| `TC-P1-09` | 三格式导出 | `.docx`、`.xlsx`、`.md` 都能正常打开，包含会议小时时间、单栏截止时间、置信度、确认方式与已保存版本一致 |
| `TC-P1-10` | 改原文与二次确认覆盖重生成 | `regenerate` 没确认返 `40908`；首次失败可直接用 `ensure` 重试；重生成中点保存返 `40902`；重生成失败保旧稿与原标记；成功清 `needs_regenerate`、旧归属置 `superseded`、保留旧条目 ID 和历史原文 |
| `TC-P1-11` | 并发防覆盖、晚到拦截与排查日志 | 生成中改稿返 `40902`；超时后迟到的旧生成结果被四项核对拦下不覆盖新稿；临时网络/限流在时限内间隔重试；密钥错/超长直接提示；格式错修 1 次仍错返 `50201`；无依据条目进待核对区；`llm_call_log` 完整记下耗时、`finish_reason` 和 Token/缓存用量 |

### 6.2 阶段二验收清单（项目多轮跟进）

| 编号 | 测试场景 | 怎样算通过 |
| --- | --- | --- |
| `TC-P2-01` | 把关一：录音核对改字全流程 | 上传短音频 → 云端转文字 → 播放核对否定词/数字/专名 → 批量替换说话人并标不确定 → 点确认入库 → 生成纪要全走通；没确认前禁生成（`40905`） |
| `TC-P2-02` | 一场会聊两项目与新建项目防重 | 混合会议（如同时聊“分享会”和“物资借还工具”）多条事项共用同一 `draft_key` 确认后只建 1 个新项目，两项目不串项；断网原样重发 `allocations:confirm` 不重复建项目；跨会选错条目返 `42213`；仅候选关联或没已确认条目调 `reviews:generate` 返 `42215` 且不存 0 条缓存 |
| `TC-P2-03` | 持续积累验证（3 场起步 + 第 4 场） | 前 3 场整理完后，第 4 场新会议进来仍能准确判断归属、增量更新当前状态并续写历史，不用重新拼所有旧摘要 |
| `TC-P2-04` | 不同数字分开保存与风险保护 | “早期 80 人计划 → 场地容量 60 人 → 正式报名 56 人”分开保存并留历史，不把上限错改成 56；同项目同 `metric_key` 无法重复新建（同批两条新建同统计项返 `40907`，已归档同统计项再确认恢复原记录）；“设备测过但网络仍不稳定”保持网络风险开放 |
| `TC-P2-05` | 任务与事实变更、人工补录与历史快照 | 确认后自动编 `T-001` / `F-001`，进度更新、完成、改期换人（多项合并）、取消（不删记录）及 `manual-changes` 人工补录都保留前后快照和出处 |
| `TC-P2-06` | 多候选选择、冲突并存与纯拒绝 | 多候选由人工选目标或转新任务；非法选择返 `42213`；同批冲突目标返 `40907`；事实冲突保留双方出处不覆盖；纯拒绝只改批次状态、不推高 `state_revision`；没确认就刷新项目清单零变化 |
| `TC-P2-07` | 防连点、分次确认与断网重发 | 分次确认后再点比对复用 `expected_state_revision` 匹配的现有批次，不生重复建议；确认成功但没收到返回时原样重发直接返回上次结果（不多建任务/事实）；同编号改参数返 `40906` |
| `TC-P2-08` | 四类纠错、跨项目迁移与历史可查 | 转写改稿、纪要编辑、改归属或其他会议先改了项目后，旧批次提交返 `40903` 整批撤回；错归已建任务在普通归属页被拦，走 `tasks/{id}:migrate` 一次迁到目标项目（重编新号、旧项目留 `migrated_out` 历史、断网重发只迁一次）；重生成纪要、删条目或隐藏删除会议后，已生效的项目历史仍能打开当时原文 |
| `TC-P2-09` | 音频报错、晚到转写拦截与双库升级 | 格式不对（`41500`）或转写失败（`50202`）保住原录音 `job_id` 可重试或改手动贴字；重启/超时重试后旧转写晚到，以及旧结果晚于人工确认到达都被拦下不覆盖；SQLite 和 MySQL 8.0 新建及带旧 `task_review` 历史的旧库升级均通过 |

### 6.3 阶段三验收清单（多源决策分析与语音问答）

| 编号 | 测试场景 | 怎样算通过 |
| --- | --- | --- |
| `TC-P3-01` | 独立使用与多格式材料分析 | 不用先建项目，导入已保存纪要 + 上传 `.docx`/`.xlsx`/`.pdf`/`.txt`/`.md`（3–5 份），以“客户要求两周上线 vs 研发估三周 vs 测试资料没齐”提问，输出完整五段判断与建议 |
| `TC-P3-02` | 材料数量、文件边界与长度检查 | 少于 3 份不能分析、新增第 6 份拦下（`42211`），满 5 份仍允许改/重传/同步；重复导同一纪要不重复建；空文档 `42210`、加密/扫描 PDF `42214`、总长度超上限 `41300` 不偷偷截断 |
| `TC-P3-03` | 跨材料冲突与事实/建议分开 | 找出不同材料之间的矛盾并双边高亮；核心事实标 `fact` 且全有出处；判断与建议清楚标出不混淆 |
| `TC-P3-04` | 五项保护、冲突逐边核对与依据不足处理 | 编造、越界或出处对不上所属材料的引用撤进 `unverified_warnings` 且隐藏假链接；验证“一边留有两份材料、另一边证据全没了”时该冲突仍移进警告；剩下事实撑不起结论时自动标为「依据不足」；无答案时列出缺口允许空列表；首次坏 JSON 直接记 `50201` 失败记录（同编号不二次调模型） |
| `TC-P3-05` | 材料变动响应与锁定版本回查 | 改或补了一份材料后重跑，结论跟着合理变化；旧分析点出处仍打开并高亮当时的历史版本（含重传和归档后）；分析中途改材料，保存前拦下返 `40904` |
| `TC-P3-06` | 按住说话改字与朗读失败保护 | 按住录音 → 云端转文字填回输入框 → 人工改字 → 按改后的问题回答；语音朗读只读已发布答案并支持播放/暂停/停止与缓存；麦克风无权限或朗读失败提醒清楚、不影响看文字 |
| `TC-P3-07` | 发布前查进度、超时收尾与单次调用防重 | 发布前查 `requests/{request_id}` 只看到阶段进度、看不到未核对内容；上游没返回 `usage` 或 `cached_tokens` 不报错；首次限流直返 `42901` 不二次调模型；坏 JSON、断流、同时提交及超时后同编号重发都严格最多调 1 次模型（超时后条件标为 `50401` 并挡住迟到发布），同编号改参数返 `40906`，主动点重试用新编号 |

---

## 7. 三阶段研发里程碑与完成标准

研发按 **阶段一 → 阶段二 → 阶段三** 顺序推进，上一阶段全部通过后再进入下一阶段：

| 阶段 | 主要交付内容 | 完成标准 |
| --- | --- | --- |
| **阶段一：基础底座与单场会议纪要** | 补齐后端核心基础（配置、日志、`trace_id`、统一错误码、SQLite/MySQL 兼容连接、迁移表、防重表、模型重试和排查日志）与前端请求封装；实现 7 张基础表、选填信息和空值保护、多版本原文与分句、三道检查与优先检查提示、左右分栏编辑器、未保存提醒与二次确认、覆盖重生成、三格式导出 | 健康检查与能力接口正常；空库走通单场会议全流程；阶段一 11 项验收全通过；用真实长逐字稿验证定位准、不编造 |
| **阶段二：项目多轮跟进与状态留痕（已完成）** | 完成 `002`–`005` 迁移（多对多关联、项目任务与结论台账、历史事件快照、持久化后台任务队列、失源保留与改期提醒）；接通百炼云端文件转写与声学说话人分离（支持 100 MiB / 60 分钟与格式内容深度校验）；实现逐段核听校对、会议内一步归属写入（含待新建项目联动与重名拦截）、按会议时间截断的只读项目进度、4 页签项目台账、乐观锁并发编辑、改稿失源处置与删会回滚 | 后端 251 项 pytest + 前端 65 项单测全通过；SQLite 与 MySQL 8.0 迁移全通过；完成隔离库真实云端大模型/ASR 与真实浏览器全流程点选验收，并产出[阶段二测试报告](stage2-test-report.md)（14 条实测记录）与 T2 脱敏样例 |
| **阶段三：多源决策分析、语音问答与收口** | 完成 `003_phase3_decisions` 迁移；接通云端语音朗读和多格式文档解析；实现 3–5 份锁定版本材料管理、长度预算检查、后端流式接收、发布前进度查询与一次性发布、五步分析与五项保护、按住说话改字提问和缓存朗读。<br>**整体收口**：跑通全部自动化测试、前端构建与双库建表检查；写好 `README.md` 和测试记录，确认无密钥、无临时文件且私有参考目录已隔离后同步到远程仓库 | 不依赖项目模块也能单独跑通阶段三全流程；阶段三 7 项验收全通过；新环境按 `README.md` 首次启动即可一键复现全部三阶段功能 |

---

## 8. 关键产品与技术选择记录

### 8.1 本版三项核心选择

| 编号 | 选择问题 | 确定方案 | 选择原因与影响章节 |
| --- | --- | --- | --- |
| `ADR-01` | 阶段二「会议—项目」怎么关联 | **会议与项目多对多 + 每条事项最多归 1 个项目**（`meeting_project` + `meeting_item_allocation`） | 一场会常同时聊两件事，只做单项目绑定会逼着人手工拆会。`meeting_item_allocation.UNIQUE(minutes_item_id)` 保证每条事项只归 1 个项目，配合 `project_task.UNIQUE(origin_minutes_item_id)` 防止同一待办重复建任务；归错了走跨项目一次迁移。影响 §2.3、§3.2、§4.3、§5.2、`TC-P2-02/03/08`。 |
| `ADR-02` | 阶段二怎么记录项目状态和数字 | **任务清单 + 轻量 `project_fact` / `fact_change`**（共用 `project.state_revision` 和同一确认批次） | 光靠任务表记不下“场地能坐 60 人 vs 报名 56 人”“网络风险还在”这类信息；加一张轻量事实/风险表，用 `UNIQUE(project_id, metric_key)` 防同一统计项重复创建，并和任务走同一确认流程，不臃肿又能防止数字互相覆盖。影响 §3.2、§4.3、§5.2、`TC-P2-04/06`。 |
| `ADR-03` | 阶段三流式输出做到哪一层 | **后端用流式收模型内容并记耗时/用量，前端只看阶段进度，核对全通过后一次性发布答案** | 多源决策最怕把没核对过的假出处先吐到页面上误导人。后端流式兼顾了性能排查和严格核对，也为以后做前端流式留好了口子。影响 §2.3、§3.3、§5.2、§5.4、`TC-P3-04/07`。 |

### 8.2 后续扩展方向（不在本期范围）

如果以后要把单轮语音问答升级成**随时可插话的连续实时语音对话**，按下面三条设计推进，不影响本期功能稳定：

1. **判断“停顿多久算说完”（VAD）**：等待时间太短（如 800 毫秒）容易把用户思考时的停顿误切成两段残句，太长（如 1500 毫秒）又觉得反应慢，需要结合语义判断按场景调整。
2. **用户中途插话的三步处理**：① 分清真提问和背景音/附和声；② 立刻取消正在生成的旧回复，并**清空本地还没播完的语音队列**（防止模型停了但喇叭还在念旧答案）；③ **按用户实际听到的位置同步回对话上下文**，别让模型以为后面没播完的话用户都听到了。
3. **前台聊天与后台干活分开**：反应快的语音模型专门负责前台自然对话与判断何时接话，耗时的多资料分析、写文档或调工具任务放到后台慢慢跑，跑完再把结果通知回前台。
