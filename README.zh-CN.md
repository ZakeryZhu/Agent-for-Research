<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./assets/label-dark.png" />
    <source media="(prefers-color-scheme: light)" srcset="./assets/label.png" />
    <img src="./assets/label.png" alt="Agent for Research" width="410" />
  </picture>
</p>

<p align="center">
  <b>集成在 Zotero 中的开源 AI 科研助手</b><br />
  检索文献库和在线数据库，精读 PDF，梳理研究进展，点击引用回查原文。
</p>

<p align="center">
  <a href="https://github.com/ZakeryZhu/Agent-for-Research/releases/latest"><img src="https://img.shields.io/github/v/release/ZakeryZhu/Agent-for-Research?style=flat-square&amp;label=Release&amp;color=1f6feb" width="88" height="17" alt="最新发行版" /></a>
  <a href="https://chromewebstore.google.com/detail/kicpmaiahhhhnebkneanhnfhfagnbgil" title="从 Chrome 应用商店安装浏览器扩展"><img src="https://img.shields.io/badge/Chrome-Install-1967d2?style=flat-square" width="81" height="17" alt="从 Chrome 应用商店安装浏览器扩展" /></a>
  <a href="https://microsoftedge.microsoft.com/addons/detail/ljjlhhokbinopdkjeioeodejpmhibdbg" title="从 Microsoft Edge 加载项商店安装浏览器扩展"><img src="https://img.shields.io/badge/Edge-Install-087c8b?style=flat-square" width="67" height="17" alt="从 Microsoft Edge 加载项商店安装浏览器扩展" /></a>
  <br />
  <a href="https://zotero-chinese.com/plugins/ZakeryZhu/Agent-for-Research" title="Zotero 中文社区 · 已收录"><img src="https://zotero-chinese.com/badges/listed.svg" width="117" height="17" alt="Zotero 中文社区 · 已收录" /></a>
  <a href="https://github.com/0xsline/awesome-deepseek-harness/blob/main/README.zh-CN.md#ide--clients" title="已收录于 Awesome DeepSeek Harness"><img src="https://awesome.re/mentioned-badge-flat.svg" width="94" height="17" alt="已收录于 Awesome DeepSeek Harness" /></a>
  <a href="https://mcpservers.org/zh-CN/servers/github-com-zakeryzhu-agent-for-research-blob-main-docs-mcpandcli-md" title="已收录于 MCPServers.org"><img src="https://mcpservers.org/badge.svg" width="139" height="17" alt="已收录于 MCPServers.org" /></a>
  <br />
  <a href="#快速安装"><img src="https://img.shields.io/badge/Zotero-8%20%7C%209%20%7C%2010%20%7C%2011-cc2936?style=flat-square" width="117" height="17" alt="Zotero 8 | 9 | 10 | 11" /></a>
  <a href="#快速安装"><img src="https://img.shields.io/badge/OS-macOS%20%7C%20Windows-4b5563?style=flat-square" width="116" height="17" alt="macOS (Apple Silicon) | Windows x64" /></a>
  <a href="https://github.com/ZakeryZhu/Agent-for-Research/actions/workflows/quality.yml"><img src="https://img.shields.io/github/actions/workflow/status/ZakeryZhu/Agent-for-Research/quality.yml?branch=main&amp;style=flat-square&amp;label=CI" width="63" height="17" alt="主分支自动检查状态" /></a>
  <a href="https://github.com/ZakeryZhu/Agent-for-Research/stargazers"><img src="https://img.shields.io/github/stars/ZakeryZhu/Agent-for-Research?style=flat-square&amp;label=Stars&amp;color=996515" width="53" height="17" alt="GitHub Stars" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0969da?style=flat-square" width="69" height="17" alt="MIT 许可证" /></a>
</p>

<p align="center">
  <a href="https://github.com/ZakeryZhu/Agent-for-Research/releases/download/v0.3.129/zotero-research-agent-0.3.58.xpi"><b>下载 Zotero 插件（.xpi）</b></a> ·
  <a href="#快速安装">安装</a> ·
  <a href="#功能速览">功能速览</a> ·
  <a href="#证据与数据流向">证据流向</a> ·
  <a href="#文档导航">文档</a>
  <br />
  <sub>下载后在 Zotero 中打开「工具 → 插件」，点击齿轮，选择「从文件安装插件」，选中 .xpi 文件。</sub>
