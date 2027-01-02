<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./assets/label-dark.png" />
    <source media="(prefers-color-scheme: light)" srcset="./assets/label.png" />
    <img src="./assets/label.png" alt="Agent for Research" width="410" />
  </picture>
</p>

<p align="center">
  <b>An open-source AI research assistant integrated into Zotero</b><br />
  Find papers in your library and online, explore findings and check sources.
</p>

<p align="center">
  <a href="https://github.com/ZakeryZhu/Agent-for-Research/releases/latest"><img src="https://img.shields.io/github/v/release/ZakeryZhu/Agent-for-Research?style=flat-square&amp;label=Release&amp;color=1f6feb" width="88" height="17" alt="Latest release" /></a>
  <a href="https://chromewebstore.google.com/detail/kicpmaiahhhhnebkneanhnfhfagnbgil" title="Install the extension from the Chrome Web Store"><img src="https://img.shields.io/badge/Chrome-Install-1967d2?style=flat-square" width="81" height="17" alt="Install the extension from the Chrome Web Store" /></a>
  <a href="https://microsoftedge.microsoft.com/addons/detail/ljjlhhokbinopdkjeioeodejpmhibdbg" title="Install the extension from Microsoft Edge Add-ons"><img src="https://img.shields.io/badge/Edge-Install-087c8b?style=flat-square" width="67" height="17" alt="Install the extension from Microsoft Edge Add-ons" /></a>
  <br />
  <a href="https://zotero-chinese.com/plugins/ZakeryZhu/Agent-for-Research" title="Listed in Zotero Chinese"><img src="https://zotero-chinese.com/badges/listed.svg" width="117" height="17" alt="Listed in Zotero Chinese" /></a>
  <a href="https://github.com/0xsline/awesome-deepseek-harness#ide--clients" title="Mentioned in Awesome DeepSeek Harness"><img src="https://awesome.re/mentioned-badge-flat.svg" width="94" height="17" alt="Mentioned in Awesome DeepSeek Harness" /></a>
  <a href="https://mcpservers.org/servers/github-com-zakeryzhu-agent-for-research-blob-main-docs-mcpandcli-md" title="Listed on mcpservers.org"><img src="https://mcpservers.org/badge.svg" width="139" height="17" alt="Listed on mcpservers.org" /></a>
  <br />
  <a href="#quick-install"><img src="https://img.shields.io/badge/Zotero-8%20%7C%209%20%7C%2010%20%7C%2011-cc2936?style=flat-square" width="117" height="17" alt="Zotero 8 | 9 | 10 | 11" /></a>
  <a href="#quick-install"><img src="https://img.shields.io/badge/OS-macOS%20%7C%20Windows-4b5563?style=flat-square" width="116" height="17" alt="macOS (Apple Silicon) | Windows x64" /></a>
  <a href="https://github.com/ZakeryZhu/Agent-for-Research/actions/workflows/quality.yml"><img src="https://img.shields.io/github/actions/workflow/status/ZakeryZhu/Agent-for-Research/quality.yml?branch=main&amp;style=flat-square&amp;label=CI" width="63" height="17" alt="CI status on main" /></a>
  <a href="https://github.com/ZakeryZhu/Agent-for-Research/stargazers"><img src="https://img.shields.io/github/stars/ZakeryZhu/Agent-for-Research?style=flat-square&amp;label=Stars&amp;color=996515" width="53" height="17" alt="GitHub Stars" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0969da?style=flat-square" width="69" height="17" alt="MIT license" /></a>
</p>

<p align="center">
  <a href="https://github.com/ZakeryZhu/Agent-for-Research/releases/download/v0.3.129/zotero-research-agent-0.3.58.xpi"><b>Download Zotero plugin (.xpi)</b></a> ·
  <a href="#quick-install">Install</a> ·
  <a href="#features">Features</a> ·
  <a href="#how-evidence-flows">Evidence</a> ·
  <a href="#documentation--guides">Docs</a>
  <br />
  <sub>In Zotero, open Tools → Plugins, click the gear, choose Install Plugin From File and select the .xpi file.</sub>
</p>

<p align="center">
  <a href="assets/screenshots/paper-reading-en.png?raw=1">
    <img src="assets/screenshots/paper-reading-en.png" width="960" alt="The Transformer diagram in Zotero alongside a question, research progress, the answer and a token usage breakdown" />
  </a>
  <br />
  <sub>Read the answer alongside the architecture diagram in <a href="https://arxiv.org/abs/1706.03762">Attention Is All You Need</a>.</sub>
</p>

https://github.com/user-attachments/assets/806bd78d-a757-4164-892a-2ac3a67f24f7

<p align="center">
  <b>English</b> &nbsp;·&nbsp; <a href="README.zh-CN.md"><b>简体中文</b></a>
</p>

