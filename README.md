# Agent for Research

在 Zotero 中阅读、讲解和比较文献，围绕原文提问，并通过引用返回来源。支持 PDF 选区“就此提问”、截图取字、连续问答、本地解析与 OCR、关键词和向量检索，以及可选的联网检索。

当前版本：**本地运行组件 0.3.51 · Zotero 插件 0.3.34 · 浏览器扩展 0.2.2**。本版修复后续请求中最终答案重复写入、插件升级后出现两个侧栏，以及长来源标题与正文重叠的问题。详见 [更新说明](docs/RELEASE_NOTES_0.3.51.md) 和 [测试范围](docs/RELEASE_VALIDATION_0.3.51.md)。

## 下载与系统要求

普通用户需要安装 **本地运行组件 + Zotero 插件**；浏览器扩展按需安装。只有 XPI，或只下载 GitHub 的 `Source code`，都不能获得完整运行环境。

在 [v0.3.51 发布页](https://github.com/ZakeryZhu/Agent-for-Research/releases/tag/v0.3.51) 的 **Assets** 中选择文件。下表说明各个文件的用途。

| 文件 | 用途 |
| --- | --- |
| `Agent-for-Research-0.3.51-macOS-arm64.zip` | Apple Silicon Mac 完整运行包，包含应用、配套 XPI 和安装说明 |
| `Agent-for-Research-0.3.51-Windows-x64.zip` | Windows x64 运行包；本版未完成 Windows 实机验收 |
| `zotero-research-agent-0.3.34.xpi` | 单独安装或升级 Zotero 界面插件 |
| `Agent-for-Research-browser-extension-0.2.2.zip` | 可选浏览器扩展；正常安装优先使用设置中的准备按钮 |
| `Agent-for-Research-0.3.51-source.zip` | 源码、测试与构建文档，不含独立 Python 运行环境 |
| `SHA256SUMS.txt` | 发行附件的 SHA-256 校验值 |

Zotero 插件目前限定 **Zotero 10.0 系列**。Mac 运行包面向 **Apple Silicon（arm64）、macOS 15 或更新版本**。本版已在 Apple Silicon Mac 验证；Windows x64 保留适配，但本轮没有 Windows 实机结果。Intel Mac、Linux 和其他 Zotero 大版本未验证。

## 安装到 Mac

1. 完整解压 Mac 运行包，将 **Agent for Research.app** 放到你有写入权限的固定位置，例如主目录下的 `~/Applications` 文件夹，再打开一次。它是后台运行组件，聊天界面在 Zotero 中；无需另装 Python 或 Docker。
2. 应用目前没有 Apple Developer ID 签名或公证。若 macOS 阻止首次打开，请先确认下载来源与校验值，再按 [Apple 官方说明](https://support.apple.com/en-us/102445) 在 **系统设置 → 隐私与安全性 → 仍要打开** 完成首次打开。
3. 在 Zotero 打开 **工具 → 插件**，点击齿轮菜单的 **从文件安装插件**（英文界面为 `Install Plugin From File…`），选择 `zotero-research-agent-0.3.34.xpi`，按提示完成安装并启用。
4. 打开 **Zotero 设置 → Agent for Research**，点击 **授权启动／重连**，允许插件启动已安装的本地运行组件。
5. 按下面的“配置模型”完成设置，即可从 Zotero 中的 **Agent for Research** 入口提问。

## 安装到 Windows

完整解压 Windows x64 运行包到固定文件夹，双击 **安装并启动.exe**。保留包内的全部文件和 `.runtime` 文件夹，不要在压缩包内运行，也不要只复制 EXE。随后按上面第 3—5 步安装 XPI、连接和配置模型。

本版 Windows 包由已有便携运行环境与本版源码组装，**未在 Windows 机器上重新完成安装和真实问答验收**。相关构建限制见 [Windows 文档](docs/WINDOWS_BUILD.md)。

## 配置模型

在 **设置 → Agent for Research** 展开 **模型服务**，添加自己的平台、API Key 和需要时的 Base URL；再展开 **聊天模型** 添加模型。可直接输入模型名称检索，也可点击 **获取模型** 后选择。选择默认模型后，点击 **保存并测试默认模型**；测试会调用所选服务并产生少量模型用量。

容量参数优先自动配置；若模型仍显示缺少容量信息，需在对应设置中补充后使用。已配置的其他模型可以从聊天输入框的模型选择栏切换，无需改成全局默认模型。

**高级设置** 中的“文献向量”和“文献精排”按需配置。未配置 Embedding 时，已解析的文字层 PDF 仍可读取并进行关键词检索；语义向量检索需要可用的向量服务。

## 文献自动处理

连接后自动同步可访问的文库元数据，并为可读取的本地 PDF 安排解析、OCR 和向量化，不需要逐个授权收藏夹。缺少本地 PDF、失效路径等异常附件会跳过，不阻塞其他文献；从其他电脑同步的条目仍需要先把附件下载到本机。

在 **设置 → Agent for Research → 文献处理** 中保留以下操作：**暂停本地解析 / OCR、暂停后台向量化、重试失败阶段、优先处理选中 PDF、刷新处理状态**。新安装默认开启处理；已有暂停设置会保留。重启后恢复持久化队列，尚未保存的当前页面或批次可能重新处理。

解析和 OCR 在本机进行，首次解析可能需要下载模型资源。Embedding 会把待向量化文本发送给配置的服务；聊天模型会收到问题、按需读取的文献内容和会话上下文。详见 [数据与隐私说明](docs/PRIVACY.md)。

## 联网文献检索（可选）

只阅读 Zotero PDF 时可跳过。设置中的 **联网文献检索** 包含两个入口：

- **Tinyfish·公网检索**：填写自己的 TinyFish API Key，点击 **保存并测试 TinyFish**。
- **浏览器插件·定向检索**：使用 Chrome 或 Edge 的现有网站登录状态，按下列步骤连接。

1. 在 **浏览器插件·定向检索** 中点击 **准备并打开扩展文件夹**。程序会打开本次应安装的 `browser-extension` 文件夹，并在按钮下方显示完整路径；该路径根据当前电脑生成。
2. Chrome：点击右上角拼图图标 → **管理扩展程序** → 打开 **开发者模式** → **加载未打包的扩展程序**。Edge：**扩展 → 管理扩展 → 开发人员模式 → 加载解压缩**。
3. **选择第 1 步准备按钮刚刚打开的那个文件夹**，再点 **选择** 或 **选择文件夹**。选择整个文件夹，不选 `manifest.json`，不选 `Agent for Research.app`，也不另找其他同名副本。
4. 打开浏览器中的 **Zotero Research Agent Browser** 扩展弹窗，点击 **授权并连接浏览器**，按浏览器提示允许。
5. 返回 Zotero，点击 **刷新浏览器连接**，确认显示 **已连接**。提问时勾选 `online search`，在问题中说明主题或网站。

已连接的扩展无需反复安装，安装后不要移动其文件夹。Chrome 和 Edge 各需连接一次；网站登录、验证码与机构订阅仍由用户完成。搜索结果只有题录或摘要时，不代表 Agent 已阅读全文。更多说明见 [浏览器检索](docs/browser-search.md)。

## 升级与已知限制

当前采用 Release 手动升级，尚无可用的插件自动更新地址。更换运行组件前结束正在执行的研究任务；按发行包安装说明升级，保留原数据目录。XPI 更新须通过 Zotero 的插件安装菜单完成；已有 0.3.34 插件和已连接的 0.2.2 浏览器扩展无需重复安装。

本版 Python 回归 **950 通过、2 跳过**；插件 0.3.34 的 Mac 窗口、升级和布局检查共 **303 项通过**；0.3.51 完成了真实模型三轮连续问答和安装包启动检查。上述检查的具体范围见 [验证说明](docs/RELEASE_VALIDATION_0.3.51.md)，不代表全部网站和平台组合均通过。

部分联网来源打开仍可能出现 `Invalid URL` 等错误，检索相关性也仍有待改进。模型接口可能延迟返回或生成错误工具参数；现有恢复机制不能消除服务端等待。大量检索结果进入请求会增加 token 用量，缓存命中率以服务商返回的实际数据为准，不保证高于 95%。

## 开发与许可证

共用源码位于 `backend`，Zotero 插件位于 `plugin`，浏览器扩展位于 `browser-extension`，测试位于 `tests`。开发环境使用 Python 3.12；Mac 和 Windows 运行环境分别构建。见 [Mac 构建说明](docs/MACOS.md)、[Windows 构建说明](docs/WINDOWS_BUILD.md) 与 [GitHub 发布步骤](docs/GITHUB_RELEASE.md)。

项目源码沿用 [MIT License](LICENSE)。第三方依赖与模型遵守各自许可证，相关声明保留在 `docs`；MIT 许可不替代第三方许可。历史记录见 [CHANGELOG_HISTORY.md](docs/CHANGELOG_HISTORY.md)。
