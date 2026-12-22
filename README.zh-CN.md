<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./assets/label-dark.png" />
    <source media="(prefers-color-scheme: light)" srcset="./assets/label.png" />
    <img src="./assets/label.png" alt="Agent for Research" width="510" />
  </picture>
</p>

<p align="center">
  <a href="README.md"><b>English</b></a> &nbsp; · &nbsp; <b>简体中文</b>
</p>

<p align="center">
  <strong>让你常用的 AI 直接读 Zotero 里的论文。</strong><br />
  直连四款 Agent，或用自己的 API Key 调用模型。跨篇对比，点引用回到 PDF 原页。
</p>

<p align="center">
  <a href="#模型与客户端"><kbd>&nbsp;<img src="plugin/icons/clients/codex.svg" width="21" height="21" align="middle" alt="" />&nbsp;Codex&nbsp;</kbd></a>
  &nbsp;&nbsp;&nbsp; <a href="#模型与客户端"><kbd>&nbsp;<img src="plugin/icons/clients/deepseek.svg" width="21" height="21" align="middle" alt="" />&nbsp;DeepSeek&nbsp;Harness&nbsp;</kbd></a>
  &nbsp;&nbsp;&nbsp; <a href="#模型与客户端"><kbd>&nbsp;<img src="plugin/icons/clients/antigravity.svg" width="21" height="21" align="middle" alt="" />&nbsp;Antigravity&nbsp;</kbd></a>
  &nbsp;&nbsp;&nbsp; <a href="#模型与客户端"><kbd>&nbsp;<img src="plugin/icons/clients/claude.svg" width="21" height="21" align="middle" alt="" />&nbsp;Claude&nbsp;Code&nbsp;</kbd></a>
</p>

<p align="center">
  <sub><b>Zotero 8 · 9 · 10 · 11</b> &nbsp; · &nbsp; <a href="#多轮追问时能复用多少上下文">一次多轮演示的输入缓存命中率达 <b>90%+</b></a></sub>
</p>

<p align="center">
  <a href="https://github.com/ZakeryZhu/Agent-for-Research/releases/latest"><img src="https://img.shields.io/github/v/release/ZakeryZhu/Agent-for-Research?style=flat-square&label=Release&color=1f6feb" width="106" height="20" alt="Latest Release" /></a>
  <a href="#快速安装"><img src="https://img.shields.io/badge/OS-Windows%20%7C%20macOS%20%7C%20Linux-4b5563?style=flat-square" width="193" height="20" alt="Windows x64 | macOS arm64 | Linux x86-64" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0969da?style=flat-square" width="82" height="20" alt="License: MIT" /></a>
</p>

<p align="center">
  <a href="https://github.com/ZakeryZhu/Agent-for-Research/releases/download/v0.3.73/zotero-research-agent-0.3.56.xpi"><b>下载&nbsp;.xpi</b></a> ·
  <a href="#快速安装">安装</a> ·
  <a href="#使用示例">示例</a> ·
  <a href="#功能一览">功能</a> ·
  <a href="#证据与数据流向">隐私</a> ·
  <a href="#文档导航">文档</a>
</p>

<p align="center">
  <a href="assets/screenshots/paper-reading-zh-CN.png?raw=1">
    <img src="assets/screenshots/paper-reading-zh-CN.png" alt="Zotero 左侧是 Transformer 架构图，右侧是中文提问、研究进展和带有原文引用的回答，底部显示索引就绪及缓存命中率" width="960" />
  </a>
  <br />
  <sub><i>用翻译实例解释 Transformer <a href="https://arxiv.org/abs/1706.03762">图 1</a> 中的三种注意力。</i></sub>
</p>

https://github.com/user-attachments/assets/88937a99-ac07-4037-97bc-cace66f2aad1

**演示视频** &nbsp; 0:03 连接模型 · 0:20 论文精读 · 0:46 核对引用 · 0:54 跨篇对比 · 1:21 OCR · 1:34 定向检索

## 快速安装

**适用版本**　Zotero 8、9、10、11。支持 Windows x64、Apple 芯片 Mac（macOS 15 及以上），另提供 Linux x86-64 实验性支持。

