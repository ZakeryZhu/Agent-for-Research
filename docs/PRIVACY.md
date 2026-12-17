# Privacy and data flow

Agent for Research reads metadata and attachments through Zotero's local JavaScript API after document-reading permission is granted. Opening the plugin or its settings does not grant that permission. Authorization covers all collections in personal and group libraries; each question still uses its separately selected current-document, collection, or whole-library search scope. Usable PDF text is extracted locally and indexed before optional OCR. Missing local attachments are skipped rather than downloaded. Removing an attachment excludes it from new searches and preserves historical records.

Local RapidOCR and Cloud MinerU each require explicit first-use confirmation through their Start button. OCR is initially paused. Saving a MinerU key or switching the radio selection does not start a job. Cloud mode sends only the pages needing recognition or table interpretation to MinerU, which may include private content present on those pages. API credentials go only to the official MinerU API; signed file transfers do not include that credential. The key is stored separately from chat-provider keys. Pausing stops new local requests, but a cloud task already submitted may continue on the provider. Completed page results and the pending cloud task identifier are cached locally for resumption.

Embeddings have their own Start/Pause control. OCR failures do not block native text extraction, keyword indexing, or embedding ready text. Existing local OCR and vector pause states persist across later restarts. This workflow's first upgrade pauses optional OCR pending an explicit choice.

The plugin does not edit Zotero's database, change the contents of a paper, or store chats in synced Zotero notes. The native service listens on loopback, normally at port 23951, and selects a free loopback port if necessary. Local requests use a pairing token and undergo Host and Origin checks. Keep the pairing file private.

## What leaves the computer

| Destination | Data | When |
| --- | --- | --- |
| GitHub Releases | A request for the platform runtime archive, including the byte range when resuming a download | When a compatible runtime is needed |
| Model resource host | A request for parser resources | When Docling first needs those resources |
| npm registry, Google Cloud Storage or Python Package Index | A request for the selected official CLI package for your operating system and architecture | Only when you click **Install CLI**. The plugin then checks the local connection without sending a chat prompt. |
| Configured embedding service | Text chunks or a search query | During vector indexing and semantic search |
| Configured reranker | The query and candidate titles, available abstracts and matching passages | When reranking results outside the existing cache |
| Selected chat model | The question, selected text, necessary conversation history, tool results and research excerpts | During research and answer generation |
| Query expansion model | The query and relevant retrieval context | During query expansion |
| Connected agent client | Your question, selected context and requested research excerpts, subject to the client’s own data policy | When you use a local agent or its configured MCP integration |
| Public web search provider | Web queries and target pages needed for the requested search | When public online search runs |

Tool permissions are saved per client in the local profile. **Auto-approve
read-only searches** can send search terms and page requests to external sites
without a prompt. **Advanced auto-approval** can also approve recognized
lookup commands and access to a specific site. The plugin asks before approving
file changes, granting application control or broader permissions. If you
choose **Always allow** for a verified Codex Computer Use browser request, the
local profile stores that browser's application ID and the client executable
path. This permission covers the whole browser, including signed-in pages.
You can revoke it under **Model services → Direct client connection → Codex**.
These controls apply
only when a client forwards a request to Zotero. Changing permissions stops
that client's active turns. See [client permissions](MCP_AND_CLI.md#tool-permissions).

Runtime and parser downloads do not include PDF contents. Opening a source card does not call a model. Saving model roles does not send a test request by itself. Selecting the connection test sends a request to the corresponding service.

A conversation appends successive turns to its history. At the configured threshold, the current chat model compresses the context. Automatic Research Memory extraction and recall are disabled. There is no separate memory-model call. A task takes a snapshot of its document scope and model roles at its start. Switching papers affects subsequent tasks. Historical citations retain their content version and indicate when the original attachment has changed.

## Local data and credentials

[Browser extension 0.2.11](BROWSER_PRIVACY.md) requests HTTPS website access and the downloads permission through the browser's installation or update prompt. It connects automatically once the local component is available, unless you paused the connection. Connected tab titles, URLs and state are shared with the local component; webpage bodies are read only for requested tasks. No separate PDF authorization button is required. For a requested CNKI paper, the extension clicks the observed PDF download control and matches only that task's download URL and ID. The local component reads a fresh file with a random task-specific name under `Agent-for-Research` in the browser's download location, validates its size, PDF format and paper title, and removes the temporary file after reading. It does not scan download history or other local files, export cookies, accept download-security warnings, or purchase access. Extracted passages follow the selected chat model data flow above.

Persistent credentials use macOS Keychain or Windows Credential Manager. Ordinary settings store connection names, URLs and model IDs. Settings do not display full keys. Session-only credentials expire when the service exits. The plugin does not take API keys from another web application. On macOS the data root is created with mode 0700 and pairing and settings files with mode 0600.

Rectangle capture operates on the area selected in the Zotero PDF reader. macOS uses Apple Vision and Windows uses local OCR. The model receives the reviewed text, page number and source association. Screenshot pixels stay on the computer.

The research log records provider usage when available and flags estimates when it is unavailable. Indexing usage is recorded separately in the index database. Its logical batches and estimated tokens are not a provider invoice.

After Zotero closes, the worker pauses new work. Following a forced quit, a missing heartbeat is detected after about 30 seconds. An in-flight request can finish. Manual pause settings persist across restarts. OCR resumes from committed pages and vector indexing from committed batches. A page or batch interrupted before it is saved can run again. A provider request already accepted before an interruption may incur a second charge on retry.
