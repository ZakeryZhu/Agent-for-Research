# Privacy and data flow

Agent for Research reads metadata and attachments through Zotero's local JavaScript API. On connection it syncs PDF metadata from personal and group libraries. Readable local PDFs enter the parsing, OCR and indexing queues. A missing, invalid or inaccessible attachment is skipped. The plugin does not ask Zotero to download missing PDFs. Removing an attachment excludes it from new searches and preserves historical records. Users can pause parsing/OCR and vector indexing separately. Each question can use the current document, a collection, a collection and its children, or the entire library.

The plugin does not edit Zotero's database, change the contents of a paper, or store chats in synced Zotero notes. The native service listens on loopback, normally at port 23951, and selects a free loopback port if necessary. Local requests use a pairing token and undergo Host and Origin checks. Keep the pairing file private.

## What leaves the computer

| Destination | Data | When |
| --- | --- | --- |
| GitHub Releases | A request for the platform runtime archive, including the byte range when resuming a download | When a compatible runtime is needed |
| Model resource host | A request for parser resources | When Docling first needs those resources |
| Configured embedding service | Text chunks or a search query | During vector indexing and semantic search |
| Configured reranker | The query and candidate titles, available abstracts and matching passages | When reranking results outside the existing cache |
| Selected chat model | The question, selected text, necessary conversation history, tool results and research excerpts | During research and answer generation |
| Query expansion model | The query and relevant retrieval context | During query expansion |
| Public web search provider | Web queries and target pages needed for the requested search | When public online search runs |

Runtime and parser downloads do not include PDF contents. Opening a source card does not call a model. Saving model roles does not send a test request by itself. Selecting the connection test sends a request to the corresponding service.

A conversation appends successive turns to its history. At the configured threshold, the current chat model compresses the context. Automatic Research Memory extraction and recall are disabled. There is no separate memory-model call. A task takes a snapshot of its document scope and model roles at its start. Switching papers affects subsequent tasks. Historical citations retain their content version and indicate when the original attachment has changed.

## Local data and credentials

Persistent credentials use macOS Keychain or Windows Credential Manager. Ordinary settings store connection names, URLs and model IDs. Settings do not display full keys. Session-only credentials expire when the service exits. The plugin does not take API keys from another web application. On macOS the data root is created with mode 0700 and pairing and settings files with mode 0600.

Rectangle capture operates on the area selected in the Zotero PDF reader. macOS uses Apple Vision and Windows uses local OCR. The model receives the reviewed text, page number and source association. Screenshot pixels stay on the computer.

The research log records provider usage when available and flags estimates when it is unavailable. Indexing usage is recorded separately in the index database. Its logical batches and estimated tokens are not a provider invoice.

After Zotero closes, the worker pauses new work. Following a forced quit, a missing heartbeat is detected after about 30 seconds. An in-flight request can finish. Manual pause settings persist across restarts. OCR resumes from committed pages and vector indexing from committed batches. A page or batch interrupted before it is saved can run again. A provider request already accepted before an interruption may incur a second charge on retry.
