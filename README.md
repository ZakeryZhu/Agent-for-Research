# Agent for Research

Read and compare papers in Zotero, ask questions about selected passages and screenshots, and follow citations back to the PDF page. Agent for Research combines a Zotero sidebar with local PDF parsing, OCR, keyword search and optional vector search. It can also search the public web or use a browser connected to an institutional subscription.

**[Download the Zotero plugin (.xpi)](https://github.com/ZakeryZhu/Agent-for-Research/releases/download/v0.3.60/zotero-research-agent-0.3.46.xpi)** · [Release notes and checksums](https://github.com/ZakeryZhu/Agent-for-Research/releases/tag/v0.3.60)

[![Agent for Research explaining Attention Is All You Need alongside the PDF in Zotero](assets/screenshots/paper-reading-en.png)](https://raw.githubusercontent.com/ZakeryZhu/Agent-for-Research/main/assets/screenshots/paper-reading-en.png)

*Explaining Attention Is All You Need alongside the PDF in Zotero. Click the image to view it at full resolution.*

## Install

1. Download the XPI above. In Zotero, open **Tools → Plugins**, click the gear, choose **Install Plugin From File…**, and select the downloaded XPI. Enable the plugin if Zotero prompts.
2. Leave Zotero open while the plugin downloads, verifies and starts the runtime for your computer. Open **Zotero Settings → Agent for Research** to see progress. The base download is about **212–222 MiB**. Once it starts, you can configure your model and chat while the optional local OCR libraries install in the background (about **238 MiB on Mac** or **243 MiB on Windows**). Allow about 2 GB for initial setup, plus space for OCR model resources and your index. Installing OCR components does not authorize document OCR.
3. In the plugin settings, add a model provider and your API key. Under chat models, search by model name or fetch the provider's list, select a default, then save and test the connection. Open a PDF, click **Agent for Research**, and ask a question.

| Platform | Requirements |
| --- | --- |
| macOS | Apple Silicon, macOS 15 or later, native arm64 Zotero 10.0.x |
| Windows | x64 Windows, 64-bit Zotero 10.0.x and the Windows PowerShell and .NET Framework 4.8 or later |

The plugin reuses a compatible running service or an existing verified 0.3.60 installation. On a new computer it installs the runtime in the current user's data directory. Downloads survive quitting Zotero. If the server accepts range requests, the next launch continues at the saved byte. The plugin verifies the entire archive before installing it. The settings page offers **Retry connection** after a network or startup failure. If an older running service is reported as incompatible, finish its active tasks, stop that service and retry.

Release 0.3.60 contains Zotero plugin **0.3.46**, runtime **0.3.60**, and optional browser extension **0.2.7**. To upgrade, install the new XPI over the existing plugin. The same data directory, provider credentials, conversations and indexes are used. On macOS the native runtime currently has no Apple Developer ID notarization. macOS may show its usual first-open prompt. [Apple's instructions](https://support.apple.com/en-us/102445)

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

**Public web search** uses a TinyFish API key configured under online literature search. **Targeted browser search** uses an optional extension with Chrome or Edge and can use the browser's signed-in session for a requested library or publisher website, including Web of Science, CNKI and the HUST library portal.

1. In the plugin's browser-search settings, use the button that prepares and opens the extension folder. Its stable location is `~/Agent for Research/browser-extension` (inside your visible user folder on Windows or Mac). Keep that folder in place.
2. In Chrome or Edge, open **Extensions → Manage extensions**, turn on **Developer mode**, then click **Load unpacked**. Select the **folder opened by the preparation button**, which directly contains `manifest.json`. The plugin also displays its full path.
3. Open the installed extension, authorize the connection, and refresh browser status in Zotero. Enable **online search** in the chat and name the site you want to search.

Access depends on your browser session, institutional subscription and the information each site exposes. A result may provide a bibliographic record or abstract only. The research log shows which sources were opened. [Browser search guide](docs/browser-search.md)

The reader supports native search forms, JavaScript forms and labelled search controls without a form element. It follows observed library and publisher HTML/PDF links, DOI values displayed on identified article records, and links behind a PDF reader's download menu. DOI redirects directly to PDFs are read through the PDF transport and checked against the article title, including its original-language title when provided. Abstracts, subscription previews and verification pages do not count as full-text evidence. If a candidate is inaccessible, the Agent can continue to other results or later result pages. Complete any website login or verification in the browser when requested.

## Troubleshooting and development

The current source supports selecting **Codex, Claude Code or Antigravity inside
Zotero chat**, as well as connecting those clients directly to its read-only MCP
literature tools. Configure **External clients** in plugin settings, check the
connection, then select the client in the chat model menu. The official local
client handles sign-in, model usage and conversation context. A unified
`agent-for-research` CLI exposes the same literature tools. Both the plugin and
backend need this update; it is not included in the 0.3.60 download above.
See [client, MCP and CLI setup](docs/MCP_AND_CLI.md).

If the first download fails, check access to GitHub Releases and available disk space, then use **Retry connection**. Settings shows the runtime and data locations for the current computer. Asking another question can incur provider charges. Cache figures in the research log use the provider's reported input-token usage.

[Model setup](docs/MODEL_SETUP.md) · [Backup and migration](docs/BACKUP.md) · [Mac runtime](docs/MACOS.md) · [Windows runtime](docs/WINDOWS_BUILD.md) · [Development](docs/DEVELOPMENT.md) · [Release procedure](docs/GITHUB_RELEASE.md)

The project source is licensed under [MIT](LICENSE). Bundled dependencies and models retain their own licenses. [Windows dependency notices](docs/THIRD_PARTY.json) · [macOS dependency notices](docs/THIRD_PARTY_MACOS.json)
