# Windows 备份、迁移与卸载

默认数据根目录为 `%LOCALAPPDATA%\ZoteroResearchAgent`，可由 `ZRA_HOME` 改变。每个 Zotero 配置的插件命名空间独立，位于 `profiles/<namespace>/`。

## 备份

1. 等待当前任务结束，或点击停止。
2. 退出本插件的后端进程；关闭 Zotero 窗口本身不会自动退出独立后端。开发诊断时用 `endpoint.json` 的 PID 确认目标，不要结束其他 Python 或原 Agent 进程。
3. 复制完整数据根目录及 Zotero 自身的备份。SQLite WAL 文件存在时也要保留；不要只在运行中复制单个数据库文件。
4. Windows 凭据管理器里的密钥不包含在普通数据目录备份中。迁移到其他电脑应重新配置 Key。

插件命名空间保存在 Zotero preference `extensions.zra.namespace`，须与 `profiles` 子目录对应。仅复制后端数据而重新生成另一个命名空间，不会自动显示原聊天；不要因此删除旧 profile 数据。

## 更新与迁移

解压新运行组件到新的固定目录，退出旧后端后运行新的“安装并启动.exe”，再更新 XPI。新组件使用相同数据根目录。跨版本迁移前保留完整备份；本预览版尚无跨平台或跨大版本迁移保证。

用户分享软件应分享发行 ZIP 和 XPI，不能分享自己的数据目录、配对文件、凭据或私人文献。接收者需要自己的文献与 API 连接；索引会在授权后建立。

## 卸载

在 Zotero 插件管理中禁用或卸载插件，然后退出对应的独立后端。禁用只解除本插件的界面和监听，不删除研究数据、不结束原网页版 Agent。

确认备份后，可自行删除已解压的运行组件目录。是否删除 `%LOCALAPPDATA%\ZoteroResearchAgent` 及 Windows 凭据管理器中的 `ZoteroResearchAgent:<namespace>` 凭据由用户决定；插件不会自动清理这些资料。Zotero 原始附件不属于此组件的清理范围。
