# 产品需求文档（PRD）：可回查原文的会议纪要与多源决策工作台

> **文档版本** v3.9，全三阶段（T1 单场纪要 + T2 项目跟进 + T3 多源决策与全双工实时语音）已完成并验收通过
> **最后更新** 2026-12-12
> **回归结果** 后端 **493 项** pytest，前端 **123 项**单测（全站 0 个原生 `<select>`）。接口契约见 [stage1-api.md](stage1-api.md) · [stage2-api.md](stage2-api.md) · [stage3-api.md](stage3-api.md)，实测记录见 [stage1-test-report.md](stage1-test-report.md)（13 项） · [stage2-test-report.md](stage2-test-report.md)（16 项） · [stage3-test-report.md](stage3-test-report.md)（15 项）。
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
| **多份资料做决定** | 做重要判断时，要同时看会议纪要、需求文档、排期表等好几份资料，不同资料里的矛盾和缺漏很难一眼看清 | 在同一个决策主题下导入已有纪要和多格式文档（3–5 份），支持打字、上传音频、按键录音提问（点击开始录音、再次点击结束转文字，提交前可改字）及全双工实时语音对话，按五步理清**核心事实、支持依据、冲突点、缺哪些条件、综合判断与下一步建议**，每条依据都能点回原文件并支持语音朗读 | **阶段三：多源决策分析** |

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
| **决策主题** | `/topics`<br>`/topics/:id` | **主题列表与新建主题**。<br>**主题详情页**：左侧管理 **3–5 份有效材料**（一键导入已有 T1 纪要并支持同步新版，或粘贴/上传 `.txt`/`.md`/`.docx`/`.xlsx`/`.pdf`，编辑带 `expected_version` 乐观锁）；右侧支持打字、上传短音频改字提问及基于 `qwen-audio-3.1-realtime-flash` 的全双工实时语音对话（可调静音阈值、插话三步打断与后台工具调用落库），展示五段结构化结果、锁定版本原文高亮抽屉和 `qwen3-tts-flash` 缓存朗读 | **阶段三（已完成）** |

### 2.2 核心业务流程图

