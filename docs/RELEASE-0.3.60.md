# Release 0.3.60

Components: Zotero plugin **0.3.46**, local runtime **0.3.60**, browser extension **0.2.7**.

## PDF and table processing

- Both Windows x64 and Apple Silicon Mac base runtimes include the lightweight AES dependencies required to split readable encrypted PDFs. Cloud MinerU processing does not need the optional local OCR package for this operation.
- A missing or malformed table is handled individually. Recognized text, images and other tables remain available for keyword indexing and embeddings. Partial results identify the affected physical pages and can be retried without reprocessing successfully completed pages.
- Cross-page tables use the provider's page-located cell data to verify their physical-page provenance. Empty continuation blocks no longer reject an entire page batch. Ambiguous blocks are not silently assigned to another page.
- Completed cloud result archives are cached for recovery without uploading the same PDF pages again. Cancellation is checked before cached results are processed or a retry replaces its checkpoint.
- A polling deadline race that could produce a negative sleep duration is fixed.
- Historical citation editions remain available when enhanced text is published. Existing conversations, provider settings and document permissions are preserved.

## Validation

The [native release validation](https://github.com/ZakeryZhu/Agent-for-Research/actions/runs/47649404624) passed on both Windows x64 and macOS 15 arm64. Windows passed 73 regression tests, with one POSIX-only test skipped; Mac passed all 74. Checks cover AES PDF splitting, partial-table isolation, cross-page provenance, indexing and embedding independence, cancellation, retry behavior, and preservation of previous citation editions.

Both final archives were extracted into isolated directories, checked against their integrity manifests and current application source, and started with fresh profiles. Base-runtime AES PDF handling, optional OCR-library imports, rejected unauthenticated access, and conversation persistence across a server restart passed on both systems. These release checks used synthetic data and made no model API requests.

The local regression also replayed 47 previously failing documents: 21 encrypted PDFs (2,036 selected pages) and 26 saved MinerU results containing 216 recovered tables. No private documents, chat history, keys or cloud result archives are included in this release.

## Install or upgrade

Install **zotero-research-agent-0.3.46.xpi** using Zotero's **Install Plugin From File** action. It installs the matching **0.3.60** runtime for Windows x64 or Apple Silicon Mac. Optional OCR components are downloaded separately, so their installation does not block ordinary chat.

Keep the existing data directory. Do not delete it to upgrade. A previously failed OCR item can be retried from its index-status entry; successfully recovered pages are retained. Vector indexes for newly enhanced text update in the background.
