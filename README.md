# Agent for Research

Read and compare papers in Zotero, ask questions about selected passages and screenshots, and follow citations back to the PDF page. Agent for Research combines a Zotero sidebar with local PDF parsing, OCR, keyword search and optional vector search. It can also search the public web or use a browser connected to an institutional subscription.

**[Download the Zotero plugin (.xpi)](https://github.com/ZakeryZhu/Agent-for-Research/releases/download/v0.3.68/zotero-research-agent-0.3.53.xpi)** · [Release notes and checksums](https://github.com/ZakeryZhu/Agent-for-Research/releases/tag/v0.3.68)

[![Agent for Research explaining Attention Is All You Need alongside the PDF in Zotero](assets/screenshots/paper-reading-en.png)](https://raw.githubusercontent.com/ZakeryZhu/Agent-for-Research/main/assets/screenshots/paper-reading-en.png)

*Explaining Attention Is All You Need alongside the PDF in Zotero. Click the image to view it at full resolution.*

## Install

1. Download the XPI above. In Zotero, open **Tools → Plugins**, click the gear, choose **Install Plugin From File…**, and select the downloaded XPI. Enable the plugin if Zotero prompts.
2. Keep Zotero open while it downloads and verifies the matching runtime. Allow about 2 GB for setup, plus space for OCR resources and your index. Once the runtime is connected, you can chat while optional OCR components install.
3. Under **Settings → Agent for Research → Model services**, add a provider, enter its API key and choose **Add and test selected models**. You can also sign in to a supported local client. Choose a model or client in the chat box, open a PDF and ask a question.

| Platform | Requirements |
| --- | --- |
| macOS | Apple Silicon, macOS 15 or later, native arm64 Zotero 10.0.x |
| Windows | x64 Windows, 64-bit Zotero 10.0.x and the Windows PowerShell and .NET Framework 4.8 or later |

Release **0.3.68** pairs Zotero plugin **0.3.53** with runtime **0.3.68** and supports browser extension **0.2.11** from the [Chrome Web Store](https://chromewebstore.google.com/detail/kicpmaiahhhhnebkneanhnfhfagnbgil) and [Microsoft Edge Add-ons](https://microsoftedge.microsoft.com/addons/detail/ljjlhhokbinopdkjeioeodejpmhibdbg). The browser extension is optional.

**Upgrading** — Install the XPI over the existing plugin to keep your settings, conversations and indexes. Plugin 0.3.46 and earlier need this manual step once. Later versions follow Zotero's automatic update preference. If you are upgrading from runtime 0.3.60 or earlier, let the download finish, complete your tasks, restart the computer once and reopen Zotero. Newer runtimes wait for active tasks to finish before switching. On macOS the native runtime is not notarized by Apple. [Apple's instructions](https://support.apple.com/en-us/102445)

**升级说明** — 下载上方 XPI，在 Zotero 的「工具 → 插件」中选择从文件安装，直接覆盖即可保留原有配置、对话和索引。插件 0.3.46 及更早版本需要手动安装一次，后续更新遵循 Zotero 的自动更新设置。如果原本使用运行组件 0.3.60 或更早版本，请等新版下载完成并结束当前任务后重启一次电脑，再打开 Zotero。

**Large OCR index from an earlier release?** Since 0.3.65, OCR saves each page and publishes one enhanced index at completion. The plugin shows live progress for the current PDF and lets you retry incomplete pages. Upgrading leaves your old data intact. [Inspect and recover disk space offline](docs/OCR_INDEX_RECOVERY.md) · [旧版 OCR 索引空间回收指南](docs/OCR_INDEX_RECOVERY.md#中文说明)

## Interface language

Settings and chat controls support English and Simplified Chinese. In Zotero Settings → Agent for Research, choose **Follow Zotero**, **简体中文**, or **English**, then restart Zotero. Language changes affect controls and status labels; they do not translate or rewrite your messages, selected quotations, document text, or model answers. The same plugin and language resources run on Windows and Apple Silicon Mac.

## Reading and indexing

- Ask about the current PDF, a selected passage, a collection, or several papers. Click an in-text citation to open the underlying page. The screenshot tool recognizes a selected region locally and lets you review the extracted text before sending it.
- Opening the plugin does not grant document-processing permission or start OCR. After permission is granted, local PDF text layers are extracted and checked first. Usable text immediately enters chunking and keyword indexing; vector indexing can run independently. Missing local files are skipped.
- In **Document processing**, configure reranking, document embeddings, and OCR in that order. Embeddings and OCR have separate Start/Pause buttons. Choose **Local RapidOCR** or **Cloud MinerU**; first use of each OCR mode requires an explicit confirmation covering all collections. Saving a MinerU key or changing the selected mode does not start OCR. OCR is initially paused, including after upgrading to this workflow.
- Only pages needing recognition or table interpretation enter the optional OCR queue. Cloud mode uploads those pages to MinerU and requires the user's own MinerU API key. A stalled or failed OCR job does not stop usable text from other pages or papers being indexed. Native prose and historical citation editions are retained when enhancements are published.
- On restart, processing resumes from the last committed page or vector batch. An unfinished page or batch can run again. Existing manual pause settings are respected.

Text-layer extraction and Local RapidOCR run on the computer. Cloud OCR sends the selected PDF pages to MinerU only after the user starts it. Chat providers receive questions, conversation context and the excerpts used for a task. A configured embedding provider receives the text it embeds. Credentials are stored in the OS credential store when persistent storage is selected. [Data and privacy](docs/PRIVACY.md)

## Optional online search

In API chats, click the **globe** next to the screenshot button to allow web search when needed. A gray background means it is on. Each chat remembers its own setting. New chats start with web search off. If no search service is available, the dimmed globe opens **Web search** settings.

使用 API 模型时，点击截图按钮旁的**地球图标**，即可允许 Agent 按需联网。浅灰底表示已开启。每个会话单独记住选择，新聊天默认关闭。没有可用渠道时，点击变淡的地球图标可直接打开「联网检索」设置。

**Web search** offers two independent options. The **browser extension** searches the public web and specified websites in Chrome or Edge, including signed-in library and publisher sites. **TinyFish** offers cloud search with an API key, without a local browser. Configure either one. In **Settings → Web search**, turn off **Enable TinyFish** to use only the connected browser; the saved key is retained. Saving or testing a key does not re-enable the service. The switch applies to new questions.

中文：联网检索只需配置一种方式。**浏览器插件**支持公开网络及指定网站检索，也可使用已有登录和机构权限；**TinyFish** 使用 Key 进行云端检索，无需连接浏览器。在「联网检索」关闭 TinyFish 即可只使用已连接的浏览器，已保存的 Key 会保留；保存或测试 Key 不会自动重新启用。开关对新问题生效。

If TinyFish search is unavailable, an already connected browser can continue the search in a dedicated Bing tab. If only source fetching fails, the search results are retained and selected sources are opened in the browser. The same failed service is not retried for every query or source within that task. Browser results remain candidates until their original content has actually been read.

**Store installation / 商店安装：** [Chrome Web Store / Chrome 商店](https://chromewebstore.google.com/detail/kicpmaiahhhhnebkneanhnfhfagnbgil) · [Microsoft Edge Add-ons / Edge 商店](https://microsoftedge.microsoft.com/addons/detail/ljjlhhokbinopdkjeioeodejpmhibdbg)

Open **Settings → Agent for Research → Web search**, choose **Chrome** or **Edge** and install the extension. Version 0.2.11 connects automatically when the local runtime is available. Accept any new permissions requested by the browser during installation or update. If you previously paused the connection, resume it in the extension.

在 Zotero **设置 → Agent for Research → 联网检索** 中，点击 **Chrome** 或 **Edge** 即可从商店安装。扩展 0.2.11 在本地组件可用后自动连接。安装或更新时，请确认浏览器提示的权限。如果之前手动暂停了连接，请在扩展中恢复。

Store-installed extensions receive browser-extension updates through their store. Zotero XPI and local runtime updates are distributed separately. See the [browser search guide](docs/browser-search.md).

通过商店安装的扩展由商店更新；Zotero 插件与本地运行组件单独更新。

Access depends on your browser session, institutional subscription and the information each site exposes. A result may provide a bibliographic record or abstract only. The research log shows which sources were opened. [Browser search guide](docs/browser-search.md)

The reader supports native search forms, JavaScript forms and labelled search controls without a form element. It follows observed library and publisher HTML/PDF links, DOI values displayed on identified article records, and links behind a PDF reader's download menu. DOI redirects directly to PDFs are read through the PDF transport and checked against the article title, including its original-language title when provided. Abstracts, subscription previews and verification pages do not count as full-text evidence. If a candidate is inaccessible, the Agent can continue to other results or later result pages. Complete any website login or verification in the browser when requested.

## Troubleshooting and development

You can use **Codex, Claude Code, Antigravity or DeepSeek Harness** directly in Zotero chat. Under **Model services → Direct client connection**, you can install a missing CLI and set tool permissions for each client. The local client handles sign-in, model usage and conversation context. To query authorized literature from the client's own chat window, configure the read-only MCP server separately. The `agent-for-research` CLI provides the same six tools. See [client, MCP and CLI setup](docs/MCP_AND_CLI.md).

If the first download fails, check access to GitHub Releases and available disk space, then use **Retry connection**. Asking another question can incur provider charges. Cache figures in the research log use the provider's reported input-token usage.

[Model setup](docs/MODEL_SETUP.md) · [Backup and migration](docs/BACKUP.md) · [Mac runtime](docs/MACOS.md) · [Windows runtime](docs/WINDOWS_BUILD.md) · [Development](docs/DEVELOPMENT.md) · [Release procedure](docs/GITHUB_RELEASE.md)

The project source is licensed under [MIT](LICENSE). Bundled dependencies and models retain their own licenses. [Windows dependency notices](docs/THIRD_PARTY.json) · [macOS dependency notices](docs/THIRD_PARTY_MACOS.json)
