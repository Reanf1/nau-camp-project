# 会议工作台

从一场会找到决定、待确认问题和行动项，再沿着同一个任务查看后续会议的进展。每条建议都要能回查依据，写入项目台账前由人确认。

**开始使用**　[15 份样例与对照答案](samples/README.md) · [实机录屏稿](docs/demo-script.md) · [赛题核对表](docs/acceptance.md) · [AI 协作说明](docs/ai-collaboration.md)

| 入口 | 适用场景 | 可以先试 |
| --- | --- | --- |
| T1 会议纪要 | 提取会议摘要、已确定结论、待确认事项和行动项，查看原话，手工修订、保存与导出 | [订单网关复盘](samples/02_T1_线上故障复盘会_缺省字段与中英混排.txt)里有请假、未定负责人、未给期限和中英混排 |
| T2 项目跟进 | 上传录音、逐段核听，把多场会议里的新增、延期、完成和取消同步到同一项目 | 用 [06 启动会](samples/06_T2_第一场_多项目立项启动会.txt)和 [07 跟进会](samples/07_T2_第二场_进度同步与合规增补会.txt)查看催办网关如何从 11 月 27 日延期到 12 月 1 日 |
| T3 决策分析 | 比对 3–5 份材料，核对冲突双方的原话、缺失条件和下一步建议，支持语音提问与朗读 | 导入样例 10–12，问“两周内能否全量上线？” |

## 1. 下载项目

准备 Python 3.11 或更高版本、Node.js 和 npm。推荐 Python 3.13、Node.js 24。前端运行要求 Node.js 20.19+ 或 22.12+，运行前端测试请用 22.18+ 或 24。默认数据库为 SQLite，首次启动自动建表，无需另外安装数据库。

