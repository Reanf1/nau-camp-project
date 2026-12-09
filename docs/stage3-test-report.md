# 阶段三（T3）测试记录与验收报告

> **测试日期**：2026-12-09
> **测试环境**：后端 FastAPI + SQLite（WAL，隔离 `/tmp` 库）& MySQL 8.0.46 迁移验证；前端 Vue 3 + TypeScript + Vite 8（含 WebSocket 代理）；云端研判模型 `deepseek-v4.1-flash-1017`、云端语音提问 ASR `qwen-audio-3.1-asr-flash-filetrans`、云端答案朗读 TTS `qwen3-tts-flash`（`Cherry`）、云端全双工实时语音 `qwen-audio-3.1-realtime-flash`（`longanqian_v3.1`）；采用**主控 + 独立 Codex 对抗验收**双线实测（无头 Microsoft Edge `158.0.4370.61`）。

---

## 一、自动化测试与构建总览

| 检查项 | 执行命令 | 结果 |
| --- | --- | --- |
| 后端全量测试 | `cd backend && .venv/bin/python -m pytest -q` | **290 / 290 通过**（T1+T2 251 项 + T3 39 项，耗时 ~24.5s） |
| 前端类型检查与生产构建 | `cd frontend && npm run type-check && npm run build` | **0 错误，构建成功** |
| 前端交互与实时语音单测 | `cd frontend && node --test tests/*.test.mjs` | **77 / 77 通过**（含阶段三 12 项） |
| 自定义下拉规范检查 | `grep -rn '<select' frontend/src/ \| wc -l` | **0 处原生 `<select>`**（全站统一 `AppSelect.vue`） |
| 数据库双引擎迁移 | SQLite & MySQL 8.0.46 执行 `001`–`006` 迁移（含空库、旧库升级与重复迁移） | **全部通过** |

---

## 二、赛题 T3 必查场景与 12 条双线实测记录

全面覆盖赛题核心验收 a–d（挑出矛盾并区分事实与推断/建议、实事求是指出缺失信息、结论随材料更新变化、语音提问改字/全双工实时打断/答案朗读与报错提示）及全部工程边界：