## What's new in 0.3.58

- **Branch a chat from a reply.** Use the branch icon to start a new conversation with the history through that reply. Later messages stay in the original. This works with API models and local clients.
- **Review Codex requests in Zotero.** Follow progress, answer questions, approve or decline requests, and stop a task from the chat. The connection uses Codex Desktop. Browser tools still depend on your client setup and website access.
- **Connect local clients.** WorkBuddy joins Codex, Claude Code, Antigravity and DeepSeek Harness. Each client has its own permission choices. The plugin retries the local runtime connection after restart.
- **Find papers and check sources.** OpenAlex tools can search for papers and read available full text. Citation links and DOI handling have been improved. A search result alone does not establish full-text access.
- **Customize the chat.** Choose from 12 backgrounds, including the default plain white. The send button stays on the right in narrow sidebars. The five settings tabs have icons that hide when space is tight. Model setup now tests and saves a model when you select **Add**.

## Features

<table>
  <tr>
    <td><a href="#read-a-paper">Read a paper</a></td>
    <td>Ask about a passage or figure and follow a citation back to the PDF page.</td>
  </tr>
  <tr>
    <td><a href="#search-your-library">Search your library</a></td>
    <td>Search your synced Zotero library or a collection for papers, passages and page numbers.</td>
  </tr>
  <tr>
    <td><a href="#web-search">Web search</a></td>
    <td>In API mode, use the Chrome or Edge extension to search databases you’re signed in to, including Web of Science and CNKI, or search the public web with TinyFish.</td>
  </tr>
  <tr>
    <td><a href="#compare-papers">Read multiple papers</a></td>
    <td>Select papers across collections, identify common themes and compare methods and findings.</td>
  </tr>
  <tr>
    <td><a href="#read-scanned-pdfs">Read scanned PDFs</a></td>
    <td>Use local RapidOCR or cloud MinerU to make scanned pages searchable and citable.</td>
  </tr>
  <tr>
    <td><a href="#import-a-skill">Import a skill</a></td>
    <td>Import a <code>SKILL.md</code> or another Markdown file, then type <code>/</code> in chat to select it.</td>
  </tr>
</table>

<a name="install"></a>

## Quick Install

| System | Requirements |
| --- | --- |
| Windows x64 | 64-bit Zotero 8–11, Windows PowerShell and .NET Framework 4.8 or later |
| macOS 15 or later | Apple Silicon and native `arm64` Zotero 8–11 |

