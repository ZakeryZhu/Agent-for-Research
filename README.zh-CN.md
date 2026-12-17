<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./assets/label-dark.png" />
    <source media="(prefers-color-scheme: light)" srcset="./assets/label.png" />
    <img src="./assets/label.png" alt="Agent for Research" width="512" />
  </picture>
</p>

<div align="center">

**Zotero 里的 AI 科研助手**

读懂论文，检索文献，点击引用回到原文。

<p align="center">
  <a href="https://github.com/ZakeryZhu/Agent-for-Research/releases/latest"><img src="https://img.shields.io/github/v/release/ZakeryZhu/Agent-for-Research?style=flat-square&label=Release&color=1f6feb" width="106" height="20" alt="Latest Release" /></a>
  <a href="#快速安装"><img src="https://img.shields.io/badge/OS-macOS%20%7C%20Windows-4b5563?style=flat-square" width="138" height="20" alt="macOS (Apple Silicon) | Windows x64" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0969da?style=flat-square" width="82" height="20" alt="License: MIT" /></a>
</p>

[**下载 Zotero 插件 (.xpi)**](https://github.com/ZakeryZhu/Agent-for-Research/releases/download/v0.3.68/zotero-research-agent-0.3.53.xpi) · [安装](#快速安装) · [文档](#文档导航) · [English](README.md)

</div>

<p align="center">
  <a href="assets/screenshots/paper-reading-zh-CN.png?raw=1">
    <img src="assets/screenshots/paper-reading-zh-CN.png" alt="Zotero 左侧是 Transformer 架构图，右侧是中文提问、研究进展和带有原文引用的回答，底部显示索引就绪及缓存命中率" width="960" />
  </a>
  <br />
  <sub><i>对照论文中的<a href="https://arxiv.org/abs/1706.03762">图 1</a>，用一个翻译例子看懂 Transformer 的三种注意力。</i></sub>
</p>

https://github.com/user-attachments/assets/053e079b-9245-4b85-a301-32dfd4928acd

---

<table>
  <tr>
    <td width="50%" valign="top">
      <b>阅读与对比论文</b><br />
      针对段落、插图、整篇 PDF 或一组文献提问。点击引用，即可回到对应的 PDF 页面核对原文。
    </td>
    <td width="50%" valign="top">
      <b>联网检索文献</b><br />
      用 Chrome 或 Edge 访问已登录的网站和机构订阅资源，也可以通过 TinyFish 检索公开网页。
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <b>建立本地索引</b><br />
      提取 PDF 中可读的文字，建立关键词索引。需要时再开启向量检索或 OCR。
    </td>
    <td width="50%" valign="top">
      <b>连接 AI 客户端</b><br />
      在 Zotero 中直连模型服务或本地客户端，也可以从外部客户端通过只读 MCP 工具检索已授权的文献库。
    </td>
  </tr>
</table>

---

## 证据与数据流向

<p align="center">
  <a href="./assets/how-evidence-flows.png?raw=1">
    <img src="./assets/how-evidence-flows.png" alt="本地索引、可选的 OCR 和联网检索如何为 Zotero 及所连客户端的回答提供证据" width="960" />
  </a>
  <br />
  <sub><a href="./assets/how-evidence-flows.png?raw=1">查看原图</a></sub>
</p>

PDF 文本提取和 RapidOCR 都在你的电脑上运行。手动启动云端 OCR 后，MinerU 只接收需要文字识别或表格解析的页面。远程向量化和精排服务会收到各自需要处理的文本。

对话模型会收到问题、必要的上下文和相关文献摘录。工具返回的内容也可能包含论文插图。你在阅读器中手动框选的截图则在本地识别，发送的是经你确认的文字及其来源信息。详见[数据与隐私说明](docs/PRIVACY.md)。

---

## 快速安装

1. **安装插件** — [**下载 Zotero 插件 (.xpi)**](https://github.com/ZakeryZhu/Agent-for-Research/releases/download/v0.3.68/zotero-research-agent-0.3.53.xpi)。在 Zotero 中打开「工具 → 插件」，点击右上角的齿轮，选择「从文件安装插件…」，然后选中下载好的 `.xpi` 文件。
2. **配置本地运行组件** — 保持 Zotero 开启，等待插件自动下载并校验配套组件。首次安装请预留约 2 GB 空间，OCR 资源和文献索引还需额外空间。运行组件连接后即可开始对话，选装的 OCR 组件会在后台继续安装。
3. **连接模型或本地客户端** — 打开「设置 → Agent for Research → 模型服务」。使用 API 时，选择服务商，填写 API Key，勾选模型并点击「添加并测试所选模型」。使用本地客户端时，在「客户端直连」中登录并连接。回到聊天框选择模型或客户端，打开 PDF 即可提问。

| 平台 | 系统要求 |
| :--- | :--- |
| **macOS** | Apple Silicon（`arm64`），macOS 15 及以上，原生 `arm64` 版 Zotero 10.0.x |
| **Windows** | `x64` Windows，64 位 Zotero 10.0.x，Windows PowerShell 及 .NET Framework 4.8 或更高版本 |

<details>
<summary><b>升级说明、版本对应关系、macOS 安全提示与旧版 OCR 空间回收</b></summary>

<br />

- **版本对应关系** — 发布版 **v0.3.68** 配套 Zotero 插件 **0.3.53** 与本地运行组件 **0.3.68**，并支持可选浏览器扩展 **0.2.11**（[发行说明与校验值](https://github.com/ZakeryZhu/Agent-for-Research/releases/tag/v0.3.68)）。
- **常规覆盖升级** — 在「工具 → 插件」中从文件安装新版 `.xpi` 直接覆盖，即可保留原有配置、对话与索引。插件 `0.3.46` 及更早版本需手动覆盖安装一次，后续版本遵循 Zotero 的自动更新设置。
- **从运行组件 0.3.60 或更早版本升级** — 等待新版下载完成，结束当前任务后重启一次电脑，再打开 Zotero。后续版本会等当前任务完成后自动切换。
- **macOS 未公证提示** — macOS 原生运行组件未经 Apple 公证，首次受阻时请参考 [Apple 官方打开说明](https://support.apple.com/zh-cn/102445)。
- **回收 0.3.65 之前版本的 OCR 索引空间** — 自 `0.3.65` 起，OCR 按页保存进度并在完成后发布单一增强索引，升级不会改动旧数据。如需离线检查并回收历史空间，请参阅[旧版 OCR 索引空间回收指南](docs/OCR_INDEX_RECOVERY.md#中文说明)。

</details>

---

## 核心功能说明

### 文献处理与 OCR

授权后，Agent for Research 会先在本地提取 PDF 中可读的文字。即使 OCR 尚未运行，也能建立关键词索引。**文献向量化**（Embeddings）与 **OCR** 可分别启动或暂停。OCR 支持本地 RapidOCR 和云端 MinerU，两种模式首次使用前都需要确认。**精排**（Reranking）在检索时按需调用。

<details>
<summary><b>断点续跑、引用版本保留与局部截图识别</b></summary>

<br />

- **暂停与继续** — 首次安装或首次升级到这套处理流程时，OCR 默认暂停。保存 MinerU 密钥或切换模式不会启动 OCR。重启 Zotero 后，已开启的任务从上次保存的页面或向量批次继续。手动暂停的任务会保持暂停。
- **索引与引用** — 只有需要文字识别或表格解析的页面才会进入 OCR 队列。某页识别卡住或失败，其他页面和论文仍可建立索引。OCR 完成后，原始文本和历史引用对应的版本都会保留。
- **局部截图识别** — 使用聊天框旁的截图工具可在本地识别框选区域，并在发送前检查和编辑提取出的文字。

</details>

### 联网检索

使用 API 模型对话时，点击截图按钮旁的**地球图标**即可允许按需联网，浅灰色底表示已开启。每个会话单独记忆开关状态，新会话默认关闭。若暂无可用服务，点击灰显的地球图标即可打开「联网检索」设置。下列方式任选一种即可。

| 检索渠道 | 适用范围 | 配置方式 |
| :--- | :--- | :--- |
| **浏览器扩展** *(v0.2.11)* | 公开网络及指定网站检索，支持复用浏览器已登录会话与高校/机构订阅权限 | 从 [Chrome 应用商店](https://chromewebstore.google.com/detail/kicpmaiahhhhnebkneanhnfhfagnbgil) 或 [Microsoft Edge 加载项商店](https://microsoftedge.microsoft.com/addons/detail/ljjlhhokbinopdkjeioeodejpmhibdbg) 安装。本地运行组件就绪后自动连接 |
| **TinyFish** | 使用 API Key 进行云端检索，无需开启本地浏览器 | 在 **设置 → Agent for Research → 联网检索** 中配置 |

<details>
<summary><b>渠道切换、自动回退与全文来源核验</b></summary>

<br />

- 在「联网检索」设置中关闭「启用 TinyFish」，即可只用已连接的浏览器，已保存的密钥会保留。保存或测试密钥不会自动重新开启服务。开关对新问题生效。
- 若 TinyFish 暂不可用且本地浏览器已连接，检索可在独立的 Bing 标签页中继续进行。
- 仅凭摘要或预览无法确认能否阅读全文。全文访问取决于登录状态、机构订阅和出版方提供的内容。阅读器支持检索表单、出版社的 HTML 与 PDF 链接、文献记录页的 DOI 和 PDF 下载菜单。遇到 DOI 直接跳转 PDF 时，阅读器会核验标题。研究日志会记录实际打开过的来源。详见[浏览器检索指南](docs/browser-search.md)。

</details>

### AI 客户端、MCP 与 CLI

在 Zotero 的「模型服务 → 客户端直连」中，可以连接 **Codex**、**Claude Code**、**Antigravity** 或 **DeepSeek Harness**，安装缺少的 CLI，并分别设置工具权限。客户端自行管理登录状态和对话上下文，也可以使用自带的联网工具。若要从客户端自己的聊天窗口检索已授权的文献库，需单独配置 **MCP 服务器**。`agent-for-research` CLI 也提供相同的 6 个只读文献工具。详见[客户端、MCP 与 CLI 配置指南](docs/MCP_AND_CLI.md)。

### 界面语言

在「设置 → Agent for Research → 界面设置」中选择「跟随 Zotero」「简体中文」或「English」，重启 Zotero 后生效。切换语言只影响界面控件与状态标签，提问、引文、论文正文和模型回答都保留原文。

---

## 文档导航

| 用户指南 | 工程与平台构建 |
| :--- | :--- |
| [模型与服务商配置](docs/MODEL_SETUP.md) | [架构与开发指南](docs/DEVELOPMENT.md) |
| [客户端、MCP 与 CLI 配置](docs/MCP_AND_CLI.md) | [macOS 运行组件说明](docs/MACOS.md) |
| [浏览器联网检索指南](docs/browser-search.md) | [Windows 构建与运行组件](docs/WINDOWS_BUILD.md) |
| [数据流向与隐私说明](docs/PRIVACY.md) | [GitHub 发布流程](docs/GITHUB_RELEASE.md) |
| [备份与迁移](docs/BACKUP.md) | [旧版 OCR 索引空间回收](docs/OCR_INDEX_RECOVERY.md#中文说明) |

---

## 开源许可

项目源代码基于 [MIT 许可证](LICENSE) 开源。随附的第三方依赖与模型各自保留原有许可证，详见 [Windows 依赖声明](docs/THIRD_PARTY.json)和 [macOS 依赖声明](docs/THIRD_PARTY_MACOS.json)。
