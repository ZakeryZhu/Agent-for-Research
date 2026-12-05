# Release 0.3.57

Components: Zotero plugin **0.3.43**, local runtime **0.3.57**, browser extension **0.2.4**.

## Literature search and reading

The browser reader follows actual publisher HTML and PDF links, including download menus in embedded PDF readers, while retaining the signed-in Chrome or Edge session. It verifies article identity and records the passages delivered to the model. An abstract, subscription preview, login page or verification prompt cannot stand in for full text. When a source is inaccessible, research can continue to other related candidates and later result pages. Bibliographic date fields and missing author/year refreshes are handled consistently.

Transient provider rate limits show the sanitized cause, retry number and waiting time, then retry within the task budget. Waiting and model/network requests remain cancellable. Explicit credit exhaustion stops with its actual reason. Completed tool actions are not replayed solely because a model request was retried.

## Document processing and installation

Usable PDF text layers are extracted first and immediately become available for chunking, keyword indexing and optional embeddings. Pages needing OCR or table interpretation use a separate queue. A failed OCR page does not block other usable text or embeddings. Local RapidOCR and optional Cloud MinerU each require explicit first-use authorization covering all collections; opening settings or saving a key does not start OCR.

The smaller base runtime starts before optional OCR libraries finish installing. The matching OCR archive downloads and verifies in the background; no extra hosting service is required. OCR model resources may need additional downloads. Existing compatible text caches, keywords, vectors, historical citation editions, conversations and settings are retained across the upgrade.

## Interface

- Document processing groups reranking, embeddings and OCR, with separate Start/Pause controls, followed by a collapsible Skill section.
- Each chat model has its own Test and save action; Chinese and English controls are included.
- A compact context ring shows usage on hover or keyboard focus, using the selected model's capacity and matching request usage.
- Inline citations focus and highlight their exact source entry.
- Research releases the browser windows it brought forward and returns to Zotero after completion or cancellation; verification prompts remain available.
- The browser extension can be prepared in the visible, stable `~/Agent for Research/browser-extension` folder.

## Validation

Windows validation includes the actual Agent and browser extension: Chrome search-to-body retrieval from Taylor & Francis, Springer and Web of Science, plus CNKI in Chrome and Edge. Independent fresh reading checks cover HTML and PDF retrieval and reject a real subscription-only preview. A real Agent follow-up in an existing conversation delivered body passages from all three English-language sites; the cited authors, years and claims were checked against the source records and delivered text. Existing chat and setting data were preserved.

Regression coverage includes cancellation, rate-limit recovery, document queues, context identity, browser lifecycle, PDF transfer and packaging. The Windows and Apple Silicon downloads use the same current application source with their respective native runtimes.

## Install or upgrade

Install `zotero-research-agent-0.3.43.xpi` in Zotero. It downloads the matching base runtime and then prepares optional OCR components. The runtime ZIPs contain no second installable XPI. Keep the browser extension folder in place and open its popup after updating so its installed code can reload. Website access still depends on the user's session and subscription; complete website verification when requested.
