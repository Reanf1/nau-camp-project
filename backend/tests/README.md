# 后端测试

14 个模块共收集 **391 项 pytest 用例**（含参数化）。[conftest.py](conftest.py) 提供隔离数据库、临时存储和常用 API 操作。模型和语音使用离线模式或模拟网络传输，不访问真实云端。

从仓库根目录运行。MySQL 迁移使用临时实例，需让 PATH 中的 mysqld 指向 MySQL 8.0，否则这两项会跳过。

```sh
cd backend
TMPDIR=/tmp .venv/bin/python -m pytest -q
```

| 模块 | 用例 | 核对重点 |
| --- | ---: | --- |
| [test_stage1.py](test_stage1.py) | 29 | 建会、输入限制、缺失字段、原文版本、编辑审计、重启和三种导出。 |
| [test_generation.py](test_generation.py) | 13 | 生成并发与迟到结果、失败保稿、置信度、人工确认、局部重生成。 |
| [test_grounding.py](test_grounding.py) | 68 | 行首发言、指派与改派、否定和数量、相对与口述日期、Unicode 引文及旧稿定位。 |
| [test_provider.py](test_provider.py) | 48 | 参会核验、模型请求与用量、截断拆分、跨段归并、错误反馈、重试与回退。 |
| [test_stage2_speech.py](test_stage2_speech.py) | 32 | 文档上传、转写协议、草稿认领、分段回听、存疑校对、替换冲突与租约。 |
| [test_project_ledger.py](test_project_ledger.py) | 36 | 逐条同步、退回与类型互换、整组失源核对、重归属、幂等与回滚、跨会时间线。 |
| [test_cross_domain_allocations.py](test_cross_domain_allocations.py) | 7 | 研发和设备运维归属、空更新、歧义、项目名出处、分组建项与重名。 |
| [test_background_and_guards.py](test_background_and_guards.py) | 23 | 队列恢复、超时、会议并发、原样保存、改期提醒、失源处置、列表查询次数。 |
| [test_stage2_migration.py](test_stage2_migration.py) | 7 | SQLite 与 MySQL 8.0 新旧库迁移、校验和、外键、历史回填、并发锁序。 |
| [test_stage3_materials.py](test_stage3_materials.py) | 21 | 文件解析、损坏与容量、公式缓存、归档、并发版本、纪要快照与同步。 |
| [test_stage3_decisions.py](test_stage3_decisions.py) | 32 | 证据版本、双侧出处、证据不足、模型修复与脱敏、发布租约、语音提问与朗读缓存。 |
| [test_stage3_realtime.py](test_stage3_realtime.py) | 17 | 本机 WebSocket 握手、来源限制、插话与回执、乱序、超时和去重。 |
| [test_offline.py](test_offline.py) | 48 | [样例 01–15](../../samples/README.md) 的纪要、Word、录音核听、跨会延期、完成与取消、材料冲突和语音提问，另测历史缺席、暂定与进展边界。 |
| [test_startup.py](test_startup.py) | 10 | 两种启动入口的请求日志、健康检查、OpenAPI 与文档字段、可选非空字段错误码。 |