```mermaid
flowchart TD
    subgraph P1["阶段一：单场会议纪要"]
        A1["建会录入（主题、日期、精确到分钟的时间及原文/录音必填，参会人选填）"] --> A2["清洗文本并按完整字符分句"]
        A2 --> A3["AI 整理四类内容"]
        A3 --> A4["三道检查：查格式 -> 对原文 -> 保护缺失项"]
        A4 --> A5["人工修改、二次确认改稿重生成、保存与三格式导出"]
    end

    subgraph P2["阶段二：项目多轮跟进（录音核听 + 一步归属入账）"]
        B1["上传音频（≤100MiB/60分钟）-> 文件头校验 -> 后台云端转写"] --> B2["把关一：逐段核听、批量替换说话人与标存疑 -> 确认入库"]
        B2 --> B3["生成单场会议纪要（支持后台队列与改期相对期限提醒）"]
        B3 --> B4["AI 识别归属与写入建议（已有项目 / 待新建项目联动 / 暂不归属）"]
        B4 --> B5["把关二：按「写入方式 | 目标条目」人工核对 -> 一次原子写入项目台账"]
        B5 --> B6["4 页签项目台账、时间截断只读进度、失源处置与删会回滚"]
    end

    subgraph P3["阶段三：多源决策分析"]
        C1["准备 3–5 份锁定版本的材料（导入纪要或上传文档）"] --> C2["打字、上传音频、按键录音提问（提交前人工改字）或全双工实时语音"]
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
   - **左栏（约 58%）**：顶部返回入口显示「← 返回」，元信息展示会议主题、会议时间（精确到分钟，如 `2026-12-01 15:30`）、参会人、模型名称、最后修改时间（不显示技术性“纪要版本”），顶栏右侧依次提供**「编辑主题」「重新生成 ▾（重新生成摘要 / 重新生成事项 / 重新生成全部）」「导出 ▾（Word / Excel / Markdown）」「历史修改记录」**按钮（每种重生成弹窗均清晰说明覆盖与保留范围，并支持填写可选补充提示辅助 AI 提炼；重生成摘要前若有未保存草稿会先提示「先保存再继续 / 基于上次已保存内容继续 / 继续编辑」）。下方工具栏左侧展示保存状态，右侧在尚无纪要时显示「生成摘要」（有内容后自动隐藏），已有纪要时显示**「本次修改记录」「保存修改」**（存在未保存改动时底部同步展示悬浮操作条）。修改并保存下方事项卡片时，系统**不自动改写会议摘要**，而是在工具栏下方展示醒目的琥珀色提醒条（「事项已更新，会议摘要尚未同步，可点击「重新生成 ▾ → 重新生成摘要」按需刷新」），与「原文已改，待重新生成」提示机制保持一致。主体为四块清爽内容：**会议摘要**、**已确定结论**、**行动项清单**和合并后的**「待确认事项」**（用不同颜色标签区分待确认结论 / 待确认议题 / 待确认行动项，描述具体未决事务而非复述整段对话原文，正文不拼接「（待确认）」「（未确定）」尾缀）。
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
   - **提问与进度反馈**：在同一「向材料提问」卡片内支持打字、上传短音频、按键录音提问（点击开始录音、再次点击结束并转文字，转写结果先填回输入框经人工核对修改后再点「开始分析」）以及全双工实时语音对话。提交后界面按请求编号可视化展示当前阶段进度与已耗时（`整理材料 → 模型分析 → 核对出处 → 完成/失败`），在最终核对完成前**绝不把未核对的草稿直接展示成正式答案**。
   - **五段结果与语音朗读**：固定展示核心事实、支持依据、冲突点（左右对比两份矛盾材料）、缺哪些条件、综合判断与建议下一步（清楚标出哪些是客观事实、哪些是推断或建议）。如果去掉假出处后撑不起原结论，顶部显眼提示「依据不足」；提供播放/暂停/停止的语音朗读按钮（只朗读已经核对并保存好的答案）。

---

## 3. 分阶段功能需求

> **字段名称统一说明**：
> - `source_refs`：全文统一的原文/材料出处引用数组；
> - `action_items`：AI 返回结果里的行动项列表；`item_type = action_item`：纪要表里的行动项条目；`project_task`：项目任务清单里的持久任务；`project_conclusion`：项目结论清单里的持久结论（注：项目台账中统一通过任务与结论及 `project_event` 历史记录承接项目推进）。

### 3.1 阶段一：单场会议纪要与行动项

| 编号 | 功能模块 | 详细说明与验收要点 |
| --- | --- | --- |
| `P1-01` | 会议管理、快速提取信息、必填项与编辑主题 | 支持新建、列表查看（按标题搜索、展示最后修改时间；阶段二起可按已确认关联的项目筛选）、查看详情、**编辑主题**和软删除。<br>- **必填项与日期时间一体化选择器**：文字模式新建会议时**会议主题、会议时间（精确到分钟，如 `2026-12-01 15:30`；采用统一日期时间输入与弹出面板，点左侧选日历日期、点右侧选时分或直接输入 `HH:mm`，底栏带「此刻」「确定」按钮）和会议原文均为必填项**；校验报错只显示通俗中文提示（不拼接内部错误码），保留已填表单内容，不建库也不调模型。<br>- **一键「提取信息」（免思考快速模式）**：新建会议弹窗底部操作按「取消 \| 提取信息 \| 仅创建会议 \| 创建并生成纪要」排布，点击「提取信息」（`POST /v1/meetings/extract-metadata`）粘贴文本或上传 `.txt` / `.docx` 后可关闭大模型思考模式快速提取主题、日期、时刻（`HH:mm`）与参会人并自动回填表单，用户确认或微调后再创建。<br>- **参会人识别（去粗糙正则）**：参会人为选填；若未手动填写，不在分句时用冒号正则盲抽（避免把“第一场会议：”“会议形式：”等标题误当人名），改为提取信息或生成纪要时结合上下文识别真实参会人列表并回填（过滤行内转述与明确缺席人员），同时支持随时通过「编辑主题」手动增改（同字段并发修改受原值乐观锁保护）。<br>- **编辑主题与删除保护**：列表卡片「打开会议」旁及工作台顶部均提供「编辑主题」按钮（`PATCH /v1/meetings/{meeting_id}`），可修改主题、会议时间（日期+时分）与参会人并记入可读修改记录；删会议前必须弹二次确认框，确认后做隐藏删除（`deleted = true`），刷新或重启后历史数据都在。 |
| `P1-02` | 原文入库、多版本保存与按句定位 | 支持粘贴文字或上传 `.txt` / `.docx`。Word 由服务端按顺序读取非空段落和表格行。保存前先做不改原意的清洗（统一换行、去掉多余空格、合并连续重复的发言人前缀），计算内容哈希、字数和大致 Token 数，再按句切分并记录每句在全文里的起止位置 `[char_start, char_end)`（按完整字符计数，保证含表情符号和生僻字时也不错位，同一段文本多次切分结果完全一致）。<br>- **超长文本处理**：超过系统上限返回 `41300`；在上限内但超出单次模型长度时，自动按句分段提取再合并去重。<br>- **同一时间只生效 1 版原文**：一场会议可以保留多个历史原文版本，但数据库通过 `UNIQUE(active_meeting_id)` 在 SQLite 和 MySQL 中都保证同一时刻最多只有 1 份生效。已有纪要时修改原文必须经前端二次确认（传 `confirm_overwrite = true`），在一次数据库保存中完成：把旧版设为历史、写入新版和分句、给纪要打上 `needs_regenerate = true`、并将本会议关联项目下还没处理完（`pending`/`partially_resolved`）的更新建议标为过期（`stale`）；正在生成纪要时禁止改原文（返 `40902`）。阶段二的录音校对确认也共用这条保存规则。 |
| `P1-03` | 结构化摘要、自动整理纪要与覆盖重生成 | 调用大模型（`mock` 或云端兼容模型）根据当前生效原文整理出清晰内容：① **结构化会议摘要**（包含会议主题、会议时间、本次会议主要讨论内容、核心结论概况、主要待办/行动项概况及其他重要信息，附出处）；② **已确定结论**（明确拍板的事，置信度 ≥ 85 且通过核对，标「AI确认」）；③ **行动项清单**（包含任务内容、负责人、单栏截止时间、任务状态、置信度与确认方式，置信度 ≥ 85 且通过核对，标「AI确认」）；④ **待确认事项**（合并原待确认议题与待核对区，收录未拍板分歧、随口提议、置信度 < 85 或原文核对存疑的结论/议题/行动项，带类型颜色标签与置信度，建议优先检查项置顶）；同时在会议参会人为空时由模型识别并回填真实 `participants[]`。<br>- **首次生成 vs 二次确认重新生成**：用 `mode`（`ensure` / `regenerate`）区分。默认 `ensure` **只在已有已保存（`status = 'saved'`）纪要时直接复用**；如果首次生成失败（`failed`）或超时解锁，可以直接用 `ensure` 重试，正在处理且未超时返 `40902`。点「重新生成」（`regenerate`）必须弹二次确认并传 `confirm_overwrite = true`（没确认返 `40908`），成功后在一次数据库保存中统一完成：隐藏旧条目（保留记录 ID 不影响历史关联）、把旧条目的有效项目归属标为 `superseded`（保留历史但退出有效查询）、会议归属版本 `allocation_revision` 加 1、写入新条目、绑定新版原文和摘要、纪要版本 `revision_no` 加 1、**清除待重生成标记（`needs_regenerate = false`）**、记入修改记录 `audit_log`，并把本会议关联项目下剩余待处理的建议标为过期（`stale`）。<br>- **失败不丢旧稿**：重生成中途报错或超时，完整保留原来的已保存纪要、原归属和原 `needs_regenerate` 标记，旧稿照常可读、可改、可导出。 |
| `P1-04` | 三道质量检查、置信度分级与口语兼容 | AI 输出入库前必须连过三关：<br>1. **格式检查**：按 Pydantic / JSON Schema 严格检查字段类型、可选值、必填项、置信度（0–100）、空值和空数组；阶段一格式不对时把报错发回给模型自动修 1 次，还错就返 `50201` 不入库。<br>2. **原文核对与口语兼容（不编造、不误杀）**：按「完全匹配 → 忽略空格标点匹配 → 近似匹配」定位原句，必须满足“定位唯一且切出的字与引文一致”和“无编造数字、无否定翻转、不把明确说‘今天不定/暂不定’的提议当已确定结论”；同时支持真实中文口语指派（如“赵宁，你明天下午五点前确认一下”）、带时段的截止时间（如“周四晚上八点前”“周五中午十二点前”）和自然拍板句，避免把明确任务误踢进待确认区。<br>3. **置信度 85 分分级、单栏时间与确认标记**：<br>- 每条条目记录 `confidence`（0–100）和 `confirmation_source`（`ai_confirmed` / `manual_confirmed` / `unconfirmed`）：**置信度 ≥ 85** 且通过原文核对的结论/行动项进入正式区并标为 `ai_confirmed`（AI确认）；**置信度 < 85**、未拍板议题或核对存疑的条目统一进入「待确认事项」并标为 `unconfirmed`（待确认）。<br>- 负责人与截止时间保持简洁一致：**有明确值就显示具体人名或具体时间（支持精确到小时，如 `2026-12-03 20:00` 或保留原话），没有就显示「未提及」**（界面不再把截止日期和原话拆成两栏）；绝不把未参与任务的参会人瞎填成负责人；有会议时间时自动按北京时间（周一为一周开始）把“明天下午五点前”“本周三前”“下周五”等换算为标准时间；模型自报存疑或缺失关键字段的条目打上「建议优先检查」并置顶展示。 |
| `P1-05` | 高对比度跳转按钮与左右联动高亮 | 所有「查看出处」跳转按钮采用与纸面明显区分的配色（摘要与各卡片出处均按句合并去重，激活态深色反白）。点任意条目的「查看出处」时，系统按该条记录的 `document_id` 切到对应版本原文并滚动以暖黄色高亮原句；左侧**会议摘要保留对应子句暖黄色高亮（含悬停预览）**，下方卡片**仅保留卡片外围边框高亮**（不高亮卡片正文与编辑框，避免编辑时黄色嵌套）。前端统一按完整字符数组（`Array.from(text).slice(...)`）切片，含表情符号和生僻字也不错位。 |
| `P1-06` | 常见异常与边界处理 | 完整覆盖 7 类常见异常（见下方表格）：空输入、没有待办、随口建议、缺负责人、缺截止时间、重复/同时操作、模型或网络出错。 |
| `P1-07` | 默认只读、草稿确认与统一保存、分组修改记录与防覆盖 | - **默认只读与简洁按钮序**：摘要和所有条目初始默认只读，只读态下待确认/AI确认卡片显示**「编辑 \| 确认」**、人工确认卡片显示**「编辑」**；编辑态下已有卡片显示**「删除 \| 取消 \| 确认」**，初次新建空白卡片显示**「取消 \| 确认」**（点「取消」直接移除不弹删除确认）。待确认区支持分别添加待确认议题与待确认行动项。<br>- **草稿确认与统一保存**：点击卡片「确认」先在本地草稿确认并退出编辑态（待确认卡片转入对应正式区，置信度 100%），所有改动通过「本次修改记录」预览后，点击「保存修改」一次性提交落库；仅改卡片未改摘要时保留摘要正文与出处，仅刷新统计数。<br>- **精准定位空项、按次分组修改记录与防覆盖保存**：保存前前端逐项校验，若有空内容，顶部错误条写明具体位置并提供「定位到该项」，自动切编辑态、红框标出并滚动聚焦。历史修改记录按**每次保存独立成卡**并按卡片分组对比（不暴露原始 JSON）。保存必带当前版本号 `revision_no` 防双窗口互相覆盖（落后返 `40901` 并保留草稿）；成功时在一次保存内版本号加 1、记入 `audit_log`，如果删除了条目就同步把它的项目归属标为 `superseded` 且 `allocation_revision` 加 1，同时把本会议关联项目下未处理的更新建议标为 `stale`。正在生成纪要时禁止编辑保存（`40902`）。 |
| `P1-08` | 生成中防并发与超时保护 | 同一场会正在生成纪要时加处理锁，记下本次尝试编号 `generation_attempt_id`、目标原文 `target_document_id`、原文哈希 `source_content_hash`、起始版本号 `base_revision_no` 和 180 秒超时时限 `lease_expires_at`：期间重复生成、改原文或人工编辑都返 `40902`；模型返回后在一次数据库保存中核对这四项全对得上才写入，防止迟到的超时结果覆盖新稿；程序意外中断超过 180 秒自动解锁允许重试。 |
| `P1-09` | 三格式可读导出（Word / Excel / Markdown） | 导出**已保存的最新纪要**（不含已删条目）为 `.docx`、`.xlsx`、`.md`，文件统一按 **`YYYY-MM-DD_会议主题`** 命名（清理非法文件名字符并支持 UTF-8 下载头），去掉“纪要版本”和机器字符坐标（来源定位统一展示为 `第 N 段`，任务状态展示为「未完成 / 进行中 / 已完成 / 已取消」）：<br>- **Word**：规范中文字体与页边距，头部展示会议主题/时间/参会人，摘要与结论/待确认事项采用清晰分段与引用摘录（不挤进窄列网格），行动项使用 5 列宽比例合理的专业表格；<br>- **Excel**：固定 4 张表（`摘要` / `已确定结论` / `待确认事项` / `行动项`），配置明确列宽、自动换行、自适应行高、表头底色与冻结首行，摘要按栏目分行展示，行动项含序号、任务内容、负责人、截止时间、状态、置信度、确认方式、来源段号与原文依据摘录，缺失项明写“未提及 / 待确认”；<br>- **Markdown**：采用自然标题、无 `<br>` 列表摘要、带 `>` 原文依据引用的结论/待确认清单与简洁行动项表格，打开即读。<br>- 页面有未保存改动时，先弹窗提示「先保存再导出」或「导出上次已保存版本」。 |
| `P1-10` | 模型调用规范与排查日志 | 结构化提取默认用低随机性参数（`temperature = 0.2`）并设输出长度上限，按模型接口能力开启 `response_format` / JSON Schema。<br>- **按错误类型决定是否重试**：阶段一/二在单次超时时限内，只对断网、临时限流（按 `Retry-After` 等待）和临时服务端报错做拉开间隔的自动重试（最多 2–3 次），格式错带报错信息修 1 次；遇到密钥错、参数错或超长直接报错不白等。阶段三严守网络/限流/超时不重试，仅在云端首次输出格式无效（`50201`）且仍在同一请求租约预算内时，自动关闭思考模式并同租约重试 1 次（见 `P3-05` / `P3-08`）。<br>- **完整排查日志**：每次调用记入 `llm_call_log`，记录排查编号 `trace_id`、尝试次数 `attempt_no`、业务类型、供应商与模型名、提示词版本、首字等待时间 `ttft_ms`（流式可用时）、总耗时 `latency_ms`、结束原因 `finish_reason`、输入/输出 Token、缓存命中 `cached_tokens`（没返回就留空）、错误类型、错误说明和部分返回内容。 |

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
| `P2-02` | 长短音频上传、深度校验与后台云端转写 | 支持 7 种音频格式（`mp3`/`wav`/`m4a`/`ogg`/`flac`/`aac`/`webm`），默认上限 **100 MiB / 3600 秒（60 分钟）**。入队前做容器魔数与 WAV 帧结构/时长深度校验，损坏或伪装文件直接返 `422` 拦截。音频落盘后通过 `?background=true` 进入持久化后台任务队列调用百炼文件转写（`qwen-audio-3.1-asr-flash-filetrans`，含声学说话人分离，测试可切 `mock`），超时预算 600 秒；顶栏「任务队列」实时显示进度与失败重试入口。 |
| `P2-03` | 把关一：逐段核听、批量替换说话人与确认入库 | 新建会议与「编辑原文」均支持上传录音。转写完成进入 `pending_review`，原录音和初始转写稿 `raw_text` 永远原样保留。<br>- **核听与校对工具**：提供总播放器连播与逐段单句点播（播完单句 `end_ms` 自动暂停）、可编辑文本框、**说话人一键批量替换**（支持多轮修改并仅替换行首署名）以及「听不清/不确定」标记。<br>- **确认入库与重校**：点「确认校对稿」写入生效原文与分句（引用存疑段落的生成条目自动附 `review_hint="转写存疑·建议复核"`）；未确认前禁止生成纪要（`40905`）；已建会录音支持随时「查看/重校原录音」。 |
| `P2-04` | 4 页签项目台账（基本情况 / 结论 / 任务 / 修改历史） | 每个项目维护 `state_revision` 与两份结构化清单及完整事件历史：<br>1. **项目任务清单（`project_task`）**：项目内唯一编号 `T-001`、标题、描述、负责人及三态、截止时间及三态、进展备注、状态（`todo`/`in_progress`/`done`/`cancelled`，界面按「进行中 → 已完成 → 未开始 → 已取消」排序）、`revision_no` 乐观锁与最近来源会议。<br>2. **项目结论清单（`project_conclusion`）**：项目内唯一编号 `C-001`、结论内容、补充说明、`revision_no` 乐观锁与最近来源会议。<br>3. **项目事件历史（`project_event`）**：独立卡片记录每次会议归属写入、人工增改删、失源保留/撤回、移除关联与删会回滚的前后快照和具体字段差异；点击任一任务/结论可展开「查看发展过程」并按跨会议原文坐标回查原句。 |
| `P2-05` | 会议内一步归属写入、待新建项目联动与重名拦截 | 纪要保存后，在会议「事项归属」页签可点击「AI 识别归属建议」（后台队列执行），也可纯手动配置每条正式结论与行动项：<br>- **待新建项目与「归入已有项目」联动**：待新建项目在本页草稿维护，不提前写库；同组多条事项仅第 1 条显示「新建项目」（可改名），其余同组及下方任意事项均可在「归入已有项目 → 目标项目」中选中 `项目名（待新建）`；主行改名全组联动，主行改走自动接棒，空名或与已有/待新建项目重名直接拦截。<br>- **一步写入目标**：直接选「写入方式（新建任务/新建结论/更新已有任务/更新已有结论，支持结论推进已有任务）」并调整字段；点「确认归属」（`allocations:confirm`）带 `request_id`、`expected_minutes_revision` 与 `expected_allocation_revision`，一次事务内防重建项、写入台账、生成 `project_event` 并记录幂等结果（原样重发返回上次结果，同号改参返 `40906`，版本过期返 `40903`）。 |
| `P2-06` | 按会议时间截断的只读「项目进度」 | 会议工作台「项目进度」页签严格按 `(会议时间, 会议 ID)` 截断，纯只读展示「截止本场会议前的项目发展（相关会议、结论变化、任务变化）」与「本场会议带来的变化」，完全不受后续会议或项目页人工编辑影响；支持在当前页侧边原文栏直接高亮本场出处、跨会出处跳转查看对应历史原文。 |
| `P2-07` | 并发保护、后台任务队列与草稿离开提醒 | 1. 纪要编辑、项目任务/结论编辑均带 `expected_revision` / `revision_no` 乐观锁（过期返 `409/40901` 并保留用户草稿，支持读取新版核对合并）；`allocations:confirm` 带 `request_id` 幂等防重。<br>2. 录音转写/重试、纪要生成（每段独立限时 90 秒、整场预算 600 秒）与 AI 归属建议统一支持 `?background=true` 持久化后台任务队列，服务重启自动标记中断任务并释放租约。<br>3. 新建会议、编辑原文、编辑纪要、事项归属、项目及条目编辑均接入未保存离开/刷新保护。 |
| `P2-08` | T1↔T2 单向边界、改期提醒、失源处置与删会回滚 | 1. **T1↔T2 清晰边界**：T2 项目变化不再反向改写 T1 会议纪要与导出；删除项目保留全部 T1 会议、纪要与原文。<br>2. **修改会议日期的相对期限提醒**：修改会议日期后，`MinutesOut.date_change_warnings` 在纪要正文并列展示相对期限原话、当前截止时间与按新日期推算的建议时间，支持定位编辑或关闭提醒，不擅自覆盖卡片原值。<br>3. **改稿重生成后的失源条目处置**：原文改稿并重新生成纪要后，项目详情与事项归属页通过 `stale_items` 列出失去现行纪要来源的项目结论/任务，支持一键「保留（`keep_stale_item`）」或「撤回（`withdraw_stale_item`）」并写入项目历史。<br>4. **移除关联与删除会议回滚**：解除会议关联或删除会议在一个事务内撤回该场贡献，按其余有效会议和人工操作重建台账；删会历史标明「随会议删除自动撤回」并逐项展示被删除或恢复的字段变化；移走最后一场关联会议后项目仍保留。 |

---

### 3.3 阶段三：多源决策分析与语音问答

| 编号 | 功能模块 | 详细说明与验收要点 |
| --- | --- | --- |
| `P3-01` | 决策主题与 3–5 份多格式材料管理 | 创建决策主题，在主题下管理 3–5 份有效关联材料，支持四种来源：① **一键导入已保存的会议纪要**（保存快照并记下源纪要 ID 和版本，源纪要改过后支持手动点「同步新版本」）；② **在线粘贴和上传 `.txt` / `.md`**；③ **上传 `.docx` / `.xlsx`**（单文件默认 ≤10 MB，超限返 `41300`；Word 按顺序提标题、段落和 Markdown 表格，Excel 按表名提 Markdown 表格并跳过空表；空文件返 `42210`，损坏返 `42214`）；④ **上传 `.pdf`**（按页提文本并在每页前固定加 `[第 N 页]`；加密、损坏或纯扫描图片 PDF 返 `42214` 提醒先转文字或粘贴）。<br>- 所有格式统一转成标准文本，记清来源信息（文件名、类型、上传时间、版本、页码/工作表/段落）并按完整字符分句。<br>- 同主题材料改动排队保存：满 5 份时仍允许修改、重传或同步已有材料；重复导入同一份未归档纪要直接返回已有材料不重复建；新增超过 5 份或少于 3 份点开始分析都返 `42211`。 |
| `P3-02` | 材料只读版本与历史永久可查 | 每次新建、编辑、重传文件或同步纪要都生成只读新版本（`v1, v2, ...`）；删除材料采用归档（写 `archived_at`），归档后不参与新分析，但历史版本永久只读可查（带 `is_archived: true`），保证以前做过的分析点出处时依然能看到当时的内容。 |
| `P3-03` | 打字、上传音频与按键录音提问（提交前可改字） | 支持直接打字、上传音频文件或点击**「按键录音提问」**（点击开始录音、再次点击结束并上传 16kHz PCM16 WAV 短音频）调用语音转文字：**先把转出的字填回输入框让用户核对修改**，再由用户点「开始分析」（提交时同步把最终问题存进 `speech_job.final_text` 并标为 `confirmed`）。没给麦克风权限或转写失败时提醒用户，可直接改用打字或上传音频提问。 |
| `P3-04` | 长度预算检查、五步分析与五段展示 | 后端按锁定版本的 3–5 份有效材料组织提问内容：`SYSTEM`（严禁编造、分开事实和推断建议、有矛盾必须指出来不替用户选边、资料不够说明缺什么、每条关键内容附出处）+ `USER`（用户最终问题）+ `CONTEXT`（逐份标明材料编号、标题、类型、版本、页码/工作表/段落和句号）。<br>- **长度检查**：发给模型前先按模型最大输入长度算好总字数并留出回答空间；超长返回 `41300` 引导用户精简，**绝不偷偷砍掉可能包含矛盾的段落**。<br>- **五步分析逻辑**：按「① 提取事实 → ② 按主体/时间/标准比对 → ③ 找出冲突 → ④ 列出缺的条件 → ⑤ 给出综合判断与下一步建议」生成，界面固定用五段展示（① **核心事实** `core_facts`，标 `fact`；② **支持依据** `supporting_evidence`；③ **冲突点** `conflicts`；④ **前置缺口** `missing_info_gaps`；⑤ **综合判断与建议下一步** `next_actions`，直接回答用户问题并清楚标为 `inference` 推断或 `recommendation` 建议）。 |
| `P3-05` | 五项保护规则与依据不足处理 | 回答正式发布前必须过五项检查：<br>1. **拦截假出处、逐边核对冲突、不足时改标「依据不足」**：逐条核对引用的 `material_revision_id` 确实属于本次分析、**`material_id` 与该版本实际所属材料一致**、且切出的字与引文完全一致；无效或瞎编的引用从正式事实和冲突里撤出，放进 `unverified_warnings` 且前端不显示假链接；**跨材料冲突分左右两方（`side_a_refs[]` 与 `side_b_refs[]`）逐边核对，过滤后必须两边各自至少留有 1 条合法证据、且两边合计涉及 ≥2 份不同材料（不同 `material_id`）**（任一边证据全没了，或所有合法证据全在同一边，都移进 `unverified_warnings`）；**只要核对后仍保有至少 1 条合法的核心事实（`core_facts` 非空），就保留原判断和建议并附 `unverified_warnings` 核对提醒；若所有核心事实均被撤出（`core_facts` 为空），后端自动把结论标为 `insufficient_evidence`（依据不足）并清空建议提示人工复核**。<br>2. **材料冲突并列展示**：保留双方出处，不替用户拍板。<br>3. **资料不够实话实说**：在「前置缺口」列出还缺什么具体条件，允许 `core_facts` 或 `next_actions` 为空。<br>4. **格式出错有界单次兜底重试**：阶段三对限流（`42901`）、上游故障与超时绝不暗中重试；仅在云端首次返回格式无效（`50201`）且仍在同一 `request_id` 租约剩余时间内时，服务端自动关闭思考模式、沿用同一批锁定材料重试 1 次，仍失败则记 `50201` 失败记录并保留问题和材料，由用户主动点重试（前端生成新 `request_id`）。<br>5. **锁定历史版本回查**：点任意合法出处，都打开本次分析锁定的那一版材料并高亮片段。 |
| `P3-06` | 后端流式接收、进度查询与一次性发布 | - **流式接收与进度查询**：模型接口支持时，后端用流式（SSE）接收内容并记录首字等待时间 `ttft_ms`、总耗时、结束原因 `finish_reason`、Token 用量和可用 `cached_tokens`。正式发布前，前端可通过 `GET /v1/topics/{topic_id}/decisions/requests/{request_id}` 查询进度（`preparing` / `calling_llm` / `verifying` / `succeeded` / `failed`），**发布前绝不提前展示未核对的半成品文本**；结束后返回 `answer_id` 或错误码。<br>- **一次性短事务发布与迟到拦截**：完整内容收齐并通过 `P3-05` 五项检查后，进入一次简短数据库保存，并与材料修改共用主题锁排队执行：**检查防重记录仍是 `processing` 且未超时 → 再查 `decision_topic.material_set_revision` 没被中途改动 → 写入 `decision_answer` → 记下成功结果**；如果中途材料被改过，就撤回不存答案并记 `40904` 提示用最新材料重跑；如果已经超时被标为 `failed`，则直接丢弃迟到结果绝不发布。 |
| `P3-07` | 云端语音朗读（TTS）与失败保护 | 阶段三已发布的分析结果支持点「语音朗读」听中文播报（阶段二不含朗读）：<br>- 前端调 `POST /api/v1/speech/tts` 只传 `{ decision_answer_id, voice?, format? }`（不开放任意文字合成），后端按固定五段顺序拼好朗读文本，通过云端语音朗读接口取回完整音频（默认 `audio/mpeg`，带 `Content-Type` 和 `Content-Length`）；前端用标准 `<audio>` 控件支持播放/暂停/停止/重播。<br>- 按内容+模型+音色+格式算哈希保存在 `backend/storage/tts_cache/` 复用缓存；`TTS_MODE=mock` 返回内置短音频方便离线测试。<br>- 云端朗读没配置、超时或失败（`50301`/`50401`/`50203`）给出清楚提示，不影响看文字和查出处。 |
| `P3-08` | 提问防重复、超时结束与断流重取 | 提交分析必带小写 UUID `request_id` 记入 `idempotency_record`（`scope = "decision_qa:{topic_id}"`）：调模型前先占位标为 `processing`（带 120 秒超时时限 `lease_expires_at`），保证双击、同时提交或断网重发不会重复发起多份研判任务（首次限流直记 `42901`、超时直记 `50401` 均不重试；仅云端首次输出格式无效 `50201` 且仍在原租约预算内时，自动关闭思考模式同租约兜底重试 1 次，仍无效则记 `50201`）；未超时重发返 `40902` 引导查进度；**超时后，后续查进度或同编号重发会先把过期 `processing` 标为 `failed`（`50401` 超时记录），挡住迟到结果并返回 `50401`**；已结束的请求原样重发直接返回上次结果，同编号改参数返 `40906`；用户主动点重试一律用新 `request_id`。 |

#### 共享语音转写任务（`speech_job`）在阶段二与阶段三的用法对比

| 环节 | 阶段二：会议录音（`meeting_audio`） | 阶段三：录音/上传音频提问（`topic_question`） |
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
    "项目(project)" ||--o{ "项目结论(project_fact)" : "结论清单(owns)"
    "项目(project)" ||--o{ "项目事件历史(project_event)" : "事件与快照(1:N)"
    "项目任务(project_task)" |o--o{ "项目事件历史(project_event)" : "任务历史(target)"
    "项目结论(project_fact)" |o--o{ "项目事件历史(project_event)" : "结论历史(target)"
    "纪要条目(minutes_item)" |o--o| "项目任务(project_task)" : "首次来源(origin)"
    "后台任务(background_task)" }o--o| "会议(meeting)" : "长任务队列"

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
| `meeting`（会议） | `id`、`title`（必填）、`meeting_date`（必填，本地日期 `YYYY-MM-DD`）、`meeting_hour`（必填，精确到分钟 `HH:mm`，`00:00`–`23:59`）、`participants`（选填，留空时由模型从对话上下文识别回填并过滤缺席/转述人名）、`allocation_revision`（归属版本号，初始 0）、`model_name`、`deleted`（软删除标记）、时间字段 | 阶段一不依赖项目表；禁止真删除 |
| `meeting_document`（会议原文） | `id`、`meeting_id`、`version`（从 1 递增）、`active_meeting_id`（生效版填 `meeting_id`，旧版为 `NULL`）、`raw_text`、`normalized_text`、`content_hash`、`char_count`、`estimated_tokens`、时间字段 | 禁止连带真删（`RESTRICT`）；`UNIQUE(meeting_id, version)` 与 `UNIQUE(active_meeting_id)` 在 SQLite 和 MySQL 中都保证每场会最多 1 份生效原文 |
| `meeting_segment`（原文分句） | `id`、`document_id`、`segment_index`、`speaker`、`text`、`char_start`、`char_end`、`uncertain`（**阶段二可选**，不确定标记） | 随原文删除（`CASCADE`）；`UNIQUE(document_id, segment_index)`；按完整字符计数 |
| `minutes`（会议纪要） | `id`、`meeting_id`（唯一）、`document_id`（可空）、`status`（`pending`/`generating`/`saved`/`failed`）、`needs_regenerate`、`generation_attempt_id`、`target_document_id`、`source_content_hash`、`base_revision_no`、`lease_expires_at`、`last_generation_error`、`summary`、`summary_source_refs`、`revision_no`、模型与统计字段 | `RESTRICT`；人工保存与覆盖重生成都把 `revision_no` 加 1 |
| `minutes_item`（纪要条目） | `id`、`minutes_id`、`item_type`（`conclusion`/`question`/`action_item`）、`ordinal`、`content`、`owner`、`owner_status`、`due_date`、`due_date_raw`、`due_date_status`、`due_time_display`（单栏展示时间，可空）、`status`、`confidence`（0–100 整数）、`confirmation_source`（`ai_confirmed`/`manual_confirmed`/`unconfirmed`）、`source_refs`、`evidence_status`（`verified`/`needs_review`/`manual`）、`review_hint`（优先检查提示，可空）、`is_manually_edited`、`deleted_at` | `RESTRICT`；删除或重生成只写 `deleted_at`，保留 ID 不破坏阶段二历史关联 |
| `llm_call_log`（模型调用日志） | `id`、`trace_id`、`attempt_no`、`biz_type`（`minutes_extract`/`item_allocate`/`project_diff`/`decision_qa`）、`minutes_id`（可空）、`biz_id`、`provider`、`model_name`、`prompt_version`、`ttft_ms`（可空）、`latency_ms`、`finish_reason`、`prompt_tokens`、`completion_tokens`、`cached_tokens`（可空）、`retried`、`status`、`error_category`、`error_message`、`response_excerpt` | 独立保存，不受人工编辑或重生成影响 |
| `audit_log`（修改记录） | `id`、`biz_type`、`biz_id`、`action`（`edit` / `regenerate_overwrite` / `allocation_update` / `task_migrate` / `manual_project_change`）、`before_json`、`after_json`、`trace_id`、`created_at` | 记录每次人工编辑、重生成、改归属、迁任务和人工补录的前后内容 |

### 4.3 阶段二扩展表（迁移 `002`–`005`，一步归属台账、后台队列与防护表）

> 现行阶段二表结构经 `002_phase2_projects.sql`、`003_project_ledger.sql`、`004_system_meeting_deletion.sql`、`005_background_tasks_and_guards.sql` 演进（业务上的「项目结论」复用物理表 `project_fact` 存储，全库完成 `006_phase3_decisions.sql` 后共 28 张表），完整定义见 [db/README.md](../db/README.md) 与 [stage2-api.md](stage2-api.md)。

| 数据表 | 核心字段说明 | 约束与防误删保护 |
| --- | --- | --- |
| `project`（项目） | `id`、`name`、`description`、`state_revision`（项目状态版本号）、`deleted`、时间字段 | 软删除保留所有 T1 会议记录 |
| `meeting_project`（会议与项目关联） | `id`、`meeting_id`、`project_id`、`relation_source`（`candidate`/`confirmed`）、`confirmed_at`、时间字段 | `UNIQUE(meeting_id, project_id)`；支撑 `?project_id=` 筛选与移除关联回滚 |
| `meeting_draft_project`（新建项目建议映射） | `id`、`meeting_id`、`draft_key`、`project_id`、`created_at` | `UNIQUE(meeting_id, draft_key)`；保证同批采纳同一 `draft_key` 只建 1 个项目 |
| `meeting_item_allocation`（事项项目归属） | `id`、`meeting_id`、`minutes_item_id`、`project_id`、`proposed_new_project_name`、`draft_key`、`target_action`、`applied_task_id`、`applied_conclusion_id`、`applied_payload`、`status`（`suggested`/`confirmed`/`unassigned`/`superseded`） | `UNIQUE(minutes_item_id)`；重生成或删条目时旧行置 `superseded` |
| `speech_job`（语音转写任务） | `id`、`purpose`、`meeting_id`（建会前草稿可空）、`request_id`、`audio_path`、`audio_sha256`、`mime_type`、`file_size`、`status`、`attempt_id`、`lease_expires_at`、`raw_text`、`raw_segments_json`、`speaker_map_json`、`final_text`、`confirmed_document_id`、`provider` | 写回前核对当前 `attempt_id`、`status='transcribing'` 且未超时；草稿建会时一次事务认领绑定 |
| `project_task`（项目任务清单） | `id`、`project_id`、`task_code`（`T-001`）、`origin_minutes_item_id`、`title`、`description`、负责人及三态、截止时间及三态、`progress_note`、`status`（`todo`/`in_progress`/`done`/`cancelled`）、`revision_no`、`last_source_meeting_id`、`deleted` | `UNIQUE(project_id, task_code)`；编辑支持 `expected_revision` 乐观锁 |
| `project_fact`（项目结论清单） | `id`、`project_id`、`fact_code`（业务编号 `C-001`）、`origin_minutes_item_id`、`current_value`、`note`、`revision_no`、`last_source_meeting_id`、`deleted` | `UNIQUE(project_id, fact_code)`；编辑支持 `expected_revision` 乐观锁 |
| `project_event`（项目事件与历史快照） | `id`、`project_id`、`action`（`create_task`/`update_task`/`delete_task`/`create_conclusion`/`update_conclusion`/`delete_conclusion`/`add_meeting`/`remove_meeting`/`delete_meeting`/`keep_stale_item`/`withdraw_stale_item`）、`source_kind`（`meeting`/`manual`/`system`）、`meeting_id`、`task_id`/`conclusion_id`、`source_minutes_item_id`、`source_refs`、`before_snapshot`、`after_snapshot`、`affected_items`、`active` | 支撑按时间截断的只读项目进度、单条目发展过程、撤回明细与删会重建 |
| `background_task` / `kept_stale_contribution` / `minutes_date_warning`（`005` 防护表） | 持久化后台任务队列（类型、状态、分段进度、结果、错误与重启中断标记）、已确认保留的失源贡献关联、改期后待核对的相对期限提醒 | 支撑长会议跨页追踪、失源处置幂等与改期正文提醒清除 |

### 4.4 阶段三扩展表与辅助表（迁移 `006_phase3_decisions`，先建决策主题再补 `speech_job.topic_id`）

| 数据表 | 核心字段说明 | 约束与防误删保护 |
| --- | --- | --- |
| `decision_topic`（决策主题） | `id`、`title`、`description`、`material_set_revision`（材料集版本号，初始 0）、`deleted`、时间字段 | 有效材料每次新增、修改、重传或归档都同步加 1 |
| `topic_material`（主题材料） | `id`、`topic_id`、`kind`（`minutes_snapshot`/`requirement`/`schedule`/`document`/`other`）、`source_minutes_id`（可空）、`current_version`、`archived_at` | 与分析发布共用主题锁排队执行，保证“已有更新不拦截、导入先去重、新增不超 5 份” |
| `material_revision`（材料只读版本） | `id`、`material_id`、`version`、`title`、`source_filename`、`source_format`（`paste`/`minutes`/`txt`/`md`/`docx`/`xlsx`/`pdf`）、`normalized_text`、`content_hash`、`char_count`、`segments_json`、`source_minutes_revision` | `UNIQUE(material_id, version)`；版本保存后不可修改 |
| `decision_answer`（决策分析记录） | `id`、`topic_id`、`speech_job_id`（可空）、`request_id`（小写 UUID）、`question_text`、`material_set_revision`、`material_snapshot_json`、`judgment_status`（`sufficient`/`insufficient_evidence`）、`result_json`（五段结果 + 核对后的出处 + `unverified_warnings`）、模型与提示词版本 | `UNIQUE(topic_id, request_id)`；在一次简短保存中完成材料版本复查、答案写入和成功记录 |
| `idempotency_record`（防重复提交记录） | `id`、`scope`、`request_id`（小写 UUID）、`request_hash`、`status`（`processing`/`succeeded`/`failed`）、`stage`（可空，供阶段三查进度：`preparing`/`calling_llm`/`verifying`）、`response_status`、`response_body_json`、`lease_expires_at` | `UNIQUE(scope, request_id)`；阶段一随基础表建好，统一支撑阶段二/三防重复提交、进度查询和断网重发 |
| `schema_migration`（迁移记录） | `version`（`001_phase1_base` / `002_phase2_projects` / `003_project_ledger` / `004_system_meeting_deletion` / `005_background_tasks_and_guards` / `006_phase3_decisions`）、`applied_at`、`checksum` | 记录已执行过的数据库升级，防止重复建表或漏字段 |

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
| **会议（阶段一/二）** | `GET/POST /v1/meetings`<br>`POST /v1/meetings/extract-metadata`<br>`GET/PATCH/DELETE /v1/meetings/{meeting_id}` | 会议列表（`?project_id=` 查 `meeting_project` 关联、`?q=` 搜标题，默认不含已删）；新建会议（主题、`meeting_date`、`meeting_hour` 必填，参会人选填；文字模式传文本或上传 `.txt` / `.docx`，录音模式支持先转写校对再建会）；**快速提取元信息**（免思考模式提取主题、日期、时刻 `HH:mm` 与参会人）；详情；**编辑主题（修改主题、日期、时分、参会人，带原值并发校验，同步系统摘要头两行并记审计日志）**；二次确认软删除 |
| | `POST /v1/meetings/{meeting_id}/documents`<br>`GET /v1/meetings/{meeting_id}/document`<br>`GET /v1/meetings/{meeting_id}/documents/{document_id}` | 提交/修改原文（已有纪要需 `confirm_overwrite=true`，生成中返 `40902`，改完使未完结项目批次过期）；查当前生效原文和分段；按 `document_id` 只读回查历史版本（已删会议带 `is_deleted`） |
| | `GET /v1/meetings/{meeting_id}/audit-logs` | 查询会议及纪要的人工修改、分项重生成、替换原文和编辑主题记录 |
| **纪要（阶段一）** | `POST /v1/meetings/{meeting_id}/minutes:generate`<br>`GET /v1/meetings/{meeting_id}/minutes` | 生成或分项重生成纪要（`{ mode?: "ensure"\|"regenerate", scope?: "all"\|"summary"\|"items", confirm_overwrite?: boolean, guidance?: string }`：`ensure` 只复用 `saved`；`regenerate` 没确认返 `40908`，支持 `summary` 结合当前已保存事项重写摘要、`items` 基于最新原文重写结论/行动项/待确认并置 `summary_needs_regenerate=true`、`all` 全部重写并清双提示，失败保旧稿与原标记）；查纪要详情（含 `needs_regenerate` 与 `summary_needs_regenerate`） |
| | `PATCH /v1/minutes/{minutes_id}` | 保存人工修改：必带 `revision_no`（生成中 `40902`）；支持改摘要和按 ID 增改删/确认条目（支持新增待确认行动项 `confirmation_source="unconfirmed"`）；仅改卡片不自动重写摘要，改为置 `summary_needs_regenerate=true` 提示按需重生成摘要；冲突返 `40901` |
| | `GET /v1/minutes/{minutes_id}/export?format=docx\|xlsx\|md` | 导出已保存最新纪要为 Word、Excel 或 Markdown |
| **语音（阶段二/三）** | `POST /v1/meetings/{meeting_id}/audio`<br>`POST /v1/topics/{topic_id}/question-audio` | 上传会议短音频或语音提问音频（带小写 UUID `request_id`）并自动调云端语音转文字 |
| | `GET /v1/speech/jobs/{job_id}`<br>`GET /v1/speech/jobs/{job_id}/audio`<br>`POST /v1/speech/jobs/{job_id}:transcribe` | 查转写结果（含可选句级时间点）、播放已传音频、转写失败重试（写回时必核对 `attempt_id` 与未超时） |
| | `POST /v1/meetings/{meeting_id}/audio/{job_id}:confirm` | 提交改完错字的文本、说话人替换表 `speaker_map` 和可选不确定标记，复用 `P1-02` 写入生效原文与分句（已有纪要需 `confirm_overwrite=true`） |
| | `POST /v1/speech/tts` | 只传 `{ decision_answer_id, voice?, format? }`，调云端朗读返回完整音频并按哈希缓存（`mock` 返回内置音频） |
| **归属与项目台账（阶段二）** | `POST /v1/meetings/{meeting_id}/allocations:suggest`<br>`GET /v1/meetings/{meeting_id}/allocations`<br>`POST /v1/meetings/{meeting_id}/allocations:confirm` | 生成（支持 `?background=true`）/查询/一步确认事项归属并原子写入项目台账；`confirm` 必传 `request_id`、`expected_minutes_revision`、`expected_allocation_revision`、`allocations[]`（及可选 `new_projects[]`），同时返回 `stale_items` |
| | `GET/POST /v1/projects/{project_id}/tasks` · `PATCH/DELETE .../tasks/{task_id}`<br>`GET/POST /v1/projects/{project_id}/conclusions` · `PATCH/DELETE .../conclusions/{conclusion_id}` | 项目任务与结论清单查询及项目内人工维护（PATCH 支持 `expected_revision` 乐观锁，过期返 `409/40901`）；单条目历史由 `/v1/tasks/{task_id}/history` 与 `/v1/conclusions/{conclusion_id}/history` 查询 |
| | `GET /v1/projects/{project_id}/history`<br>`POST /v1/projects/{project_id}/meetings`<br>`DELETE /v1/projects/{project_id}/meetings/{meeting_id}`<br>`POST /v1/projects/{project_id}/stale-items:resolve` | 查询项目全部有效历史事件；手动关联/移除会议（移除自动撤回该会贡献）；一键保留或撤回改稿产生的失源项目条目 |
| | `GET /v1/meetings/{meeting_id}/project-progress`<br>`GET /v1/background-tasks` · `GET /v1/background-tasks/{task_id}`<br>`POST /v1/meetings/{meeting_id}/minutes:dismiss-date-warnings` | 按 `(会议时间, 会议 ID)` 截断的只读项目进度；持久化后台任务队列查询；清除改期相对期限提醒（完整 51 个接口见 [stage2-api.md](stage2-api.md)） |
| **决策主题与材料（阶段三）** | `GET/POST /v1/topics`<br>`GET /v1/topics/{topic_id}` | 主题列表、新建主题、主题详情（含 `material_set_revision` 和有效材料数） |
| | `GET/POST /v1/topics/{topic_id}/materials`<br>`POST /v1/topics/{topic_id}/materials/upload`<br>`POST /v1/materials/{material_id}/upload`<br>`PATCH/DELETE /v1/materials/{material_id}` | 材料列表；粘贴或一键导入纪要；上传 `.txt`/`.md`/`.docx`/`.xlsx`/`.pdf` 新增材料；重传文件更新已有材料（满 5 份仍允许）；编辑或同步纪要新版本；归档材料 |
| | `GET /v1/materials/{material_id}/revisions/{version}` | 只读查看任意历史版本正文和分句（已归档带 `is_archived: true`） |
| **决策分析（阶段三）** | `POST /v1/topics/{topic_id}/decisions`<br>`GET /v1/topics/{topic_id}/decisions/requests/{request_id}`<br>`GET /v1/topics/{topic_id}/decisions`<br>`GET /v1/decisions/{answer_id}` | 提交问题分析（小写 UUID `request_id`、最终问题文本、可选 `speech_job_id`；同编号租约防重，仅云端首次格式错在原租约内关闭思考兜底重试 1 次）；**按 `request_id` 查发布前进度（`preparing`/`calling_llm`/`verifying`）或终态结果（`answer_id` / 错误码）**；查看已发布的历史分析列表与详情 |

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
| `502` | `50201 LLM_OUTPUT_INVALID` | 阶段一/二自动修 1 次后格式仍错，或阶段三同租约兜底重试 1 次后输出格式仍不对 | 保留输入和草稿，支持用户主动重试 |
| `502` | `50202 ASR_FAILED` | 云端语音转文字失败（返回 `job_id`） | 提供「重试转写」和「改为手动粘贴」 |
| `502` | `50203 TTS_FAILED` | 云端语音朗读合成失败 | 提示朗读失败，不影响看文字和出处 |
| `503` | `50301 PROVIDER_UNAVAILABLE` | 没配 API Key、密钥失效或接口连不上 | 提醒检查 `backend/.env` 或切 `mock` |
| `504` | `50401 PROVIDER_TIMEOUT` | 上游模型、转文字或朗读超时 | 保留草稿，提供查进度或新重试按钮 |
| `500` | `50000 INTERNAL_ERROR` | 服务端意外出错 | 给出友好提示和 `trace_id` 方便查日志 |

### 5.4 外部服务配置与仓库安全规范

1. **四类外部服务独立配置（`backend/.env`）**：
   - 大模型：`LLM_MODE`（`mock` / `openai`）、`LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL`、`LLM_DECISION_MODEL`、`LLM_ENABLE_THINKING`、`LLM_DECISION_ENABLE_THINKING`、`LLM_TEMPERATURE`（默认 `0.2`）、`LLM_MAX_TOKENS`、`LLM_STREAM_UPSTREAM`（默认 `true`）
   - 语音转文字：`ASR_MODE`（`mock` / `cloud`）、`ASR_PROVIDER`、`ASR_BASE_URL`、`ASR_API_KEY`、`ASR_MODEL`
   - 语音朗读：`TTS_MODE`（`mock` / `cloud`）、`TTS_PROVIDER`、`TTS_BASE_URL`、`TTS_API_KEY`、`TTS_MODEL`、`TTS_VOICE`、`TTS_FORMAT`
   - 全双工实时语音：`REALTIME_VOICE_MODE`（`disabled` / `mock` / `cloud`）、`REALTIME_VOICE_PROVIDER`、`REALTIME_VOICE_WS_URL`、`REALTIME_VOICE_API_KEY`、`REALTIME_VOICE_MODEL`、`REALTIME_VOICE_VOICE`
2. **默认兼容参考配置（以阿里云百炼为例，可随时切到 DeepSeek 等其他兼容服务）**：
   - **大模型**：`deepseek-v4.1-flash-1017`（OpenAI 兼容 Chat Completions，支持结构化输出和流式用量/缓存统计）；
   - **录音转文字**：`qwen-audio-3.1-asr-flash-filetrans`（百炼文件转写，使用声学说话人分离）；
   - **中文语音朗读**：`qwen3-tts-flash`（默认音色 `Cherry`，非实时 HTTP 接口，后端取回音频并做 WAV 头校验与本地缓存）；
   - **全双工实时语音**：`qwen-audio-3.1-realtime-flash`（默认音色 `longanqian_v3.1`，WebSocket 实时双工流与工具调用）。
3. **代码仓库与数据安全**：
   - 主仓库统一维护在 `nau-camp-project/`；
   - `backend/.env`、`backend/storage/`、`backend/peixun.db*`、`logs/*.log`、`.run/` 及本地私有参考资料目录全部写入 `.gitignore`，严禁把个人密钥或未脱敏会议资料传到远程仓库；脱敏样例统一放在 `samples/`。
   - 应用配置 `APP_HOST` 默认 `127.0.0.1`；一键启动脚本（`scripts/start.bat` / `scripts/start.sh`）默认绑定 `0.0.0.0:8000` 与 `0.0.0.0:5173` 便于局域网联调。

---

## 6. 分阶段验收清单

### 6.1 阶段一验收清单（单场会议纪要）

| 编号 | 测试场景 | 怎样算通过 |
| --- | --- | --- |
| `TC-P1-01` | 常规会议整理、必填元数据与编辑会议 | 新建会议校验主题、会议日期与分钟级时间必填（支持选择或输入 `HH:mm`）；留空参会人由大模型识别真实参会人回填（不把标题栏、行内转述或明确请假缺席人名混入）；支持「编辑主题」修改主题/时间/参会人；摘要含主题、时间、主旨、结论与待办概况 |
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

### 6.2 阶段二验收清单（项目多轮跟进，实测记录见 [stage2-test-report.md](stage2-test-report.md)）

| 编号 | 测试场景 | 怎样算通过 |
| --- | --- | --- |
| `TC-P2-01` | 把关一：录音转写与逐段核听全流程 | 上传音频（≤100 MiB / 60 分钟）→ 容器头深度校验 → 后台云端转写 → 逐段核听单句自动暂停与总播放器连播 → 批量替换说话人并标存疑 → 确认入库并生成纪要；未确认前禁生成（`40905`） |
| `TC-P2-02` | 多项目冷启动、待新建项目联动与防重 | 一场多项目会议点击「AI 识别归属建议」同时识别各明确新项目；同组第 1 条显示「新建项目」，其余自动显示「归入已有项目 → 项目名（待新建）」且改名实时联动、主行改走自动接棒；重名与空名拦截；确认归属原子只建不重复项目，原样重发不重复入账，同号改参返 `40906` |
| `TC-P2-03` | 连续多轮推进与时间截断只读进度 | 连续 4 场会议按时间推进任务（未开始 → 进行中 → 已完成 / 延期 / 取消）及结论推进任务；在任一会议「项目进度」页签均严格按 `(会议时间, 会议 ID)` 截断展示会前进展与本场变化 |
| `TC-P2-04` | 4 页签项目台账、乐观锁与草稿保护 | 项目详情 `基本情况 | 结论 | 任务 | 修改历史` 正常展示；任务按「进行中 → 已完成 → 未开始 → 已取消」排序；条目编辑带 `expected_revision`（冲突返 `409/40901` 保留手填草稿并支持合并）；归属、项目及条目编辑均具离开/刷新保护 |
| `TC-P2-05` | 改稿失源处置、改期提醒与删会回滚 | 修改原文并重生成后，项目详情与归属页列出 `stale_items` 支持「保留 / 撤回」并写入项目历史；修改会议日期在纪要正文展示相对期限建议且不自动覆盖 T1 原值；删项目不改 T1，移除关联或删会议自动撤回贡献并按剩余历史重建且展示字段差异 |
| `TC-P2-06` | 坏文件拦截、后台任务队列、重启恢复与双库迁移 | 伪装音频/截断 WAV/二进制伪装 TXT 入队前本地返 `422`；ASR 失败沿用原文件重试；顶栏「任务队列」可跨页追踪进度与返回原会议；重启不丢数据且 SQLite / MySQL 8.0 `001`–`005` 迁移全部通过 |

### 6.3 阶段三验收清单（多源决策分析与语音问答）

| 编号 | 测试场景 | 怎样算通过 |
| --- | --- | --- |
| `TC-P3-01` | 独立使用与多格式材料分析 | 不用先建项目，导入已保存纪要 + 上传 `.docx`/`.xlsx`/`.pdf`/`.txt`/`.md`（3–5 份），以“客户要求两周上线 vs 研发估三周 vs 测试资料没齐”提问，输出完整五段判断与建议 |
| `TC-P3-02` | 材料数量、文件边界与长度检查 | 少于 3 份不能分析、新增第 6 份拦下（`42211`），满 5 份仍允许改/重传/同步；重复导同一纪要不重复建；空文档 `42210`、加密/扫描 PDF `42214`、总长度超上限 `41300` 不偷偷截断 |
| `TC-P3-03` | 跨材料冲突与事实/建议分开 | 找出不同材料之间的矛盾并双边高亮；核心事实标 `fact` 且全有出处；判断与建议清楚标出不混淆 |
| `TC-P3-04` | 五项保护、冲突逐边核对与依据不足处理 | 编造、越界或出处对不上所属材料的引用撤进 `unverified_warnings` 且隐藏假链接；验证“一边留有两份材料、另一边证据全没了”时该冲突仍移进警告；只要仍有可核实 `core_facts` 则保留原判断并附警告，核心事实全空时自动标为「依据不足」；无答案时列出缺口允许空列表；云端首次坏 JSON 在原租约内关闭思考兜底重试 1 次，仍无效记 `50201` 失败记录 |
| `TC-P3-05` | 材料变动响应与锁定版本回查 | 改或补了一份材料后重跑，结论跟着合理变化；旧分析点出处仍打开并高亮当时的历史版本（含重传和归档后）；分析中途改材料，保存前拦下返 `40904` |
| `TC-P3-06` | 录音/上传音频提问改字、实时语音与朗读保护 | 点击「按键录音提问」开始录音、再次点击结束转文字（或上传短音频）→ 转写填回输入框 → 人工改字 → 按改后的问题回答；全双工实时语音支持可调静音判停、早期插话三步打断与工具调用自动落库；语音朗读只读已发布答案并支持播放/暂停/停止与缓存自愈；麦克风无权限或朗读失败提醒清楚、不影响看文字 |
| `TC-P3-07` | 发布前查进度、超时收尾与防重保护 | 发布前查 `requests/{request_id}` 只看到阶段进度、看不到未核对内容；上游没返回 `usage` 或 `cached_tokens` 不报错；首次限流直返 `42901` 不二次调模型；云端首次坏 JSON 仅在同租约内关闭思考重试 1 次，同时提交及超时后同编号重发均不新开研判（超时后条件标为 `50401` 并挡住迟到发布），同编号改参数返 `40906`，主动点重试用新编号 |

---

## 7. 三阶段研发里程碑与完成标准

研发按 **阶段一 → 阶段二 → 阶段三** 顺序推进，上一阶段全部通过后再进入下一阶段：

| 阶段 | 主要交付内容 | 完成标准 |
| --- | --- | --- |
| **阶段一：基础底座与单场会议纪要** | 补齐后端核心基础（配置、日志、`trace_id`、统一错误码、SQLite/MySQL 兼容连接、迁移表、防重表、模型重试和排查日志）与前端请求封装；实现 7 张基础表、选填信息和空值保护、多版本原文与分句、三道检查与优先检查提示、左右分栏编辑器、未保存提醒与二次确认、覆盖重生成、三格式导出 | 健康检查与能力接口正常；空库走通单场会议全流程；阶段一 11 项验收全通过；用真实长逐字稿验证定位准、不编造 |
| **阶段二：项目多轮跟进与状态留痕（已完成）** | 完成 `002`–`005` 迁移（多对多关联、项目任务与结论台账、历史事件快照、持久化后台任务队列、失源保留与改期提醒）；接通百炼云端文件转写与声学说话人分离（支持 100 MiB / 60 分钟与格式内容深度校验）；实现逐段核听校对、会议内一步归属写入（含待新建项目联动、重名拦截与目标条目版本乐观锁）、改稿后主动确认「暂不归属」、按会议时间截断的只读项目进度、4 页签项目台账、乐观锁并发编辑、改稿失源处置与删会状态自洽回滚 | 阶段二基线验收通过并在终版收口至全库 **493 项 pytest + 123 项前端单测**；SQLite 与 MySQL 8.0 `001`–`006` 迁移与并发锁序全通过；完成隔离库真实云端大模型/ASR 与真实浏览器全流程验收，产出[阶段二测试报告](stage2-test-report.md)（16 条实测记录）与 T2 脱敏样例 |
| **阶段三：多源决策分析、全双工实时语音与整体收口（已完成）** | 完成 `006_phase3_decisions.sql` 迁移（决策主题、3–5 份锁定版本材料、分析历史与 `speech_job.topic_id`）；实现多格式文档解析（含 Excel 公式缓存值与文字型 PDF 页码）、`deepseek-v4.1-flash-1017` 五步研判与确定性保护（默认关闭思考模式并支持思考耗尽/格式异常自动降级单次重试）、单次调用防重与 `40904` 拦截、短音频与按键录音提问、`qwen3-tts-flash` 缓存朗读（含损坏自愈）及基于 `qwen-audio-3.1-realtime-flash` 的 WebSocket 全双工实时语音（来源白名单校验、可调 VAD、首帧锁定设置、40ms 早期插话三步打断与工具调用落库）；补齐 `stage3-api.md`、`stage3-test-report.md` 与全三阶段 `01`–`14` 脱敏样例 | 不依赖 T2 即可独立跑通 T3 全流程；全库 **493 项后端 pytest + 123 项前端单测**全绿；SQLite & MySQL 8.0 `001`–`006` 迁移全通过；主控、独立 Codex（`gpt-6.2-astra` / `gpt-6.3-astra`）与独立 Gemini 多轮真实云端 + 无头 Edge 全链路实机验收通过（产出 15 条 T3 实测记录） |

---

## 8. 关键产品与技术选择记录

### 8.1 本版三项核心选择

| 编号 | 选择问题 | 确定方案 | 选择原因与影响章节 |
| --- | --- | --- | --- |
| `ADR-01` | 阶段二「会议—项目」怎么关联 | **会议与项目多对多 + 每条事项最多归 1 个项目**（`meeting_project` + `meeting_item_allocation`） | 一场会常同时聊两件事，只做单项目绑定会逼着人手工拆会。`meeting_item_allocation.UNIQUE(minutes_item_id)` 保证每条事项只归 1 个项目，配合 `project_task.UNIQUE(origin_minutes_item_id)` 防止同一待办重复建任务；归错了走跨项目一次迁移。影响 §2.3、§3.2、§4.3、§5.2、`TC-P2-02/03/08`。 |
| `ADR-02` | 阶段二怎么组织项目台账与变更确认 | **会议内一步归属写入 + 4 页签项目台账（`project_task` + `project_conclusion` + `project_event`）** | 去掉冗余的「先归属、再去项目页二次审批」双流程，改为在会议「事项归属」页一步核对项目归属与写入目标（新建/更新已有任务或结论）并原子写入台账；同时保持 T1↔T2 单向边界，项目变更不反向篡改 T1 会议纪要与导出，删会与移除关联自动重建并展示字段级差异。影响 §2.3、§3.2、§4.3、§5.2、`TC-P2-02/04/05`。 |
| `ADR-03` | 阶段三流式输出做到哪一层 | **后端用流式收模型内容并记耗时/用量，前端只看阶段进度，核对全通过后一次性发布答案** | 多源决策最怕把没核对过的假出处先吐到页面上误导人。后端流式兼顾了性能排查和严格核对，也为以后做前端流式留好了口子。影响 §2.3、§3.3、§5.2、§5.4、`TC-P3-04/07`。 |

### 8.2 全双工实时语音对话设计要点（已在阶段三实现落地）

阶段三在保留「上传音频 / 按键录音 → 转文字改字 → 提交分析 → 点击朗读」稳妥链路的同时，已基于 `qwen-audio-3.1-realtime-flash` 完整实现**随时可插话的全双工实时语音对话**：

1. **判断“停顿多久算说完”（VAD）**：等待时间太短（如 800 毫秒）容易把用户思考时的停顿误切成两段残句，太长（如 1500 毫秒）又觉得反应慢，需要结合语义判断按场景调整。
2. **用户中途插话的三步处理**：① 分清真提问和背景音/附和声；② 立刻取消正在生成的旧回复，并**清空本地还没播完的语音队列**（防止模型停了但喇叭还在念旧答案）；③ **按用户实际听到的位置同步回对话上下文**，别让模型以为后面没播完的话用户都听到了。
3. **前台聊天与后台干活分开**：反应快的语音模型专门负责前台自然对话与判断何时接话，耗时的多资料分析、写文档或调工具任务放到后台慢慢跑，跑完再把结果通知回前台。
