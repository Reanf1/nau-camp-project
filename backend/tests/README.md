# tests —— 后端测试

pytest 用例，重点覆盖分句偏移、溯源匹配、三态规则、并发生成这些容易回归的环节。

## 用例

| 文件 | 覆盖点 |
| --- | --- |
| `test_segment.py` | 分句结果与 `char_start` / `char_end` 偏移自洽 |
| `test_trace.py` | 溯源三级匹配（精确 / 归一化 / 模糊） |
| `test_postprocess.py` | 三态兜底规则、相对时间换算 |
| `test_participants.py` | 参会人自动回填 |
| `test_meeting_delete.py` | 会议软删除与关联数据表现 |
| `test_llm_mock.py` | mock 客户端行为与抽取流水线 |
| `test_llm_openai.py` | 真实模型集成，缺少 Key 时自动跳过 |
| `test_concurrent_generate.py` | 并发生成不产生重复纪要 |
| `smoke_test.py` | 启动级冒烟检查 |

## 运行

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest tests -q
```

## 约定

- 不依赖外网：真实模型用例在缺少 `LLM_API_KEY` 时 skip
- 不污染真实库：用临时 SQLite 文件或内存库，用例结束清理
- 修 bug 先补用例再改实现