| 记录编号 | 覆盖维度 | 测试输入 / 操作路径 | 实测结果 | 结论 |
| --- | --- | --- | --- | --- |
| `T3-01` | 独立可用、多格式解析与 3–5 份边界 | 不建任何 T2 项目，新建主题；验证 0/1/2 份材料时前端禁分析且接口返 `42211`；依次导入 1 份已保存 T1 纪要 + 上传含表格 `.docx`、含公式（`=A2/B2` 缓存 `0.8` 格式 `0%`）与空表的 `.xlsx`、多页文字型 `.pdf`、含 `🛰️𠮷` 文本共 5 份；验证第 6 份返 `42211`，满 5 份仍可编辑/重传/同步 | 5 种格式均正确解析入库，跳过空工作表，PDF 保留 `[第 N 页]`，Excel 公式准确显示 `80%`，T1 纪要快照仅行动项展示中文状态（无英文 `open`）；3–5 份边界严格生效 | **通过** |
| `T3-02` | 损坏 / 纯扫描 PDF 与异常文件拦截（报错处理） | 上传空白扫描型 PDF、0 字节文件、截断 PDF 与伪装成 PDF 的乱码字节；验证单文件与总上下文超限保护 | 损坏/无文字 PDF 统一返回 `422/42214` 并展示清晰中文提示（「材料损坏、加密或无法提取文字，请先转为可读文本」），不入库也不误调模型；超总长度预算返 `413/41300` 不静默截断 | **通过** |
| `T3-03` | 真实云端挑出矛盾与事实/推断/建议分离 | 使用 `samples/09`–`11` 冲突组合（客户要求两周上线 vs 研发评估三周 vs 测试资料与验收标准未齐），走 `?background=true` 轮询阶段进度调用真实 `deepseek-v4.1-flash-1017` | 轮询依次经过 `preparing → calling_llm → succeeded`（绝不泄露未核对半成品）；发布五段结构化卡片：核心事实带「客观事实」标签，双边冲突左右对照并引用两份不同材料，缺失条件列清测试数据与验收标准，推断与建议明确区分，21 处引文 100% 精准匹配锁定版本及码点区间 | **通过** |
| `T3-04` | 实事求是：资料不足不硬猜、假出处撤出与「依据不足」降级 | 向同一主题追问材料未提及的「某风电场精确发电量」；并在单测中注入伪造引文、越界坐标、张冠李戴 `material_id` 与单边失效冲突 | 无关问题返回 `judgment_status = insufficient_evidence`，不编造任何数值并明确列出缺失信息；假出处与单边冲突均撤入 `unverified_warnings`，前端不渲染假链接并亮起「依据不足」提醒 | **通过** |
| `T3-05` | 纪要同步、材料归档、锁定历史版本回查与结论随材料变化 | 修改 T1 源会议纪要保存 → 主题列表显示「原会议纪要有更新」并点击同步生成第 2 版；归档旧 PDF；打开旧答案点击已改版与已归档材料出处；随后补齐验收材料并调整排期重跑同一问题 | 旧答案依然精准打开并暖黄高亮分析时锁定的第 1 版及已归档历史原文（含 emoji / 生僻字不错位）；材料补齐后新答案结论由「暂不建议承诺两周全量上线」动态更新为「仅核心功能有条件可行」，原排期冲突随之消失 | **通过** |
| `T3-06` | 材料双标签页并发编辑乐观锁（`expected_version`） | 在两个独立无头 Edge 标签页同时打开同一材料（v1）编辑弹窗，甲追加文本保存升至 v2，乙在旧草稿上追加不同文本点击保存 | 乙收到 `409/40901` 版本冲突提示且**手填草稿完整保留**；点击「读取最新版本」核对合并后成功保存为 v3，最终正文完整保留甲乙双方修改，无静默覆盖 | **通过** |
| `T3-07` | 请求幂等、单次调用防重与分析中途改材料 `40904` 保护 | 同 `request_id` 处理中重发（`40902`）、成功后重放（复用同一答案）、同号改问题（`40906`）；在 `calling_llm` 阶段修改主题材料验证发布前复查 | 同 `request_id` 严格最多调 1 次大模型；处理中修改材料在发布前被 `40904` 拦下且旧结果不入库，前端提示刷新材料并用新编号重跑 | **通过** |
| `T3-08` | 真实云端短音频提问（ASR）、人工改字与分析中防错配 | 上传 7.88 秒合成普通话 WAV（`samples/12`）调真实云端 ASR `question-audio`；修改回填文字后提交；在分析期间检查原生文件控件状态及新草稿离开保护 | 云端转写文本自动去除 `说话人 1：` 前缀并回填输入框，改字后正式卡片保留校对后的问题；分析期间原生 `<input type="file">` 视觉隐藏且 `disabled`，新写草稿不被旧答案发布清除且触发离开确认 | **通过** |
| `T3-09` | 真实云端答案朗读（TTS）、本地缓存与失败降级（报错处理） | 对已发布答案点击「语音朗读」调真实 `qwen3-tts-flash`（`Cherry`），核查播报稿字数、WAV 头时长与二次命中缓存耗时；用浏览器模拟 `502` 朗读报错 | 播报稿精简为 220–242 字，冷生成约 10.9 秒（2.27 MB），`wave` 头时长（47.28s）与 Edge 真实媒体时长（47.28s）一致，二次点击命中缓存仅 146ms；模拟 `502` 报错提示清晰且不影响看文字与查出处 | **通过** |
| `T3-10` | 真实云端全双工 `qwen-audio-3.1-realtime-flash` 连接、可调 VAD 与工具调用落库 | 经 Vite WebSocket 代理连接 `ws://.../api/v1/topics/{id}/realtime`，配置 `server_vad`（`800ms` / `1500ms`）与手动模式，发送 16kHz PCM 普通话语音提问与文字提问 | 均成功接收 `session.ready` / `session.updated`，触发 `analyze_topic_materials` 工具调用（`tool_call_started`），后端由 `deepseek-v4.1-flash-1017` 核验落库后推 `decision_answer_ready` 即时渲染五段卡片，并收到 24kHz PCM 实时语音播报流 | **通过** |
| `T3-11` | 全双工早期 40ms 插话三步打断与正常播完无误报 | ① 两次独立 `server_vad/800ms` 会话在首帧音频即回报 `played_ms=40`、`played_text=""` 并直接插入普通话 PCM 新问题；② 另测两轮正常完整播完并回报最终播放位置后再发新一轮提问 | ① 两次均立即收到 `interrupted`、清空本地播放队列、**零 `50203` 报错、零 `1011` 断线**，同一连接继续完成工具调用并落库正式卡片 #1/#2；② 正常播完后再提问，客户端 `interrupt` 与服务端 `interrupted` 均为 0 | **通过** |
| `T3-12` | 麦克风权限降级、页面标题、Favicon 与三分辨率浏览器验收 | 在无头 Edge 测试 `microphone=denied` 提示、动态页面标题、内联 SVG Favicon 及 `1280×800` / `375×667` / `667×375` 三个视口下的列表、工作台、五段卡片与出处抽屉 | 拒绝麦克风后清晰提示当前来源端口且可继续打字/传音频；标题正确切换为「决策分析 · 会议工作台」；控制台报错、失败 HTTP 与 `/favicon.ico` 404 均为 0；三种尺寸均无整页横向溢出，`AppSelect` 全部向下展开 | **通过** |