</p>

<p align="center">
  <a href="assets/screenshots/paper-reading-en.png?raw=1">
    <img src="assets/screenshots/paper-reading-en.png" width="960" alt="Zotero 阅读器左侧展示 Transformer 架构图，右侧是英文问答、研究进展、引用与用量" />
  </a>
  <br />
  <sub>在 Zotero 中对照 <a href="https://arxiv.org/abs/1706.03762">Attention Is All You Need</a> 的架构图阅读回答 · <a href="assets/screenshots/paper-reading-zh-CN.png?raw=1">查看中文界面</a></sub>
</p>

https://github.com/user-attachments/assets/3af0e1d0-09f1-4d62-b986-f9ed8c60cc86

<p align="center">
  <a href="README.md"><b>English</b></a> &nbsp;·&nbsp; <b>简体中文</b>
</p>

## 0.3.58 更新与修复

- **分支到新聊天**。点击回复旁的分支图标，从这条回复继续提问。新聊天继承到该回复为止的上下文，后续消息留在原会话。API 模型和本地客户端均可使用。
- **在 Zotero 中处理 Codex 请求**。聊天栏里可以看进度、回答追问、同意或拒绝授权，也能停止任务。连接使用 Codex 桌面端，浏览器工具能否使用取决于客户端配置和网站权限。
- **本地客户端与自动重连**。新增 WorkBuddy，客户端可分别选择授权档位。重启后插件会自动检测并尝试重连本地组件。
- **文献检索与引文核对**。增加 OpenAlex 检索和可用全文读取工具，改进 DOI 链接和施引文献定位。能否读取全文取决于来源是否提供正文及你的访问权限。
- **聊天与设置界面**。提供 12 种背景，首次使用默认纯白。修复窄栏中发送键跑到左侧的问题。五个设置导航新增图标，空间不足时自动隐藏。获取模型后点「添加」即可测试并保存。

## 功能速览

<table>
  <tr>
    <td width="98"><a href="#单篇精读">单篇精读</a></td>
    <td>选中一段文字或框选图表提问，点回答里的引用回到 PDF 原页。</td>
  </tr>
  <tr>
    <td><a href="#库内检索">库内检索</a></td>
    <td>在 Zotero 全库或指定收藏夹里找论文，查看命中的原文和页码。</td>
  </tr>
  <tr>
    <td><a href="#联网检索">联网检索</a></td>
    <td>在模型 API 模式下，通过 Chrome 或 Edge 扩展检索已登录的知网、Web of Science 等数据库，也可用 TinyFish 搜索公开网页。</td>
  </tr>
  <tr>
    <td><a href="#文献对比">多篇研读</a></td>
    <td>跨收藏夹勾选论文，梳理共同主题，对比研究方法和结论。</td>
  </tr>
  <tr>
    <td><a href="#扫描识别">扫描识别</a></td>
    <td>用本地 RapidOCR 或云端 MinerU 识别扫描页，再检索和引用正文。</td>
  </tr>
  <tr>
    <td><a href="#导入-skill">导入 Skill</a></td>
    <td>导入自己的 <code>SKILL.md</code> 或其他 Markdown 文件，在聊天框输入 <code>/</code> 选用。</td>
  </tr>
</table>

## 快速安装

| 系统 | 运行要求 |
| --- | --- |
| Windows x64 | 64 位 Zotero 8–11、Windows PowerShell、.NET Framework 4.8 或更高版本 |
| macOS 15 及以上 | Apple 芯片，原生 `arm64` 版 Zotero 8–11 |