1. [**Download the Zotero plugin (.xpi)**](https://github.com/ZakeryZhu/Agent-for-Research/releases/download/v0.3.129/zotero-research-agent-0.3.58.xpi). Open **Tools → Plugins** in Zotero, click the gear and choose **Install Plugin From File…**. Select the downloaded file.
2. **Leave Zotero open** while the plugin downloads and verifies the local runtime. Allow about 2 GB for setup, plus space for OCR resources and indexes. You can start a chat as soon as the runtime connects.
3. Open **Settings → Agent for Research → Model services** and choose one connection.

| Connection | Setup |
| --- | --- |
| **Local clients** | Expand Codex, Claude Code, Antigravity, WorkBuddy or DeepSeek Harness. Follow the installation instructions on the client card. Sign in if prompted, then click **Save**. You can set tool permissions separately for each client. |
| **Model API** | Select a provider, enter your API key, click **Fetch models**, then click **Add** beside a model. The test sends a short request that your provider may bill. |

Choose the connected client or model in chat. Open a local PDF, grant document access when prompted and set the scope to the current PDF. Start with a question you can check against the paper.

> What is the main claim? Find the experiment that most directly supports it, describe the test conditions and cite the original passage.

[Model setup](docs/MODEL_SETUP.md) · [Client sign-in and permissions](docs/MCP_AND_CLI.md) · [Release notes and checksums](https://github.com/ZakeryZhu/Agent-for-Research/releases/tag/v0.3.129)

<details>
<summary><b>Version numbers, upgrades and first launch on macOS</b></summary>

1. **Versions** — Release **v0.3.129** pairs Zotero plugin **0.3.58** with local runtime **0.3.129**. The optional browser extension is **0.2.11**.
2. **Upgrading** — Install a newer `.xpi` over your existing copy to keep settings, conversations and indexes. Plugin versions `0.3.46` and earlier need one manual upgrade. Later versions follow Zotero's automatic update setting. Browser extensions update through their respective stores.
3. **Upgrading from runtime 0.3.60 or earlier** — Wait for the download and active tasks to finish. Restart your computer once and reopen Zotero. Newer runtimes switch automatically once active tasks finish.
4. **If macOS blocks the runtime** — Apple has not notarized the native component. Check the download source and see [Apple's instructions](https://support.apple.com/en-us/102445).
5. **Older OCR indexes** — Since `0.3.65`, OCR saves progress per page and publishes a single enhanced index at completion. Older data remains available. See [OCR index space recovery](docs/OCR_INDEX_RECOVERY.md) for an offline check.

</details>

<a name="core-workflows"></a>

## Examples

### Read a paper

1. Ask about the whole paper, select a passage or use the capture tool next to the chat box to select a figure or table. You can review and edit the text recognized locally before sending it.
2. Open an underlined citation to inspect the excerpt, then jump to the page to check the surrounding argument. Page numbers count from the first page of the PDF and can differ from the printed pagination.

### Compare papers

1. Click the folder at the lower left of the chat box and select **Choose papers… → All documents**. Expand collections or search by title, author, tag or year.
2. Check the papers and review the list in **Selected**. A paper filed in two collections counts once. Click **Apply**, then tell the agent what to compare.
3. **Clear** removes the selection immediately and keeps the picker open at the same collection, search and scroll position. To return to a single paper, clear the selection and open that PDF in Zotero.

<p align="center">
  <a href="assets/screenshots/paper-comparison-en.png?raw=1">
    <img src="assets/screenshots/paper-comparison-en.png" width="960" alt="Sample Zotero library with one paper checked in Efficient Attention and another in Retrieval-Augmented Generation, ready to compare GPU memory use" />
  </a>
</p>

<a name="reading-and-indexing"></a>

### Search your library

Click the folder at the lower left of the chat box to choose a search scope. If you previously picked individual papers, click **Clear** in the paper picker first.

| Search scope | Papers included |
| --- | --- |
| All synced documents | All papers you authorized and synced with the plugin |
| Current collection (excluding subcollections) | Only the collection selected in Zotero |
| Current collection (including subcollections) | The selected collection and its subcollections |

1. **Know the wording?** Search the indexed text by keyword, then open a citation to check its context.
2. **Remember the idea?** Under **Settings → Agent for Research → Document processing**, configure and start **Literature embeddings** to find passages with similar meanings. **Literature retrieval and reranking** can move the most relevant passages to the top.

If the title appears without supporting text, check that the PDF is available locally and indexing has finished. For scanned pages, see [Read scanned PDFs](#read-scanned-pdfs).

<a name="optional-online-search"></a>

### Web search

> Find a paper on Web of Science about how large language models understand long documents. Open the full text and walk me through the study. Are models more likely to miss key information in the middle of a document? How did the authors test that?

With an **API model**, open **Settings → Agent for Research → Web search**. Either option works on its own. For direct connections, see [web search with a client](#faq).

1. **Browser extension** — For CNKI, Web of Science or a journal your institution subscribes to, install the [Chrome extension](https://chromewebstore.google.com/detail/kicpmaiahhhhnebkneanhnfhfagnbgil) or [Edge extension](https://microsoftedge.microsoft.com/addons/detail/ljjlhhokbinopdkjeioeodejpmhibdbg) and sign in to the database in that browser. No TinyFish key is required.
2. **TinyFish** — For public pages, [get an API key](https://agent.tinyfish.ai/api-keys), enter it, click **Save** and enable TinyFish. No browser extension is required.

In chat, click the **globe** next to the capture button to enable web search. Name a database to search that site, or just give a research topic for a public search. Check the research log for pages the agent opened and follow citations to the source.

<details>
<summary><b>Switch search methods or troubleshoot a connection</b></summary>

1. New chats start with web search off. Click a dimmed globe to check the browser connection or TinyFish settings.
2. Turning off TinyFish keeps your saved key and lets you use only the connected browser for new questions. If TinyFish is unavailable, a public search can continue in a separate Bing tab in a connected browser.
3. Full-text access depends on your sign-in, subscription and the publisher. If only the abstract is available, ask the agent to identify the claims it cannot verify.
4. [Browser setup and troubleshooting](docs/browser-search.md) · [Extension permissions and privacy](docs/BROWSER_PRIVACY.md)

</details>

<p align="center">
  <a href="assets/screenshots/web-search-settings-en.png?raw=1">
    <img src="assets/screenshots/web-search-settings-en.png" width="620" alt="Web search settings with Chrome and Edge extension links above the TinyFish switch, API key field and Save button" />
  </a>
</p>

<a name="document-processing--ocr"></a>

### Read scanned PDFs

If you cannot select the text in a PDF, use OCR to recognize scanned pages. PDFs with readable text can be searched while OCR is paused.

1. Open **Settings → Agent for Research → Document processing** and find **Document OCR**.
2. Choose **Local RapidOCR** to process pages on your computer, or select **Cloud MinerU** and save your key. Only pages that need recognition or table parsing go to MinerU.
3. Turn on **Document OCR** and confirm the first-use prompt. Once recognition finishes, open your PDF and ask a question with the current document selected.

<details>
<summary><b>Pausing, restarting and earlier citations</b></summary>

1. OCR and embeddings can be paused independently. Active jobs resume from the last saved page or batch after a Zotero restart. Manually paused jobs stay paused.
2. A failed page does not block indexing of other pages.
3. Pausing cloud OCR stops new requests, although submitted jobs may finish.
4. The original text and the versions used by earlier citations remain available.

</details>

<p align="center">
  <a href="assets/screenshots/document-ocr-en.png?raw=1">
    <img src="assets/screenshots/document-ocr-en.png" width="620" alt="Document OCR with Local RapidOCR and Cloud MinerU options. Cloud mode is selected and OCR is paused." />
  </a>
</p>

### Import a skill

1. Go to **Settings → Agent for Research → Skills**, click **Import skill** and choose your `SKILL.md` or another Markdown file.
2. Review the text, click **Import** and make sure the skill is enabled.
3. In chat, type `/` to select the skill and send your question. The selection applies to that question only.

## How Evidence Flows

<p align="center">
  <a href="assets/how-evidence-flows.png?raw=1">
    <img src="assets/how-evidence-flows.png" width="960" alt="Zotero PDFs feed a local index with optional OCR. The research agent combines relevant passages with optional web sources and cites the results. Clients use read-only library tools through MCP." />
  </a>
  <br />
  <sub><a href="assets/how-evidence-flows.png?raw=1">Open the full-size diagram</a></sub>
</p>

1. **Access and scope** — Document permission covers all collections in your personal and group libraries. Your selection in chat determines the scope of a question. Opening settings alone does not grant access.
2. **Local processing** — Text extraction, keyword indexing, RapidOCR and recognition of a selected screen region run locally. For a manual capture, the model receives the text you confirm and its source details. The screenshot pixels stay on your computer.
3. **External services** — The selected model or client receives your question, necessary context and relevant excerpts. Tool results may include figures from papers. Remote embedding, reranking and cloud OCR services receive the text or pages needed for their own tasks.

[Data and privacy](docs/PRIVACY.md) · [Browser extension data use](docs/BROWSER_PRIVACY.md)

<a name="ai-clients-mcp--cli"></a>

## FAQ

<details>
<summary><b>Can I still search the web for papers after connecting Codex, Antigravity, Claude Code, WorkBuddy or DeepSeek Harness?</b></summary>

It depends on whether your client has the tools and permissions needed to search through a browser. If the client’s built-in web search is enabled, you can search public sources without setting up a browser MCP server.

The plugin’s [Chrome and Edge extensions](#web-search) work with API chats. Directly connected clients do not automatically gain access to them.

</details>

<details>
<summary><b>Do I need a separate model API key if I already use a client?</b></summary>

A direct connection uses the signed-in client without asking for a separate chat API key in the plugin. Available models, quotas and charges depend on the client account and selected provider. Optional embedding, reranking and cloud OCR services have separate settings.

</details>

<details>
<summary><b>Does a 91% cache hit rate mean a 91% discount?</b></summary>

The 91% figure comes from one multi-turn demo and counts only input for which the provider returned cache details. Pricing for cached input and the amount of output both affect the final cost. Check the usage indicator below the chat box for available cache details.

</details>

<details>
<summary><b>Why can I find the title but not a passage from the paper?</b></summary>

Check that the PDF is available locally, the current selection includes the paper and indexing has finished. A title or abstract alone cannot verify a passage. Scanned pages need OCR first. Search results can be incomplete while indexing is in progress.

</details>

<a name="interface-language"></a>

<details>
<summary><b>How do I switch the plugin interface language?</b></summary>

Under **Settings → Agent for Research → Appearance**, choose **Follow Zotero**, **简体中文** or **English**. Restart Zotero to apply the change. Existing messages, answers, quotations and paper text stay in their original language.

</details>

<a name="troubleshooting-and-development"></a>

## Documentation & Guides

| Using the plugin | Development and maintenance |
| --- | --- |
| [Model and provider setup](docs/MODEL_SETUP.md) | [Architecture and development](docs/DEVELOPMENT.md) |
| [Clients, MCP and CLI](docs/MCP_AND_CLI.md) | [macOS runtime](docs/MACOS.md) |
| [Web search and browser setup](docs/browser-search.md) | [Windows build and runtime](docs/WINDOWS_BUILD.md) |
| [Document and chat privacy](docs/PRIVACY.md) | [GitHub release procedure](docs/GITHUB_RELEASE.md) |
| [Backup and migration](docs/BACKUP.md) | [Legacy OCR index recovery](docs/OCR_INDEX_RECOVERY.md) |

## License

The source code is available under the [MIT License](LICENSE). Bundled dependencies and models retain their respective licenses. See the [Windows](docs/THIRD_PARTY.json) and [macOS](docs/THIRD_PARTY_MACOS.json) notices.
