# 后端测试

当前 13 个测试模块共收集 **330 项 pytest 用例**（含参数化场景）。[conftest.py](conftest.py) 提供隔离配置、FastAPI 客户端和公共操作。模型相关用例使用离线实现或替换网络传输，保留业务校验与数据库写入。

从仓库根目录运行，pytest 将临时 SQLite 数据库和录音存储放在 `/tmp` 下。

```sh
cd backend
TMPDIR=/tmp .venv/bin/python -m pytest -q
```

## 用例索引

| 测试文件 | 用例数 | 主要覆盖 |
| --- | ---: | --- |
| [test_stage1.py](test_stage1.py) | 47 | 建会、输入限额、原文版本、纪要编辑与审计、负责人和截止时间、三种导出格式。 |
| [test_generation.py](test_generation.py) | 14 | 并发生成、迟到结果、失败后保留保存稿、全量与分项重生成、单窗和跨窗摘要保留已保存卡片、摘要引用及待复核条目。 |
| [test_grounding.py](test_grounding.py) | 81 | 发言人和指派关系、否定与数量、相对日期、Unicode 引文定位与区间合并、摘要依据。 |
| [test_provider.py](test_provider.py) | 50 | 模型协议、流式响应、用量记录、截断后递归二分与单句精简重试、元数据与分段摘要、跨窗决定替代与任务去重、出处保留和归并超时或无效时回退。 |
| [test_stage2_speech.py](test_stage2_speech.py) | 30 | TXT、DOCX 预解析与上传，录音草稿、转写协议、说话人轮次、Range 回听、校对门禁与存疑段落。 |
| [test_project_ledger.py](test_project_ledger.py) | 14 | 项目与条目管理、结论推进任务、一步归属、仅再次确认出处、最新来源与撤回、幂等与事务回滚、按会议时间截断的进度。 |
| [test_cross_domain_allocations.py](test_cross_domain_allocations.py) | 9 | 跨行业归属、无字段变化时再次确认任务与结论、语义不明时暂不归属、项目全称出处、多项目分组、同键复用和同名项目。 |
| [test_background_and_guards.py](test_background_and_guards.py) | 11 | 后台进度与重启恢复、草稿录音认领后的队列跳转、分段超时、音频容器与时长、失源处置、改期提醒与条目版本冲突。 |
| [test_stage2_migration.py](test_stage2_migration.py) | 7 | SQLite 与 MySQL 8.0 的空库和旧库升级、重复迁移、校验和、外键及历史回填。MySQL 用例启动临时服务，缺少 MySQL 8.0 服务端时跳过。 |
| [test_stage3_materials.py](test_stage3_materials.py) | 18 | 各格式真实文件、损坏与扫描页、五份上限、纪要确认标签、会议信息变更与快照同步、跨入口文件校验、公式缓存百分比、编辑与重传并发版本校验、归档后查询历史。 |
| [test_stage3_decisions.py](test_stage3_decisions.py) | 34 | 离线研判区分零待确认与真实缺口、请求幂等、思考降级与 JSON 恢复、共享超时预算、逐次用量与脱敏日志、同段及重叠引文合并、跨段及页码和工作表定位、历史出处兼容、时间推进与冲突的提示词规则、双边冲突核验、部分引文撤出与无核心事实降级、租约、改版阻止发布、提问声学标签、精简朗读与 WAV 缓存时长。 |
| [test_stage3_realtime.py](test_stage3_realtime.py) | 14 | WebSocket 来源与本机握手、轮次互斥与超时、等待中断开、长会话去重、首帧插话、播放完成回执、语音工具与答案落库。 |
| [test_startup.py](test_startup.py) | 1 | 在临时目录启动真实 Uvicorn，检查健康响应、请求日志，以及 OpenAPI 与接口文档的路径和类型字段。 |
