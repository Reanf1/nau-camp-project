# 后端测试

当前 14 个测试模块共收集 **470 项 pytest 用例**（含参数化场景）。[conftest.py](conftest.py) 提供隔离配置、FastAPI 客户端和公共操作。模型相关用例使用离线实现或替换网络传输，保留业务校验与数据库写入。

从仓库根目录运行，pytest 将临时 SQLite 数据库和录音存储放在 `/tmp` 下。

```sh
cd backend
TMPDIR=/tmp .venv/bin/python -m pytest -q
```

## 用例索引

| 测试文件 | 用例数 | 主要覆盖 |
| --- | ---: | --- |
| [test_stage1.py](test_stage1.py) | 47 | 建会、输入限额、原文版本、纪要抬头同步、旧版本保存冲突与审计、负责人和截止时间、三种导出格式。 |
| [test_generation.py](test_generation.py) | 14 | 并发生成、迟到结果、失败后保留保存稿、全量与分项重生成、单窗和跨窗摘要保留已保存卡片、摘要引用及待复核条目。 |
| [test_grounding.py](test_grounding.py) | 94 | 发言人和指派关系、同义否定与反义、数量、中英文相对期限与跨年换算、Unicode 引文定位、共用出处时的待确认卡隔离。 |
| [test_provider.py](test_provider.py) | 69 | 参会名单、缺席说明与行内转述的两种模型核验、模型协议与用量、截断后二分与重试、元数据和摘要、完工事件与会中问答提示、跨窗归并多组错误反馈、合写旧案与独立限定、会末拍板摘要优先级、上游拒绝、超时和格式失败回退。 |
| [test_stage2_speech.py](test_stage2_speech.py) | 47 | 替换原文与录音确认的原文及纪要版本冲突、并发替换、TXT、DOCX 预解析与上传，录音草稿、转写配置预检、授权与限流错误映射、说话人轮次、Range 回听、校对门禁与存疑段落。 |
| [test_project_ledger.py](test_project_ledger.py) | 22 | 整批目标版本核验、跨会议并发更新和撤回后的字段状态、项目与条目管理、结论推进任务、一步归属、仅再次确认出处、创建来源撤回后的标题和进度、草稿键重用、幂等与事务回滚、按会议时间截断的进度。 |
| [test_cross_domain_allocations.py](test_cross_domain_allocations.py) | 9 | 跨行业归属、无字段变化时再次确认任务与结论、语义不明时暂不归属、项目全称出处、多项目分组、同键复用及创建、改名、批量确认的重名冲突。 |
| [test_background_and_guards.py](test_background_and_guards.py) | 21 | 同步与后台生成前的版本校验、未编辑事项和仅重新生成摘要时保留改期提醒、两类列表查询次数、后台进度与重启恢复、草稿录音认领后的队列跳转、分段超时、音频容器与时长、失源处置、改期提醒与条目版本冲突。 |
| [test_stage2_migration.py](test_stage2_migration.py) | 7 | SQLite 与 MySQL 8.0 的空库和旧库升级、重复迁移、校验和、外键、历史回填、并发命名、删项目锁序与并发关联会议。MySQL 用例启动临时服务，缺少 MySQL 8.0 服务端时跳过。 |
| [test_stage3_materials.py](test_stage3_materials.py) | 24 | 删除来源会议后保留快照并隐藏同步提示、各格式真实文件、零字节上传、损坏与扫描页、五份上限、纪要确认标签、会议信息变更与快照同步、跨入口文件校验、公式缓存百分比、编辑与重传并发版本校验、归档后查询历史。 |
| [test_stage3_decisions.py](test_stage3_decisions.py) | 42 | 离线研判、请求幂等、模型扩展字段过滤、按字段反馈修复 JSON、思考降级、超时与脱敏日志、出处归并与段落定位、历史兼容、双边冲突核验与发布降级、观察日和审批约束提示、租约与版本保护、语音提问、口播标点与完整冲突数值、朗读限流与缓存清理、WAV 缓存时长与损坏后重新合成。 |
| [test_stage3_realtime.py](test_stage3_realtime.py) | 18 | WebSocket 来源与本机握手、轮次互斥与超时、等待中断开、长会话去重、40 毫秒插话与自动轮次切换、取消回包乱序、播放完成回执、语音工具与答案落库。 |
| [test_offline.py](test_offline.py) | 46 | 样例 01–07 的会议日期、多日期期限选择、待确认议题与明确任务的区分、跨项目分组及连续会议快照的标签、时序事实与无关提问，样例 09–14 的五份材料、语音提问和双边工期冲突，另含通用项目名称与硬约束。 |
| [test_startup.py](test_startup.py) | 10 | 直接启动与启动器的单条追踪日志、8 个可选非空字段的业务错误码和类型契约、真实健康响应、OpenAPI 与接口文档的路径和类型字段。 |
