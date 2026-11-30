# 会议纪要工作台

Vue 3、TypeScript、Vite、Vue Router 和 Element Plus 实现的阶段一前端。开发时由 Vite 将 `/api` 和 `/health` 转发至 `http://127.0.0.1:8000`。

## 运行与检查

在 `frontend/` 运行以下命令。

```powershell
npm ci                # 安装锁文件指定的依赖
npm run dev           # 开发地址 http://127.0.0.1:5173
npm run type-check    # 检查 TypeScript 和 Vue 模板
npm run build         # 类型检查并构建到 dist/
node --test tests/stage1.test.mjs   # Node 22.18+：会议表单、待确认流转、错误定位与码点回归测试
```

## 页面

- `/meetings` 支持按标题搜索、创建、编辑和删除会议。新建时填写主题、日期、整点和原文。原文可粘贴或上传 UTF-8 的 `.txt` 文件。参会人可选，生成成功后刷新识别结果。
- `/meetings/:id` 左栏默认只读，点「编辑」可改摘要或条目。点出处会同时高亮左侧卡片和对应版本的原句。待确认事项带类型、置信度及确认方式，点「确认」移入正式区，再点「保存修改」落库。
- `/projects` 和 `/topics` 分别为阶段二、三预留入口。

## 保存与导出

纪要只提交改动字段和当前版本号。版本冲突时保留本地编辑，可以选择重新载入服务端已保存的版本。原文替换和覆盖重生成都需单独确认。

站内离开可选择保存、放弃或继续编辑。浏览器刷新或关闭标签页时由浏览器显示原生确认。导出支持 Word、Excel 和 Markdown，有草稿时可保存再导出，也可导出上次保存版本并继续编辑草稿。

完整接口与字符偏移约定见 [阶段一接口契约](../docs/stage1-api.md)。
