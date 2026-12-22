<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./assets/label-dark.png" />
    <source media="(prefers-color-scheme: light)" srcset="./assets/label.png" />
    <img src="./assets/label.png" alt="Agent for Research" width="510" />
  </picture>
</p>

<p align="center">
  <b>English</b> &nbsp; · &nbsp; <a href="README.zh-CN.md"><b>简体中文</b></a>
</p>

<p align="center">
  <strong>Bring your AI agent into your Zotero library.</strong><br />
  Compare papers and click citations to check the PDF. Connect one of four agents or use your own API key.
</p>

<p align="center">
  <a href="#models-and-clients"><kbd>&nbsp;<img src="plugin/icons/clients/codex.svg" width="21" height="21" align="middle" alt="" />&nbsp;Codex&nbsp;</kbd></a>
  &nbsp;&nbsp;&nbsp; <a href="#models-and-clients"><kbd>&nbsp;<img src="plugin/icons/clients/deepseek.svg" width="21" height="21" align="middle" alt="" />&nbsp;DeepSeek&nbsp;Harness&nbsp;</kbd></a>
  &nbsp;&nbsp;&nbsp; <a href="#models-and-clients"><kbd>&nbsp;<img src="plugin/icons/clients/antigravity.svg" width="21" height="21" align="middle" alt="" />&nbsp;Antigravity&nbsp;</kbd></a>
  &nbsp;&nbsp;&nbsp; <a href="#models-and-clients"><kbd>&nbsp;<img src="plugin/icons/clients/claude.svg" width="21" height="21" align="middle" alt="" />&nbsp;Claude&nbsp;Code&nbsp;</kbd></a>
</p>

<p align="center">
  <sub><b>Zotero 8 · 9 · 10 · 11</b> &nbsp; · &nbsp; <a href="#how-much-input-does-a-follow-up-reuse"><b>90%+</b> input cache hits in one multi-turn demo</a></sub>
</p>

<p align="center">
  <a href="https://github.com/ZakeryZhu/Agent-for-Research/releases/latest"><img src="https://img.shields.io/github/v/release/ZakeryZhu/Agent-for-Research?style=flat-square&label=Release&color=1f6feb" width="106" height="20" alt="Latest Release" /></a>
  <a href="#quick-install"><img src="https://img.shields.io/badge/OS-Windows%20%7C%20macOS%20%7C%20Linux-4b5563?style=flat-square" width="193" height="20" alt="Windows x64 | macOS arm64 | Linux x86-64" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0969da?style=flat-square" width="82" height="20" alt="License: MIT" /></a>
</p>

<p align="center">
  <a href="https://github.com/ZakeryZhu/Agent-for-Research/releases/download/v0.3.73/zotero-research-agent-0.3.56.xpi"><b>Download&nbsp;.xpi</b></a> ·
  <a href="#quick-install">Install</a> ·
  <a href="#examples">Examples</a> ·
  <a href="#features">Features</a> ·
  <a href="#how-evidence-flows">Privacy</a> ·
  <a href="#documentation--guides">Docs</a>
</p>

<p align="center">
  <a href="assets/screenshots/paper-reading-en.png?raw=1">
    <img src="assets/screenshots/paper-reading-en.png" alt="Zotero showing the Transformer diagram, a question about Figure 1, research progress, the start of the answer, and token and cache usage" width="960" />
  </a>
  <br />
  <sub><i>Ask about <a href="https://arxiv.org/abs/1706.03762">Figure 1</a> and follow the agent’s research steps as it explains the Transformer in Zotero.</i></sub>
</p>

https://github.com/user-attachments/assets/580008d9-0f00-43be-ad22-d19db3bd317b

**Video guide** &nbsp; 0:03 Connect · 0:20 Read a paper · 0:46 Check a citation · 0:54 Compare · 1:21 OCR · 1:34 Search Web of Science

<a name="install"></a>

## Quick Install