1. [**下载 Zotero 插件（.xpi）**](https://github.com/ZakeryZhu/Agent-for-Research/releases/download/v0.3.129/zotero-research-agent-0.3.58.xpi)。在 Zotero 打开「工具 → 插件」，点右上角齿轮，选择「从文件安装插件…」，选中下载的文件。
2. **保持 Zotero 开启**，等待插件自动下载并校验本地运行组件。首次安装预留约 2 GB，OCR 资源和文献索引另占空间。运行组件连接后即可开始对话。
3. 进入 **设置 → Agent for Research → 模型服务**，按下表选择一种接入方式。

| 接入方式 | 怎么连接 |
| --- | --- |
| **本地客户端** | 展开 Codex、Claude Code、Antigravity、WorkBuddy 或 DeepSeek Harness。按对应卡片的安装说明准备客户端。按提示登录，点「保存」。可分别设置工具权限。 |
| **模型 API** | 选择服务商，填入 API Key，点「模型获取」，在所需模型旁点「添加」。测试会发出一个简短请求，服务商可能收取费用。 |

回到聊天框选择刚连接的客户端或模型。打开一篇本地 PDF，按提示授权文献读取，将范围切到当前 PDF。可以先问一个能回到原文核对的问题。

> 作者最重要的结论是什么？找出直接支持它的实验，解释实验条件，并给出可以点开的原文引用。

[模型配置](docs/MODEL_SETUP.md) · [客户端登录与权限](docs/MCP_AND_CLI.md) · [发行说明与校验值](https://github.com/ZakeryZhu/Agent-for-Research/releases/tag/v0.3.129)

<details>
<summary><b>版本对应、覆盖升级与 macOS 首次启动</b></summary>

1. **版本对应**　发行版 **v0.3.129** 包含 Zotero 插件 **0.3.58** 和本地运行组件 **0.3.129**。可选的浏览器扩展为 **0.2.11**。
2. **覆盖升级**　从文件安装新版 `.xpi` 可保留设置、对话和索引。插件 `0.3.46` 及更早版本需先手动覆盖一次，后续更新遵循 Zotero 的自动更新设置。浏览器扩展由各自的应用商店更新。
3. **从运行组件 0.3.60 或更早版本升级**　等下载完成并结束当前任务后，重启一次电脑，再打开 Zotero。后续版本会等任务结束后自动切换。
4. **macOS 提示无法打开**　本地运行组件尚未经过 Apple 公证。请先核对下载来源，参阅 [Apple 官方说明](https://support.apple.com/zh-cn/102445)。
5. **旧版 OCR 索引占用较大**　`0.3.65` 起按页保存进度，完成后发布一份增强索引。旧数据会保留，可按[空间回收指南](docs/OCR_INDEX_RECOVERY.md#中文说明)离线检查。

</details>

<a name="核心功能说明"></a>

## 使用示例

### 单篇精读

1. 打开论文后，可以直接问整篇，也可以选中段落，或用聊天框旁的截图工具框选图表。框选区域会在本地识别，发送前可以检查和修改文字。
2. 点回答中带下划线的引用，先看来源片段，再跳回 PDF 对应页核对上下文。页码按 PDF 文件的实际页序计算，可能与排版页码不同。

### 文献对比

1. 点聊天框左下角的文件夹，在范围菜单点 **选择文献… → 全部文献**。展开收藏夹，或按题名、作者、标签和年份搜索。
2. 勾选论文后，在 **已选** 中核对名单。同一篇文献出现在多个收藏夹里也只算一次。点 **确定** 后，在聊天框写明要比较的内容。
3. 换一组论文时点 **清空**，勾选立即取消，搜索词、展开的收藏夹和滚动位置都会保留。要回到单篇问答，清空后打开目标 PDF，或在 Zotero 中单选一篇文献。

<p align="center">
  <a href="assets/screenshots/paper-comparison-zh-CN.png?raw=1">
    <img src="assets/screenshots/paper-comparison-zh-CN.png" width="960" alt="Zotero 示例文献库的选文面板里展开了高效注意力机制和检索增强生成两个收藏夹，各勾选一篇论文，准备比较显存开销" />
  </a>
</p>

### 库内检索

点聊天框左下角的文件夹，选定这次提问要查的范围。如果之前手动勾选过论文，先在选文面板点 **清空**。

| 检索范围 | 会查哪些文献 |
| --- | --- |
| 全部已同步文献 | 已授权并同步到插件的文献 |
| 当前收藏（不含子收藏） | 只查在 Zotero 中选中的收藏夹 |
| 当前收藏（含子收藏） | 同时查找该收藏夹及其下属收藏夹里的文献 |

1. **记得原话**　用关键词查找已索引的正文，点引用核对上下文。
2. **只记得大意**　在「设置 → Agent for Research → 文献处理」中配置并启动「文献向量化」，查找意思相近的段落。候选段落较多时，还可以启用「文献召回精排」。

如果能找到题名却看不到正文，先检查 PDF 是否已下载、索引是否完成。扫描版论文请看[扫描识别](#扫描识别)。

### 联网检索

> 给我在 Web of Science 上找一篇关于大语言模型长文本理解的论文，打开全文并讲解正文。关键信息放在文章中间时，模型更容易漏掉吗？作者是怎么验证的？

使用 **模型 API** 时，在「设置 → Agent for Research → 联网检索」中选择检索方式。两种方式可以单独使用。直连客户端的用户请看[客户端联网检索说明](#常见问题)。

1. **浏览器插件**　要查知网、Web of Science 或学校订阅的期刊，安装 [Chrome 插件](https://chromewebstore.google.com/detail/kicpmaiahhhhnebkneanhnfhfagnbgil) 或 [Edge 插件](https://microsoftedge.microsoft.com/addons/detail/ljjlhhokbinopdkjeioeodejpmhibdbg)，在对应浏览器登录数据库。无需 TinyFish 密钥。
2. **TinyFish**　要查公开网页，点 [获取 API Key](https://agent.tinyfish.ai/api-keys)，填入密钥，点「保存」并启用 TinyFish。无需安装浏览器插件。

回到聊天框，点截图按钮旁的 **地球图标** 开启联网检索。要查特定数据库，在提问里写明站点名称。只想找公开资料时，直接描述研究方向即可。研究日志会列出 Agent 打开的页面，点引用可以核对原文。

<details>
<summary><b>切换检索方式与排查连接问题</b></summary>

1. 新会话默认关闭联网。地球图标灰显时，点击它即可检查浏览器连接或 TinyFish 配置。
2. 关闭 TinyFish 会保留密钥，后续提问可只用已连接的浏览器。TinyFish 暂不可用时，公开检索可在已连接浏览器的独立 Bing 标签页中继续。
3. 全文访问取决于登录状态、机构订阅和出版方的开放范围。如果只能读到摘要，可以让 Agent 标出无法核对的结论。
4. [浏览器检索与故障排查](docs/browser-search.md) · [扩展权限与隐私](docs/BROWSER_PRIVACY.md)

</details>

<p align="center">
  <a href="assets/screenshots/web-search-settings-zh-CN.png?raw=1">
    <img src="assets/screenshots/web-search-settings-zh-CN.png" width="620" alt="联网检索设置，上方是 Chrome 和 Edge 插件入口，下方是 TinyFish 开关、API Key 输入框及保存按钮" />
  </a>
</p>

<a name="文献处理与-ocr"></a>

### 扫描识别

如果 PDF 里的文字无法选中，可以用 OCR 识别扫描页。已有可读文字层的 PDF 可以直接检索，无需等待 OCR。

1. 打开「设置 → Agent for Research → 文献处理」，找到 **文献 OCR**。
2. 选 **本地 RapidOCR** 在本机识别，或选 **云端 MinerU** 并保存密钥。云端模式只上传需要识别或解析表格的页面。
3. 打开「文献 OCR」右侧的开关，首次启动时确认授权。识别完成后，打开目标 PDF，在聊天框选择当前文献提问。

<details>
<summary><b>暂停、重启与历史引用</b></summary>

1. OCR 和向量化可以分别暂停。重启 Zotero 后，运行中的任务从上次保存的页面或向量批次继续，手动暂停的任务保持暂停。
2. 某页识别失败时，其他页面仍可索引。
3. 暂停云端识别会停止新请求，已提交的任务可能继续运行。
4. 插件会保留原始文本和历史引用所用的版本。

</details>

<p align="center">
  <a href="assets/screenshots/document-ocr-zh-CN.png?raw=1">
    <img src="assets/screenshots/document-ocr-zh-CN.png" width="620" alt="文献 OCR 设置，可选本地 RapidOCR 或云端 MinerU，图中已选择云端模式，识别任务仍暂停" />
  </a>
</p>

### 导入 Skill

1. 打开 **设置 → Agent for Research → 扩展技能**，点 **导入技能**，选择自己的 `SKILL.md` 或其他 Markdown 文件。
2. 核对正文后点 **确认导入**，确保技能开关已打开。
3. 回到聊天框，输入 `/` 选择技能，再发送问题。所选技能仅对本次提问生效。

## 证据与数据流向

<p align="center">
  <a href="assets/how-evidence-flows-zh-CN.png?raw=1">
    <img src="assets/how-evidence-flows-zh-CN.png" width="960" alt="Zotero 的 PDF 在本地建立索引，按需识别扫描页。研究助手结合相关段落和可选的网页来源生成带引用的回答。客户端可通过 MCP 使用只读文献工具。" />
  </a>
  <br />
  <sub><a href="assets/how-evidence-flows-zh-CN.png?raw=1">查看中文高清流程图</a></sub>
</p>

1. **授权范围**　文献读取授权覆盖个人库和群组库中的所有收藏夹。聊天框的选文范围决定当前问题查哪些文献。仅打开设置不会授予读取权限。
2. **留在本机的内容**　PDF 文字提取、本地关键词索引、RapidOCR 和手动框选区域的文字识别在本机完成。框选时发送的是确认后的文字和来源信息，截图像素留在本机。
3. **发送给服务的内容**　对话模型或所连客户端会收到问题、必要的上下文和相关文献摘录。工具返回的内容可能包含论文插图。使用远程向量化、精排或云端 OCR 时，相应服务会收到所需文本或页面。

[数据与隐私说明](docs/PRIVACY.md) · [浏览器扩展的数据使用说明](docs/BROWSER_PRIVACY.md)

<a name="ai-客户端mcp-与-cli"></a>

## 常见问题

<details>
<summary><b>连接 Codex、Antigravity、Claude Code、WorkBuddy 或 DeepSeek Harness 后，还能联网检索文献吗？</b></summary>

取决于客户端自身是否已配置浏览器检索所需的工具和权限。如果客户端已启用内置联网搜索，检索公开资料时无需另行配置浏览器 MCP。

插件的 [Chrome 和 Edge 扩展](#联网检索)用于 API 对话，直连客户端时不会自动接入。

</details>

<details>
<summary><b>已有客户端账号，还要单独购买模型 API 吗？</b></summary>

从 Zotero 直连已登录的客户端，无需再在插件中填写聊天模型的 API Key。能用哪些模型、额度和计费方式由客户端账号及所选服务决定。向量化、精排和云端 OCR 等可选服务另行配置。

</details>

<details>
<summary><b>缓存命中 91% 代表省了 91% 的费用吗？</b></summary>

91% 来自一次多轮问答演示，仅按服务商返回缓存明细的输入计算。缓存输入如何计费、输出多少内容，都会影响最终费用。可以在聊天框下方查看用量和可用的缓存明细。

</details>

<details>
<summary><b>为什么搜得到题名，却找不到论文里的原话？</b></summary>

先确认 PDF 已下载到本机，再检查选文范围和索引进度。只有题录或摘要时，无法核对正文。扫描页需要完成 OCR。如果某篇论文尚未处理完，检索结果可能不完整。

</details>

<a name="界面语言"></a>

<details>
<summary><b>如何切换插件界面语言？</b></summary>

在「设置 → Agent for Research → 界面设置」中选择「跟随 Zotero」「简体中文」或「English」，重启 Zotero 后生效。已有消息、模型回答、论文和引文保留原文。

</details>

## 文档导航

| 使用与配置 | 开发与维护 |
| --- | --- |
| [模型与服务商配置](docs/MODEL_SETUP.md) | [架构与开发指南](docs/DEVELOPMENT.md) |
| [客户端、MCP 与命令行](docs/MCP_AND_CLI.md) | [macOS 运行组件](docs/MACOS.md) |
| [联网检索与浏览器扩展](docs/browser-search.md) | [Windows 构建与运行组件](docs/WINDOWS_BUILD.md) |
| [文献与对话数据的流向](docs/PRIVACY.md) | [GitHub 发布流程](docs/GITHUB_RELEASE.md) |
| [备份与迁移](docs/BACKUP.md) | [旧版 OCR 索引空间回收](docs/OCR_INDEX_RECOVERY.md#中文说明) |

## 开源许可

项目源代码采用 [MIT 许可证](LICENSE)。随附的第三方依赖与模型各自保留原有许可证，详见 [Windows 依赖声明](docs/THIRD_PARTY.json) 和 [macOS 依赖声明](docs/THIRD_PARTY_MACOS.json)。