在 [GitHub 仓库](https://github.com/Reanf1/nau-camp-project) 选择 **Code → Download ZIP** 并解压，或运行以下命令。下文均从含有本 README 的项目根目录开始。

```bash
git clone https://github.com/Reanf1/nau-camp-project.git
cd nau-camp-project
```

## 2. 安装和启动

首次安装需要联网。默认不填密钥即可体验本地流程。要演示模型分析和真实录音转写，请完成第 3 节配置并重启。

### Windows

在命令提示符中执行，或按顺序双击两个脚本。安装脚本会建虚拟环境、安装依赖，并仅在配置文件不存在时复制模板。

```bat
scripts\setup.bat
scripts\start.bat
```

### macOS / Linux

需有 Bash、curl 和 lsof。首次安装时依次运行以下命令。已有 `backend/.env` 时不会覆盖。

```bash
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements.txt
test -f backend/.env || cp backend/.env.example backend/.env
(cd frontend && npm ci)
bash scripts/start.sh
```

以后只运行 `scripts\start.bat` 或 `bash scripts/start.sh`。出现前后端就绪提示后打开[工作台](http://127.0.0.1:5173/)。打开[健康检查](http://127.0.0.1:8000/health)，确认 `data` 里的 `status` 和 `database` 都为 `ok`。接口详情见 [API 文档](http://127.0.0.1:8000/docs)。

脚本监听所有网卡，便于局域网联调。工作台没有用户登录和权限隔离，请只在可信网络使用，避免向公网开放。

## 3. 启用实际模型

编辑本机的 `backend/.env`，字段见[脱敏配置模板](backend/.env.example)。以模板默认的百炼服务为例，填写自己的 `DASHSCOPE_API_KEY`，再按需修改以下行。不要把密钥写进前端、提交到 Git 或拍进视频。

```dotenv
LLM_MODE=openai
ASR_MODE=cloud
TTS_MODE=cloud
```

| 配置 | 默认试用 | 接通后 |
| --- | --- | --- |
| `LLM_MODE` | 本地规则生成候选，复杂表达需要人核对 | 调用兼容对话接口，生成纪要、归属建议和材料分析 |
| `ASR_MODE` | 返回固定的两段示例文字 | 识别上传的会议录音或语音问题，分段与说话人效果取决于服务 |
| `TTS_MODE` | 播放短测试音 | 合成已发布答案的朗读音频 |
| `REALTIME_VOICE_MODE` | 模拟语音对话 | 可选，设为 `cloud` 启用实时对话，基础演示无需开启 |

重启后检查[服务配置状态](http://127.0.0.1:8000/api/v1/system/capabilities)。右上角仍显示「模拟模型」时，文本生成还在离线模式。`available` 只表示配置齐全，**请实际生成一次纪要并转写一次录音**，确认账号权限、模型名称和访问地址可用。各服务可单独填写密钥，只有提供方为 `dashscope` 且分项密钥为空时才使用共享密钥。启用云端会把相应文字、材料或录音发给配置的服务，可能产生费用，请使用有权处理的数据。

## 4. 跑通一条完整流程

1. 在「会议纪要」点「新建会议」，上传 02，点「提取信息」。核对会议日期、时间和出席人员，点「创建并生成纪要」。空白原文应被拦住。生成期间可在「任务队列」查看进度。
2. 找到 Alice Chen 的压测脚本，点击出处回查原话。原文没有承诺日期，保留缺失标记。编辑一条任务，确认后再点「保存修改」。刷新、重开会议，核对修改历史和 Word、Excel 或 Markdown 导出。
3. 另建会议上传 [05 录音](samples/05_T2_会议录音转写核听示例.wav)，点「逐段核听」，校对人名、数字和否定词后再生成纪要。没有证据时保留说话人编号。
4. 按 06、07、08、09 的顺序导入四场会议。每次进入「事项归属」，点「AI 识别归属建议」。核对项目、已有任务编号和新值，点「确认归属」。在「项目跟进」看最新结果，在会议的「项目进度」看当时的变化。
5. 在「决策分析」新建主题，上传 10–12，提问后对照不同材料的引文。加入 13、14 再分析，检查预算、压测和审批条件。15 是语音问题，不占材料名额。

**数据边界**　新建会议时无需绑定项目。一场会可涉及多个项目。项目后续变更不会改写当时的纪要和导出。删除项目保留会议，删除会议会撤回该会对项目的贡献。退回待确认或重新生成后，先核对旧项目条目，再选择保留或撤回。

## 5. 排查问题与保护数据

| 现象 | 处理 |
| --- | --- |
| 端口占用或前端连不上后端 | 用 `scripts\start.bat 8001 5174` 或 `bash scripts/start.sh 8001 5174` 一起换端口，打开 `http://127.0.0.1:5174`。参见[启停说明](scripts/README.md)。 |
| 文件无法读取 | 会议用 UTF-8 TXT、DOCX 或支持的音频。决策材料还支持 Markdown、Excel 和可提取文字的 PDF。检查空文件、后缀、大小与时长。 |
| 转写、生成或朗读失败 | 核对对应模式、地址、密钥权限和额度。保留草稿，必要时在任务队列重试。用请求编号查[运行日志](logs/README.md)。 |
| 无法使用麦克风 | 在本机用 localhost、127.0.0.1 或 HTTPS 并允许录音。局域网普通 HTTP 下可上传短音频或打字。 |
| 提示内容已更新 | 先读最新内容，核对差异后再提交。旧页面不能代替新页面撤回已变化的项目记录。 |

脚本启动时，默认数据库在 `backend/peixun.db`，录音与朗读缓存位于 `backend/storage/`。备份时先停服务，再一并保存数据库、同名附属文件和存储目录。不要把工作目录直接压缩交付。只打包已核对的 Git 跟踪文件，排除密钥、运行数据、日志和私人材料。

## 6. 测试与阅读顺序

在 macOS / Linux 项目根目录执行。后端用独立临时库和模拟服务，有 MySQL 8.0 的 `mysqld` 时还会创建临时实例执行迁移测试，缺少时对应测试跳过。

```bash
(cd backend && TMPDIR=/tmp .venv/bin/python -m pytest -q -ra)
(cd frontend && npm run build && node --test tests/*.test.mjs)
```

| 想了解什么 | 入口 |
| --- | --- |
| 验收、录屏和答辩 | [赛题原文](docs/材料/AI训练营赛题与考核评优规则.pdf) · [核对表](docs/acceptance.md) · [录屏稿](docs/demo-script.md) · [AI 协作说明 A4 打印版](docs/ai-collaboration.pdf) |
| 产品规则与用例 | [产品需求](docs/PRD.md) · [T1 测试](docs/stage1-test-report.md) · [T2 测试](docs/stage2-test-report.md) · [T3 测试](docs/stage3-test-report.md) |
| 接口与数据 | [纪要操作示例](docs/stage1-api.md) · [会议、录音、项目完整契约](docs/stage2-api.md) · [决策与语音契约](docs/stage3-api.md) · [数据库迁移](db/README.md) |
| 参与开发 | [协作约定](AGENTS.md) · [后端导航](backend/app/README.md) · [后端用例](backend/tests/README.md) · [前端导航](frontend/README.md) |
