# Apple Silicon Mac 安装与运行

当前版本：后端 0.3.51、Zotero 插件 0.3.34、浏览器扩展 0.2.2。普通用户安装步骤和下载文件名以 [仓库首页](../README.md) 为准。

## 运行组件

`Agent for Research.app` 面向 macOS 15 及更新系统，包含 arm64 Python 3.12 与依赖，从 Finder 启动不依赖 Homebrew、Codex 或终端环境。双击后运行后台服务，在 Zotero 的 Agent for Research 入口使用聊天界面。

默认数据目录为 `~/Library/Application Support/ZoteroResearchAgent`。后端、插件和浏览器连接共用这个目录；每个 Zotero profile 的聊天和索引按 namespace 隔离，模型缓存共用。高级部署可用绝对路径环境变量 `ZRA_HOME` 指定独立目录。升级或移动应用不会把数据目录搬进应用包；移动应用后打开一次，以更新当前位置和浏览器登记。

应用目前没有 Apple Developer ID 签名或公证。系统拦截首次打开时，确认来源后按 [Apple 的首次打开说明](https://support.apple.com/en-us/102445) 操作；不要关闭系统安全保护。启动器会核对包内运行文件校验值。

## 安装顺序

1. 解压 Mac arm64 运行包，将 app 放到固定位置并打开一次。
2. 在 Zotero 的“工具 → 插件 → 齿轮 → 从文件安装插件”安装配套 XPI。已有 0.3.34 插件无需重复安装；直接替换 profile 里的 XPI 不能当作 Zotero 已识别更新的证据。
3. 在“设置 → Agent for Research”点击“授权启动／重连”。后续按已有启动授权连接。
4. 配置聊天模型和自己的 API Key。钥匙串可持久保存凭据，也可选择仅在当前后端会话保留。Embedding 与 Reranker 按需要配置。
5. 连接后自动同步所有可访问的本地 PDF，无需选择收藏夹授权。新文献自动排队；没有本地文件的附件跳过。文献处理页保留暂停解析/OCR、暂停向量化、重试失败阶段、优先处理选中 PDF 和刷新状态。
6. 浏览器检索可选。在设置点击“准备并打开扩展文件夹”，按 [浏览器说明](browser-search.md) 选择刚刚打开的 `browser-extension` 普通文件夹。不要在扩展选择器中选择 app。

文字层 PDF 的读取与关键词检索不依赖 Embedding 完成。向量化需要配置向量服务；发送给该服务的是待向量化文本。聊天模型按问题接收相关文献和上下文。详细数据边界见仓库首页。

## 解析、GPU 与 OCR

解析继续使用 Docling、Heron、accurate TableFormer 与 RapidOCR。当前 `auto` 选择保留既有 CUDA/CPU 逻辑；Mac 可在数据目录的 `runtime.json` 设置 `{"pdf_device":"mps"}`，或使用 `ZRA_PDF_DEVICE=mps` 显式选择 Apple GPU。`cpu` 可强制 CPU；不可用设备会报错，不会伪称使用 GPU。

先前 Mac 适配已测试 MPS 的文字、表格与扫描 PDF。整体选择 MPS 不代表 RapidOCR 的每个算子都在 GPU 上；Chunking 仍是 CPU 文本处理。Embedding 仍调用用户配置的 API，本机 Chroma 保存和检索向量。本次 0.3.51 没有更换解析或向量模型。

## 从源码构建

在 Apple Silicon Mac 安装 Python 3.12 后，于项目根目录运行：

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements-macos-arm64-lock.txt
.venv/bin/python -m pip install --no-deps -e './backend[test]'
.venv/bin/python -m pytest tests --import-mode=prepend --basetemp=work/mac-pytest
.venv/bin/python scripts/build_macos.py
```

构建脚本使用当前解释器和依赖，输出独立 app；不能在 Mac 构建过程中混用 Windows 的依赖锁定清单。`tests/mac_fixtures` 是合成样例，不是用户文献。

`scripts/mac_index_smoke.py` 检查解析队列、SQLite、FTS、Embedding 接口及 Chroma 的持久化；其中本机模拟 Embedding 响应不能当作真实云端模型通过。`scripts/mac_desktop_acceptance.py` 使用隔离 Zotero profile 与合成文献验证钥匙串、Vision OCR 和窗口行为；真实模型任务另作验收。

## 验证与回滚

0.3.51 的具体测试范围见 [本版验证摘要](RELEASE_VALIDATION_0.3.51.md)。

回滚时让当前任务结束、停止后端，再恢复之前保存的应用版本；不删除数据目录中的聊天、设置或索引。要卸载浏览器原生注册，可运行应用启动器的 `--uninstall-browser`；该操作只移除仍指向当前应用的注册。插件在 Zotero 插件管理页禁用或删除。

Windows 私人数据的跨机器迁移、Intel Mac、Linux 和其他 Zotero 大版本仍需要单独验证。模型接口等待、网络、OCR 准确率和机构网站访问能力也不因应用安装成功而获得保证。