---

## 三、双线对抗验收发现并已闭环修复的 10 项真实问题

在首轮主控与独立 Codex 对抗验收中，真实云端与双标签页浏览器实测共定位 10 项问题，全部闭环修复并在第二轮双线实测中 **10/10 复验通过**：
1. **早期 40ms 插话触发上游 `50203/1011` 断线**（[realtime.py](file:///Volumes/APPLE/工作/nau-camp-project/backend/app/services/realtime.py)）→ 修复极短已播时长安全跳过回填与迟到取消容错，保证同连接连续问答与工具落库。
2. **双标签页并发编辑材料静默覆盖**（[MaterialDialog.vue](file:///Volumes/APPLE/工作/nau-camp-project/frontend/src/components/MaterialDialog.vue)、[materials.py](file:///Volumes/APPLE/工作/nau-camp-project/backend/app/services/materials.py)）→ 接入 `expected_version` 乐观锁（`409/40901`）并保留草稿支持读取最新版合并。
3. **分析进行中原生文件控件仍可触发上传导致错配**（[DecisionQuestion.vue](file:///Volumes/APPLE/工作/nau-camp-project/frontend/src/components/DecisionQuestion.vue)）→ 隐藏并禁用原生文件框，补充提问草稿离开保护。
4. **T1 纪要快照带入内部英文状态 `· open` 引发虚假缺口**（[materials.py](file:///Volumes/APPLE/工作/nau-camp-project/backend/app/services/materials.py)）→ 移除结论/议题状态尾缀，行动项统一映射中文状态。
5. **正常播完后再提问误报 `interrupted` / 重复发 `interrupt`**（[realtime.py](file:///Volumes/APPLE/工作/nau-camp-project/backend/app/services/realtime.py)、[RealtimeVoice.vue](file:///Volumes/APPLE/工作/nau-camp-project/frontend/src/components/RealtimeVoice.vue)）→ 修正播放完成态重置与收到 `interrupted` 不再回发。
6. **Excel 公式单元格丢失计算值**（[material_files.py](file:///Volumes/APPLE/工作/nau-camp-project/backend/app/services/material_files.py)）→ 优先读取 `data_only=True` 计算缓存并还原百分比格式（`80%`）。
7. **单人语音提问混入 `说话人 1：`**（[speech_service.py](file:///Volumes/APPLE/工作/nau-camp-project/backend/app/services/speech_service.py)）→ 自动去除行首声学编号标签。
8. **云端 JSON 围栏/偏移误差与超长 WAV 头时长异常**（[decision_model.py](file:///Volumes/APPLE/工作/nau-camp-project/backend/app/services/decision_model.py)、[answer_speech.py](file:///Volumes/APPLE/工作/nau-camp-project/backend/app/services/answer_speech.py)）→ 兼容围栏/缺省字段与唯一精确引文校准、精简 350 字播报稿并修正流式 WAV 头部长度。
9. **麦克风权限提示硬编码端口 `5173`**（[RealtimeVoice.vue](file:///Volumes/APPLE/工作/nau-camp-project/frontend/src/components/RealtimeVoice.vue)）→ 改为动态读取当前页面端口。
10. **决策页标题错误与 `/favicon.ico` 404**（[router/index.ts](file:///Volumes/APPLE/工作/nau-camp-project/frontend/src/router/index.ts)、[index.html](file:///Volumes/APPLE/工作/nau-camp-project/frontend/index.html)）→ 增加路由动态标题与内联 SVG 图标。
