<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./assets/label-dark.png" />
    <source media="(prefers-color-scheme: light)" srcset="./assets/label.png" />
    <img src="./assets/label.png" alt="Agent for Research" width="512" />
  </picture>
</p>

<div align="center">

**An AI research agent built into Zotero.**

Read papers, search your library and the web, and follow citations back to their sources.

<p align="center">
  <a href="https://github.com/ZakeryZhu/Agent-for-Research/releases/latest"><img src="https://img.shields.io/github/v/release/ZakeryZhu/Agent-for-Research?style=flat-square&label=Release&color=1f6feb" width="106" height="20" alt="Latest Release" /></a>
  <a href="#quick-install"><img src="https://img.shields.io/badge/OS-macOS%20%7C%20Windows-4b5563?style=flat-square" width="138" height="20" alt="macOS (Apple Silicon) | Windows x64" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0969da?style=flat-square" width="82" height="20" alt="License: MIT" /></a>
</p>

[**Download (.xpi)**](https://github.com/ZakeryZhu/Agent-for-Research/releases/download/v0.3.69/zotero-research-agent-0.3.54.xpi) · [Install](#quick-install) · [Docs](#documentation--guides) · [简体中文](README.zh-CN.md)

</div>

<p align="center">
  <a href="assets/screenshots/paper-reading-en.png?raw=1">
    <img src="assets/screenshots/paper-reading-en.png" alt="Zotero showing the Transformer diagram, a question about Figure 1, research progress, the start of the answer, and token and cache usage" width="960" />
  </a>
  <br />
  <sub><i>Ask about <a href="https://arxiv.org/abs/1706.03762">Figure 1</a> and follow the agent’s research steps as it explains the Transformer in Zotero.</i></sub>
</p>

https://github.com/user-attachments/assets/04a612a5-34b5-4255-9aa9-6147da7c67c5

---

<table>
  <tr>
    <td width="50%" valign="top">
      <b>Read and compare papers</b><br />
      Ask about a passage, a figure, a PDF, or a collection. Click a citation to read the source passage on its original PDF page.
    </td>
    <td width="50%" valign="top">
      <b>Search the web and library portals</b><br />
      Use Chrome or Edge with your existing institutional access, or search the public web through TinyFish.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <b>Index your library locally</b><br />
      Search readable PDF text by keyword. Add vector search or OCR when you need it.
    </td>
    <td width="50%" valign="top">
      <b>Work with your preferred AI client</b><br />
      Connect a model or client inside Zotero. Use read-only MCP tools to search your library from an external client.
    </td>
  </tr>
</table>

---

## How Evidence Flows

<p align="center">
  <a href="./assets/how-evidence-flows.png?raw=1">
    <img src="./assets/how-evidence-flows.png" alt="How local indexing, optional OCR, and web search provide evidence for answers in Zotero and connected clients" width="960" />
  </a>
  <br />
  <sub><a href="./assets/how-evidence-flows.png?raw=1">View full-size diagram</a></sub>
</p>

PDF text extraction and RapidOCR run on your computer. If you start cloud OCR, MinerU receives only the pages that need recognition or table extraction. Remote embedding and reranking services receive the text they process.

Your chat model receives your question, relevant context, and excerpts from the paper. Tool results may also include figures from the PDF. If you select a screen region, text recognition runs locally. The model receives the text you review and its source information. See [Data and Privacy](docs/PRIVACY.md).

---

<a name="install"></a>

## Quick Install

1. **Install the plugin** — [**Download for Zotero (.xpi)**](https://github.com/ZakeryZhu/Agent-for-Research/releases/download/v0.3.69/zotero-research-agent-0.3.54.xpi). In Zotero, open **Tools → Plugins**, click the gear icon, choose **Install Plugin From File…**, and select the downloaded `.xpi`.
2. **Finish runtime setup** — Keep Zotero open while it downloads and verifies the matching local runtime (~2 GB for setup, plus space for optional OCR resources and indexes). Once the runtime connects, you can start chatting while optional OCR components finish installing.
3. **Connect a model or client** — Open **Settings → Agent for Research → Model services**. For API access, choose a provider, enter your API key, select a model, and click **Add and test selected models**. For a local client, sign in under **Direct client connection**. Choose your model or client in the chat box, open a PDF, and ask a question.

| Platform | System Requirements |
| :--- | :--- |
| **macOS** | Apple Silicon (`arm64`), macOS 15 or later, native `arm64` Zotero 10.0.x |
| **Windows** | `x64` Windows, 64-bit Zotero 10.0.x, Windows PowerShell & .NET Framework 4.8 or later |

<details>
<summary><b>Upgrading, version pairing, macOS Gatekeeper & legacy OCR space recovery</b></summary>

<br />

- **Version pairing** — Release **v0.3.69** pairs Zotero plugin **0.3.54** with runtime **0.3.69** and supports optional browser extension **0.2.11**. ([Release notes and checksums](https://github.com/ZakeryZhu/Agent-for-Research/releases/tag/v0.3.69))
- **Standard upgrade** — Install the new `.xpi` over your existing plugin to keep your settings, conversations, and indexes. Plugin version `0.3.46` and earlier require one manual upgrade. Later versions follow Zotero's automatic update setting.
- **Upgrading from runtime ≤ 0.3.60** — Let the download finish, complete active tasks, restart your computer once, and reopen Zotero. Newer runtimes wait for active tasks to finish before switching automatically.
- **macOS Gatekeeper** — The native macOS runtime is not notarized by Apple. See [Apple's instructions](https://support.apple.com/en-us/102445).
- **Large OCR index from releases before 0.3.65** — Since `0.3.65`, OCR saves per-page progress and publishes one enhanced index at completion while leaving older data intact. To reclaim disk space offline, see [OCR Index Space Recovery](docs/OCR_INDEX_RECOVERY.md).

</details>

---

## Core Workflows

<a name="reading-and-indexing"></a>

### Document Processing & OCR

Once you grant access, Agent for Research extracts readable PDF text locally and builds a keyword index even while OCR is pending. You can start or pause **embeddings** and **OCR** independently. Choose **Local RapidOCR** or **Cloud MinerU** and confirm before using each mode for the first time. **Reranking** runs as needed during retrieval.

<details>
<summary><b>Resume behavior, citation editions & local screenshot OCR</b></summary>

<br />

- **Pause and resume** — OCR starts paused on first install or when you first upgrade to this workflow. Saving a MinerU key or switching modes does not start OCR. After a restart, enabled tasks resume from the last saved page or vector batch. Tasks you paused stay paused.
- **Fault isolation & citation integrity** — Only pages needing text recognition or table extraction enter the OCR queue, and a stalled or failed OCR job never blocks usable text from other pages or papers. Native prose and historical citation editions are retained when OCR enhancements are published.
- **Screenshot region OCR** — The screenshot tool recognizes a selected region locally and lets you review the extracted text before sending it to chat.

</details>

<a name="optional-online-search"></a>

### Web Search

In API chats, click the **globe** next to the screenshot button to allow web search. A gray background means it is on. Each chat remembers its setting, and new chats start with web search off. If no service is available, the dimmed globe opens **Web search** settings. Choose either option below.

| Option | Scope & Access | Setup |
| :--- | :--- | :--- |
| **Browser Extension** *(v0.2.11)* | Public web and specified sites using your browser session and institutional subscriptions | Install from [Chrome Web Store](https://chromewebstore.google.com/detail/kicpmaiahhhhnebkneanhnfhfagnbgil) or [Microsoft Edge Add-ons](https://microsoftedge.microsoft.com/addons/detail/ljjlhhokbinopdkjeioeodejpmhibdbg). It connects automatically when the local runtime is active. |
| **TinyFish** | Cloud web search with an API key, without a local browser | Configure under **Settings → Agent for Research → Web search** |

<details>
<summary><b>Channel switching, fallback & source verification</b></summary>

<br />

- To use only your connected browser, turn off **Enable TinyFish** in **Web search** settings. Your saved key stays in place. Saving or testing the key does not turn TinyFish back on. Changes apply to new questions.
- If TinyFish is unavailable while a browser is already connected, search can continue in a dedicated Bing tab.
- An abstract or preview alone does not establish full-text access. Access depends on your login, institutional subscription, and the publisher. The reader follows search forms, HTML and PDF links, DOIs, and PDF download menus. It checks the title on direct DOI-to-PDF redirects. The research log shows which sources were opened. See the [Browser Search Guide](docs/browser-search.md).

</details>

### AI Clients, MCP & CLI

In Zotero, connect **Codex**, **Claude Code**, **Antigravity**, or **DeepSeek Harness** under *Model services → Direct client connection*, where you can also install a missing CLI and set per-client tool permissions. Each client handles its own sign-in and conversation context, and can use its own web tools. To query your library from the client's own chat window, configure the MCP server separately. The same six read-only literature tools are available through the `agent-for-research` CLI. See [Client, MCP & CLI Setup](docs/MCP_AND_CLI.md).

### Interface Language

Under **Settings → Agent for Research → Appearance**, choose **Follow Zotero**, **简体中文**, or **English**, then restart Zotero. This changes interface controls and status labels. Messages, quotations, document text, and model answers stay in their original language.

---

<a name="troubleshooting-and-development"></a>

## Documentation & Guides

| User Guides | Engineering & Platform |
| :--- | :--- |
| [Model & Provider Setup](docs/MODEL_SETUP.md) | [Architecture & Development](docs/DEVELOPMENT.md) |
| [Client, MCP & CLI Setup](docs/MCP_AND_CLI.md) | [macOS Runtime Notes](docs/MACOS.md) |
| [Browser Search Guide](docs/browser-search.md) | [Windows Build & Runtime](docs/WINDOWS_BUILD.md) |
| [Data and Privacy](docs/PRIVACY.md) | [Release Procedure](docs/GITHUB_RELEASE.md) |
| [Backup & Migration](docs/BACKUP.md) | [OCR Index Space Recovery](docs/OCR_INDEX_RECOVERY.md) |

---

## License

The project source is licensed under the [MIT License](LICENSE). Bundled dependencies and models retain their own licenses — see [Windows dependency notices](docs/THIRD_PARTY.json) and [macOS dependency notices](docs/THIRD_PARTY_MACOS.json).