**Zotero 8, 9, 10 and 11.** Available on Windows x64 and Apple silicon Macs running macOS 15 or later, with experimental support for Linux x86-64.

1. **Install the plugin.** [Download the Zotero plugin (.xpi)](https://github.com/ZakeryZhu/Agent-for-Research/releases/download/v0.3.73/zotero-research-agent-0.3.56.xpi). In Zotero, open **Tools → Plugins**, click the gear, choose **Install Plugin From File…**, and select the `.xpi` file.
2. **Wait for the local runtime.** Keep Zotero open while the plugin downloads and verifies the runtime. Allow about 2 GB for setup, plus space for indexes and OCR resources. Continue when you see **Local runtime connected**.
3. **Choose a connection.** Open **Settings → Agent for Research → Model services** and follow one of the paths below. Back in chat, choose your client or model next to the Send button.

| If you have | What to do in Model services |
| --- | --- |
| A client account | Expand a client under **Direct client connection**, sign in, then click **Save and connect**. If the command-line tool is missing, click **Install CLI**. |
| An API key | Under **API connections**, choose a provider, enter your key and click **Fetch models**. Select a model that supports tool calls and streaming. Click **Add and test selected models**. The test makes a small billable request. |

<a name="read-a-paper"></a>

**Ask your first question.** Open a PDF with selectable text, click **Agent for Research** on the Zotero toolbar and grant document access when prompted. Check that the folder menu at the bottom left shows **Current document**.

> What evidence supports the authors’ main conclusion? Find one key result and one limitation the authors acknowledge. Cite the passage for each.

Hover over a citation to see the paper, excerpt and page. Click a local PDF citation to open that page. For evidence spanning two pages, the plugin uses the surrounding text to locate the passage. **PDF file page** counts from the first page of the file. **Printed page** is the number on the page itself, when available.

<details>
<summary><b>System requirements, version numbers and upgrades</b></summary>

- **Windows** requires x64 Windows, 64-bit Zotero 8–11, Windows PowerShell and .NET Framework 4.8 or later.
- **macOS** requires Apple silicon, macOS 15 or later and native arm64 Zotero 8–11. The local runtime has not been notarized by Apple. If macOS blocks it, see [Apple’s instructions](https://support.apple.com/en-us/102445).
- **Linux** support is experimental on x86-64 desktops. Testing covered Ubuntu 24.04 on WSL 2. Extraction uses `/usr/bin/tar`. Saving credentials requires an unlocked Secret Service collection.
- [Release v0.3.73](https://github.com/ZakeryZhu/Agent-for-Research/releases/tag/v0.3.73) pairs Zotero plugin **0.3.56** with local runtime **0.3.73**. The optional browser extension is **0.2.11**.
- Plugin `0.3.46` and earlier need one manual upgrade. Install the new `.xpi` over the existing plugin to keep your settings, chats and indexes. Later versions follow Zotero’s automatic update setting.
- When upgrading from runtime `0.3.60` or earlier, let the download and active tasks finish, restart the computer once and reopen Zotero. Later runtimes switch automatically when active tasks finish.
- Since `0.3.65`, OCR saves progress page by page and publishes one enhanced index on completion. Older data remains intact. See [Recover disk space from older OCR indexes](docs/OCR_INDEX_RECOVERY.md).

</details>

<a name="core-workflows"></a>

## Examples

<a name="compare-papers"></a>

### Compare papers across collections

Open the folder menu at the bottom left of chat and click **Choose papers…**. Under **All documents**, expand two collections and check a paper in each. Review the list under **Selected**, then click **Apply**. A paper filed in several collections counts once.

<p align="center">
  <a href="assets/screenshots/choose-papers-en.png?raw=1"><img src="assets/screenshots/choose-papers-en.png" width="960" alt="Two papers selected in Zotero, one on sparse attention and one on retrieval-augmented generation, from separate collections" /></a>
  <br />
  <sub>The Zotero paper picker with a sample library. Click to enlarge.</sub>
</p>

> For long-document question answering, which uses less GPU memory at similar accuracy, sparse attention or retrieval-augmented generation? Compare document lengths, hardware, accuracy and peak memory in the two papers. Flag any figures that cannot be compared directly.

To switch sets, click **Clear**. This removes the previous selection immediately. The picker stays open with your folders, search and scroll position intact. To return to the current PDF, clear the selection and go back to the reader.

### Follow a disagreement to a third paper

Select two papers. After the first reply, turn on web search with the globe in the same chat.

> **First question**  Where do these two studies disagree? Put the evidence side by side and cite the page for each claim.
>
> **Follow-up**  Search CNKI for papers on that disagreement. Which full text adds new evidence? Which findings could you check only against an abstract?

[Connect your browser in API mode](#web-search) to use your existing database access. If CNKI asks you to verify, complete the check in the original reader tab. To check a citation, ask “Did that claim come from the abstract, or can you point to a passage in the full text?”

### Find a paper on a specific site and check the full text

[Connect a browser in API mode](#web-search) and turn on the globe in chat. Give the agent a database, a paper identifier and a specific result to check.

> Find DOI `10.1038/s41586-021-03819-2` in Web of Science. Follow the record to the Nature article. Compare the median backbone errors for AlphaFold and the next best method in CASP14. Include units, 95% confidence intervals and the supporting passage.

| The answer in Zotero | The figures in the Nature article |
| :---: | :---: |
| [![The agent compares the median errors and confidence intervals](assets/screenshots/wos-answer-en.jpg)](assets/screenshots/wos-answer-en.jpg?raw=1) | [![The original paragraph reporting both medians and their confidence intervals](assets/screenshots/wos-source.jpg)](assets/screenshots/wos-source.jpg?raw=1) |

In this demo the agent followed the database record to the [Nature article](https://doi.org/10.1038/s41586-021-03819-2). You can check both medians and their intervals side by side. Access depends on your sign-in, institutional subscription and the publisher. If only the abstract is available, try asking “Which parts of my question still require the full text?”

<a name="import-a-skill"></a>

### Turn your review method into a skill

Enable **Literature review writing** under **Settings → Agent for Research → Skills** for the built-in workflow. You can also import a UTF-8 Markdown file such as `SKILL.md`. Try this [example review skill](docs/examples/review-disagreements-en.md).

> **Write a review around disagreements**
>
> - Organize the review by research question. Present evidence for and against each claim together.
> - When studies disagree, compare samples, materials, methods and measures.
> - Cite every central claim. Distinguish the authors’ conclusions from your own inferences.
> - End with questions these papers leave open.

Save the example file, click **Import skill**, review the text and confirm. Select your papers, type `/` in chat, choose the enabled skill and enter your research question.

> Where do these studies disagree about the effects of omitting information in translated subtitles? Discuss comprehension accuracy and reading load separately.

The skill applies to this question only. The importer reads Markdown text and does not run bundled scripts. The chosen model or client receives the skill instructions with your question. Check for secrets and private information before importing.

<a name="search-your-library"></a>

## Features

| Task | What you can do |
| --- | --- |
| Search your library | Limit a search to the current PDF, handpicked papers, a collection with or without subcollections, or all synced documents. |
| Read passages and figures | Ask about selected text or capture a PDF region. Check the text recognized on your computer before sending it with the page reference. |
| Compare studies | Search by title, author, tag or year. Select papers across collections to compare methods, extract data or synthesize findings. |
| Check citations | Hover to read an excerpt and click to open the source page. Older citations keep the version of the text used in that answer. |
| Follow up and track usage | Continue a conversation, switch models and adjust reasoning effort where supported. Check token usage and cache hits when the service reports them. |
| Read scans | Choose local RapidOCR or cloud MinerU. Start, pause and resume OCR and embeddings independently. |
| Search online | Use Chrome or Edge with an existing sign-in, or TinyFish for the public web. Direct clients use their own web tools. |
| Reuse instructions | Enable the built-in review skill or import your own writing, extraction and verification guidelines from Markdown. |

<a name="ai-clients-mcp--cli"></a>

### Models and clients

- **Use a client from Zotero.** Connect Codex, Claude Code, Antigravity or DeepSeek Harness and keep the client’s default model if you prefer. The client manages sign-in and context. Charges depend on the account or API route you select. The same chat and paper selection can reuse a client session. Switching clients or sources starts a separate context.
- **Use an API key.** Connect a service compatible with Chat Completions or Responses. If the provider does not list models, enter the model ID manually. Switching models in chat uses the new connection and key on the next turn.
- **Search Zotero from an external client.** [Configure the MCP server](docs/MCP_AND_CLI.md#connect-clients) separately to query your authorized, indexed library from the client’s own chat window.

<details>
<summary><b>Six read-only tools and how permissions work</b></summary>

| MCP / CLI tool | What it returns |
| --- | --- |
| `library_status` | Coverage counts and unfinished indexing stages |
| `library_list` | Papers, Zotero identifiers and full-text availability, one page of results at a time |
| `library_search` | Local keyword hits that distinguish metadata matches from passages in the text |
| `document_read` | Indexed passages in order, with PDF file page numbers |
| `chunk_read` | A slice of a long passage so you can read the surrounding context |
| `citation_get` | Zotero metadata and source locations for a paper or passage |

These tools read existing data. They do not start OCR or call a model. The `agent-for-research` CLI exposes the same tools. See [command examples](docs/MCP_AND_CLI.md#unified-cli).

Clients also have their own tools. Under **Direct client connection**, set **Ask for approval**, **Approve for me** or **Full access** for each client. These options govern only the requests a client forwards to Zotero. The client and operating system can still require confirmation. [Tool permissions](docs/MCP_AND_CLI.md#tool-permissions)

</details>

<a name="optional-online-search"></a>

### How much input does a follow-up reuse?

[One multi-turn demo](https://github.com/ZakeryZhu/Agent-for-Research/blob/ae80f17823ff40a2a88fa249c9afe174044f2931/README.md#L250-L252) recorded a **90%+ input cache hit rate** for the tokens covered by the provider’s cache data. Check the usage indicator below the chat box for your own session. Results and costs vary with the model, conversation and pricing.

### Web Search

Keep the existing Chrome or Edge store extension 0.2.11. If a CNKI tab has been inactive for a while, return to it and check that search works before asking a question in Zotero.

Choose a service under **Settings → Agent for Research → Web search**. In an **API chat**, click the globe next to the input box. A gray background means search is on. Each chat remembers the setting. New chats start with search off. If no service is available, the globe opens settings.

| Service | When to use it | Setup |
| --- | --- | --- |
| [Chrome](https://chromewebstore.google.com/detail/kicpmaiahhhhnebkneanhnfhfagnbgil) or [Edge](https://microsoftedge.microsoft.com/addons/detail/ljjlhhokbinopdkjeioeodejpmhibdbg) | Search the web or a specific site such as CNKI or Web of Science with your browser sign-in. | Install the extension from the store and review the browser permissions. It connects when the local runtime is ready. |
| TinyFish | Search public pages without opening a local browser. | Enter a TinyFish API key and enable the service. |

For browser-only searches, turn off **Enable TinyFish**. Your key stays saved, and the change applies to new questions. If TinyFish is unavailable, a connected browser can continue the search in a separate Bing tab.

**Direct clients** use their own web tools. A client with public web search may have no access to your signed-in browser. Check its browser integration before relying on institutional access. [Browser search guide](docs/browser-search.md)

<a name="reading-and-indexing"></a>

<a name="read-scanned-pdfs"></a>

### Document Processing & OCR

Once you grant access, the plugin extracts readable PDF text and builds a keyword index on your computer. Open **Settings → Agent for Research → Document processing** for optional features.

- **Scanned pages and tables.** RapidOCR runs locally. Cloud MinerU receives pages that need recognition or table extraction. OCR starts paused. Each mode asks for confirmation on first use. Saving a key or switching modes leaves OCR paused until you start it.
- **Semantic search.** Embeddings can find passages that express a similar idea in different words. A reranker can reorder candidates during retrieval. Keyword search works without either service.
- **Resuming work.** After a restart, active jobs resume from the last saved page or embedding batch. Paused jobs stay paused. If recognition fails on one page, other readable pages remain searchable.

## How Evidence Flows

<p align="center">
  <a href="./assets/how-evidence-flows.png?raw=1">
    <img src="./assets/how-evidence-flows.png" alt="How local indexing, optional OCR, and web search provide evidence for answers in Zotero and connected clients" width="960" />
  </a>
  <br />
  <sub><a href="./assets/how-evidence-flows.png?raw=1">View full-size diagram</a></sub>
</p>

Document access covers all collections in your personal and group libraries. **You choose the search scope for each question separately.** The plugin skips attachments missing from your computer without downloading them.

| Step | Where the data goes |
| --- | --- |
| Local processing | PDF text extraction, keyword indexing and local OCR run on your computer. Pixels from a region you capture stay on the device. |
| Answering a question | The selected model or client receives your question, necessary conversation context, chosen skill and relevant excerpts. Tool results may also include figures from the PDF. |
| Optional cloud services | MinerU receives pages requiring recognition. Remote embedding and reranking services receive the text they process. |
| Browser extension | While connected, the local runtime receives titles, URLs and status for supported open tabs, including tabs unrelated to the task. Page contents are read on demand. |

[Data and privacy](docs/PRIVACY.md) · [Browser extension privacy](docs/BROWSER_PRIVACY.md)

<a name="troubleshooting-and-development"></a>

## FAQ

<details>
<summary><b>Do I need an API key if I already use an agent?</b></summary>

A direct connection uses the client’s sign-in and model settings. Your client plan determines what is available and whether charges apply. If you choose the API route, your provider bills that usage separately.

</details>

<details>
<summary><b>Why can I find a paper but not a passage from it?</b></summary>

Check whether the answer used a title, an abstract or the full text. For a local item, check that its PDF is available and that OCR has finished for scanned pages. Online access depends on sign-in, subscriptions and any verification the site requests. Ask for the exact passage and page, then open the PDF to check it.

</details>

<details>
<summary><b>Can I estimate savings from the cache hit rate?</b></summary>

Cache hits measure reused input. The bill also depends on separate prices and volumes for cached input, uncached input and output. [See what the demo measured](#how-much-input-does-a-follow-up-reuse).

</details>

## Documentation & Guides

<a name="interface-language"></a>

**Change the plugin language.** In **Settings → Agent for Research → Appearance**, choose **Follow Zotero**, **简体中文** or **English** and restart Zotero. Controls and status labels change language. Papers, quotations and past answers keep their original wording.

| User Guides | Engineering & Platform |
| :--- | :--- |
| [Model & Provider Setup](docs/MODEL_SETUP.md) | [Architecture & Development](docs/DEVELOPMENT.md) |
| [Client, MCP & CLI Setup](docs/MCP_AND_CLI.md) | [macOS Runtime Notes](docs/MACOS.md) |
| [Browser Search Guide](docs/browser-search.md) | [Windows Build & Runtime](docs/WINDOWS_BUILD.md) |
| [Data and Privacy](docs/PRIVACY.md) | [Release Procedure](docs/GITHUB_RELEASE.md) |
| [Backup & Migration](docs/BACKUP.md) | [OCR Index Space Recovery](docs/OCR_INDEX_RECOVERY.md) |

## License

The project source is licensed under the [MIT License](LICENSE). Bundled dependencies and models retain their own licenses. See [Windows dependency notices](docs/THIRD_PARTY.json) and [macOS dependency notices](docs/THIRD_PARTY_MACOS.json).

<p align="center">
  <a href="#quick-install">Back to installation</a> &nbsp; · &nbsp; <a href="README.zh-CN.md">简体中文</a>
</p>