1. **安装插件。** [下载 Zotero 插件（.xpi）](https://github.com/ZakeryZhu/Agent-for-Research/releases/download/v0.3.73/zotero-research-agent-0.3.56.xpi)。打开 Zotero 的「工具 → 插件」，点齿轮，选择「从文件安装插件…」，选中下载的 `.xpi` 文件。
2. **等待本地组件连接。** 保持 Zotero 开启，插件会自动下载并校验运行组件。首次安装预留约 2 GB，索引和 OCR 资源另计。看到「本地组件已连接」即可继续。
3. **选择一种连接方式。** 打开「设置 → Agent for Research → 模型服务」，按下表配置。回到聊天框，在发送键旁选择刚连接的客户端或模型。

| 连接方式 | 在「模型服务」里这样设置 |
| --- | --- |
| 客户端 | 在「客户端直连」展开客户端，登录后点「保存并连接」。缺少命令行程序时可点「一键安装 CLI」。 |
| API Key | 在「API 连接」选择服务商，填入密钥，点「获取模型」。勾选支持工具调用和流式输出的模型，点「添加并测试所选模型」。测试会产生少量用量。 |

<a name="单篇精读"></a>

**第一次提问**　打开一篇可以选中文字的 PDF，点击 Zotero 工具栏上的 **Agent for Research**。首次使用时按提示授权文献读取，确认左下角显示「当前文献」，就可以提问了。

> 作者用什么证据支持主要结论？请找出一处关键数据和一处作者承认的局限，分别标出原文出处。

把鼠标移到引用上，先看文献名、原文片段和页码。点击本地 PDF 引用，回到对应页面。遇到跨页段落，插件会结合引用上下文和 PDF 文字定位。封面和前言也计入 PDF 文件页序，所以它可能与纸面上的印刷页码不同。

<details>
<summary><b>系统要求、版本对应与升级说明</b></summary>

- **Windows** 需要 x64 系统、64 位 Zotero 8–11、Windows PowerShell 和 .NET Framework 4.8 或更高版本。
- **macOS** 需要 Apple 芯片、macOS 15 或更高版本及原生 arm64 版 Zotero 8–11。本地运行组件尚未经 Apple 公证。若系统阻止打开，请参考 [Apple 官方说明](https://support.apple.com/zh-cn/102445)。
- **Linux** 目前面向 x86-64 桌面环境。已在 WSL 2 的 Ubuntu 24.04 上测试。解包需要 `/usr/bin/tar`，持久保存密钥需要可用且已解锁的 Secret Service。
- [发布版 v0.3.73](https://github.com/ZakeryZhu/Agent-for-Research/releases/tag/v0.3.73) 对应 Zotero 插件 **0.3.56**、本地运行组件 **0.3.73** 和可选浏览器扩展 **0.2.11**。
- 插件 `0.3.46` 及更早版本需手动覆盖安装一次，可保留设置、聊天和索引。后续版本遵循 Zotero 的自动更新设置。
- 从运行组件 `0.3.60` 或更早版本升级时，等下载完成并结束当前任务后，重启一次电脑再打开 Zotero。后续版本会等任务结束后自动切换。
- 从 `0.3.65` 起，OCR 按页保存进度，完成后生成一份增强索引。旧数据不会自动删除。需要回收空间时，请参阅[旧版 OCR 索引空间回收指南](docs/OCR_INDEX_RECOVERY.md#中文说明)。

</details>

<a name="核心功能说明"></a>

## 使用示例

<a name="文献对比"></a>

### 跨收藏夹对比两篇论文

点击聊天框左下角的文件夹，打开「选择文献…」。在「全部文献」里展开不同的收藏夹，分别勾选论文，到「已选」核对后点「确定」。同一篇文献出现在多个收藏夹时只计一次。

<p align="center">
  <a href="assets/screenshots/choose-papers-zh-CN.png?raw=1"><img src="assets/screenshots/choose-papers-zh-CN.png" width="960" alt="在 Zotero 的两个收藏夹中分别勾选稀疏注意力与检索增强生成论文，已选两篇" /></a>
  <br />
  <sub>真实 Zotero 选文界面，使用示例文献库。点击图片可放大。</sub>
</p>

> 在长文档问答中，稀疏注意力和检索增强生成哪种更省显存？请对照两篇论文的文档长度、硬件、准确率和峰值显存。实验条件不一致时，指出哪些数字不能直接比较。

要换一组文献，点「清空」即可。之前的勾选立即取消，面板保持展开，搜索词和滚动位置也会保留。只想读当前 PDF 时，清空后回到阅读器即可。

### 从两篇论文追到第三篇

选好两篇文章，先问它们的分歧。读完回答，在同一对话里点击地球图标，接着问第二句。

> **第一问**　这两篇论文在哪个问题上意见不同？把各自的证据排在一起，标出原文页码。
>
> **追问**　在知网找讨论这处分歧的相关文献。哪篇的全文提供了新的证据？哪些判断目前只能从摘要里看出来？

[API 模式下连接浏览器](#联网检索)后，插件可以沿用浏览器已有的数据库访问权限。知网如提示验证，请在原阅读页完成。看到论文题名后，可以继续问「这条结论依据的是摘要，还是正文的哪一页？」

### 去指定数据库找论文，再核对正文

在 [API 模式下连接浏览器](#联网检索)，点击地球图标开启联网检索。可以把数据库、论文标识和要核对的指标写在同一个问题里。

> 在 Web of Science 检索 DOI `10.1038/s41586-021-03819-2`，从记录页进入 Nature 原文。比较 AlphaFold 和第二名在 CASP14 中的主链误差中位数，列出单位、95% 置信区间和原文依据。

| Zotero 中的回答 | Nature 原文中的数据 |
| :---: | :---: |
| [![Agent 返回的两组误差中位数和置信区间](assets/screenshots/wos-answer-zh-CN.jpg)](assets/screenshots/wos-answer-zh-CN.jpg?raw=1) | [![Nature 正文中报告的两组中位数与置信区间](assets/screenshots/wos-source.jpg)](assets/screenshots/wos-source.jpg?raw=1) |

这次演示中，Agent 从数据库记录进入 [Nature 原文](https://doi.org/10.1038/s41586-021-03819-2)。两图中的中位数和置信区间可以逐项核对。实际能否读到正文取决于登录状态、机构订阅和出版方授权。只拿到摘要时，可以继续追问「哪些问题必须读到全文才能回答？」

<a name="导入-skill"></a>

### 把自己的综述写法存成技能

在「设置 → Agent for Research → 扩展技能」中可启用内置的「文献综述写作」。如果你有自己的写作习惯，可以导入 UTF-8 编码的 Markdown 文件，如 `SKILL.md`。先试试这份[综述技能示例](docs/examples/review-disagreements-zh-CN.md)。

> **围绕分歧写综述**
>
> - 按研究问题组织段落。把支持和反对同一观点的证据放在一起。
> - 遇到分歧时，比较样本、材料、方法和评价标准，解释可能的原因。
> - 标明每个关键判断的出处，区分作者的结论和你据此作出的推断。
> - 最后列出这组文献还无法回答的问题。

保存示例文件，点击「导入技能」，检查正文后确认导入。勾选文献，在聊天框输入 `/`，选中已启用的技能，再输入本次的研究问题。

> 这些研究对字幕翻译中省略信息的影响有何分歧？请分别讨论理解准确率和阅读负担。

技能只用于这次提问。插件读取 Markdown 文字，不执行配套脚本。技能正文会随问题发给所选模型或客户端，导入前请检查是否含有密钥或私人信息。

<a name="功能速览"></a>
<a name="库内检索"></a>

## 功能一览

| 任务 | 操作与结果 |
| --- | --- |
| 库内检索 | 在当前 PDF、勾选的论文、当前收藏夹或全部已同步文献中查找证据。检索收藏夹时可选择是否包含子收藏夹。 |
| 图文问答 | 选中文字提问，或框选 PDF 区域，先检查本地识别出的文字，再连同页码发给模型。 |
| 跨篇对比 | 按标题、作者、标签或年份搜索并跨收藏夹勾选。可以比较实验设计、提取数据，也可以综合多篇论文的观点。 |
| 核查引用 | 悬停预览摘录，点击定位原页。历史引用会保留当时的内容版本，便于核查更新前的证据。 |
| 用量统计 | 对话中可以继续追问、切换模型，在支持的模型上调整推理强度。服务返回用量时可查看 Token 消耗和缓存命中率。 |
| 扫描识别 | 选择本地 RapidOCR 或云端 MinerU。文字识别和向量化可分别启动、暂停和恢复。 |
| 联网查证 | 通过 Chrome、Edge 在已登录的网站检索，或用 TinyFish 搜索公开网页。直连客户端使用自身提供的联网工具。 |
| 写作技能 | 启用内置综述技能，或从 Markdown 导入自己的写作、提取和核查规则。 |

<a name="ai-客户端mcp-与-cli"></a>

### 模型与客户端

- **在 Zotero 中使用客户端。** 直连 Codex、Claude Code、Antigravity 或 DeepSeek Harness，可跟随客户端默认模型。登录、上下文和费用由所选客户端及其模型渠道管理。同一聊天和文献范围可延续客户端会话，换客户端或研究范围会使用独立上下文。
- **使用自己的 API。** 支持兼容 Chat Completions 或 Responses 的服务。无法获取模型列表时可手动输入模型 ID。切换模型后，下一次提问使用新选模型的连接和密钥。
- **在外部客户端中查 Zotero。** 单独配置 [MCP 服务](docs/MCP_AND_CLI.md#connect-clients) 后，可在客户端的聊天窗口检索已授权并建立索引的文献。下方列出了可用工具。

<details>
<summary><b>6 个只读文献工具及权限范围</b></summary>

| MCP / CLI 工具 | 返回内容 |
| --- | --- |
| `library_status` | 已同步和可读的文献数量、尚未完成的索引阶段 |
| `library_list` | 分页列出文献、Zotero 定位信息和正文可用状态 |
| `library_search` | 在本地按关键词检索，区分题录命中和正文证据 |
| `document_read` | 按顺序读取已索引的文献片段及 PDF 文件页码 |
| `chunk_read` | 分段读完一条较长的证据，检查上下文 |
| `citation_get` | 查询指定文献或片段的 Zotero 元数据与原文位置 |

这六个工具只读已有数据，不启动 OCR，也不主动调用模型。`agent-for-research` 命令行可使用相同工具。参阅[命令示例](docs/MCP_AND_CLI.md#unified-cli)。

客户端另有自己的工具。在「客户端直连」中可为每个客户端选择「请求批准」「帮我批准」或「完全访问」。这些设置只适用于客户端转交给 Zotero 的授权请求，客户端和操作系统仍可能要求本人确认。[权限说明](docs/MCP_AND_CLI.md#哪些操作需要本人确认)

</details>

### 多轮追问时，能复用多少上下文？

在一次[多轮演示](https://github.com/ZakeryZhu/Agent-for-Research/blob/ae80f17823ff40a2a88fa249c9afe174044f2931/README.md#L250-L252)中，服务商报告的输入 Token 缓存命中率达到 **90%+**。聊天框下方可以查看当前对话的用量。这个数字只统计服务商返回了缓存详情的输入，实际命中率及费用取决于模型、对话内容和服务商定价。

### 联网检索

先在「设置 → Agent for Research → 联网检索」选择渠道，再回到 **API 对话**，点击输入框旁的地球图标，浅灰底表示开启。新会话默认关闭，之后每个会话分别记忆。暂无可用渠道时，点击图标会打开设置。

| 渠道 | 适用情况 | 如何连接 |
| --- | --- | --- |
| [Chrome](https://chromewebstore.google.com/detail/kicpmaiahhhhnebkneanhnfhfagnbgil) 或 [Edge](https://microsoftedge.microsoft.com/addons/detail/ljjlhhokbinopdkjeioeodejpmhibdbg) | 搜索公开网页，或指定知网、Web of Science 等网站，沿用浏览器登录状态 | 从对应商店安装扩展并确认浏览器所需权限。本地组件就绪后会自动连接。 |
| TinyFish | 不打开本地浏览器，搜索公开网页 | 填写 TinyFish API Key，启用服务。 |

已安装 Chrome 或 Edge 商店扩展 0.2.11 的用户可以继续使用原版。若知网标签页长时间未使用，先切回页面确认可以正常检索，再回到 Zotero 提问。

只想用浏览器时，关闭「启用 TinyFish」即可保留密钥，设置对新问题生效。TinyFish 暂时不可用时，已连接的浏览器可通过单独的 Bing 标签页继续检索。

**直连客户端**使用各自的联网工具。能搜索公开网页的客户端未必能操作你已登录的浏览器。若需要使用机构订阅，请先核实当前连接能否访问目标网站。[浏览器检索指南](docs/browser-search.md)

<a name="扫描识别"></a>

### 文献处理与 OCR

授权后，插件先在本地提取可读文字并建立关键词索引。打开「设置 → Agent for Research → 文献处理」，按需要开启以下功能。

- **扫描页和表格。** 本地 RapidOCR 在电脑上运行，云端 MinerU 接收需要识别或解析表格的页面。OCR 默认暂停，两种模式初次启动时分别确认。仅保存密钥或切换模式不会启动任务。
- **语义检索。** 「文献向量化」可帮助找到措辞不同但含义相近的段落。「文献召回精排」在检索时对候选结果重新排序。只做关键词检索时可不配置这两项。
- **中断与恢复。** 重启后，运行中的任务从已保存的页面或向量批次继续，手动暂停的任务保持暂停。部分页面识别失败时，其他可读页面仍可检索。

## 证据与数据流向

<p align="center">
  <a href="./assets/how-evidence-flows.png?raw=1">
    <img src="./assets/how-evidence-flows.png" alt="本地索引、可选的 OCR 和联网检索如何为 Zotero 及所连客户端的回答提供证据" width="960" />
  </a>
  <br />
  <sub><a href="./assets/how-evidence-flows.png?raw=1">查看原图</a></sub>
</p>

文献读取授权覆盖个人库和群组库的所有收藏夹。**每次提问的研究范围单独选择。** 缺少本地附件时，插件会跳过该文件，不会自动下载。

| 处理环节 | 数据去向 |
| --- | --- |
| 本地处理 | PDF 文字提取、关键词索引和本地 OCR 在电脑上完成。框选截图的像素留在本机。 |
| 回答问题 | 选定的模型或客户端会收到问题、必要的对话上下文、所选技能和相关摘录。工具结果也可能带有 PDF 插图。 |
| 可选云服务 | MinerU 接收待处理页面。远程向量化和精排服务接收各自需要处理的文本。 |
| 浏览器扩展 | 连接期间，本地组件会收到支持的已打开标签页的标题、网址和状态，可能包括与任务无关的标签页。网页正文按任务读取。 |

[数据与隐私说明](docs/PRIVACY.md) · [浏览器扩展隐私说明](docs/BROWSER_PRIVACY.md)

## 常见问题

<details>
<summary><b>已有 Agent 账号，还要单独买 API 吗？</b></summary>

直连时沿用客户端的登录状态和模型渠道。使用哪种模型、是否另行计费，取决于你的客户端账户和套餐。用自己的 API Key 提问时，由对应服务商计费。

</details>

<details>
<summary><b>能搜到文献，为什么看不到正文引用？</b></summary>

先看这次回答引用了题录、摘要还是正文。本地文献需要有可读的 PDF 附件，扫描件需完成文字识别。在线文献还取决于数据库权限和页面验证。可以追问「请给出支持这个判断的原文及页码」，再回到 PDF 核对。

</details>

<details>
<summary><b>缓存命中率能换算成省下的费用吗？</b></summary>

缓存命中率只说明有多少输入被复用。费用还取决于缓存输入、普通输入、输出各自的单价和用量。[查看演示的统计范围](#多轮追问时能复用多少上下文)。

</details>

## 文档导航

<a name="界面语言"></a>

**切换插件语言**　打开「设置 → Agent for Research → 界面设置」，选择「跟随 Zotero」「简体中文」或「English」，重启 Zotero 后生效。切换只影响界面和状态提示，文献、引文和历史回答保留原文。

| 用户指南 | 工程与平台构建 |
| :--- | :--- |
| [模型与服务商配置](docs/MODEL_SETUP.md) | [架构与开发指南](docs/DEVELOPMENT.md) |
| [客户端、MCP 与 CLI 配置](docs/MCP_AND_CLI.md) | [macOS 运行组件说明](docs/MACOS.md) |
| [浏览器联网检索指南](docs/browser-search.md) | [Windows 构建与运行组件](docs/WINDOWS_BUILD.md) |
| [数据流向与隐私说明](docs/PRIVACY.md) | [GitHub 发布流程](docs/GITHUB_RELEASE.md) |
| [备份与迁移](docs/BACKUP.md) | [旧版 OCR 索引空间回收](docs/OCR_INDEX_RECOVERY.md#中文说明) |

## 开源许可

项目源代码基于 [MIT 许可证](LICENSE) 开源。随附的第三方依赖与模型各自保留原有许可证，详见 [Windows 依赖声明](docs/THIRD_PARTY.json) 和  [macOS 依赖声明](docs/THIRD_PARTY_MACOS.json)。

<p align="center">
  <a href="#快速安装">返回安装说明</a> &nbsp; · &nbsp; <a href="README.md">English</a>
</p>
