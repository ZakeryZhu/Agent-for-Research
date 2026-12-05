# Local release candidate 0.3.54

Components: Zotero plugin 0.3.38, local runtime 0.3.54, browser extension 0.2.3.

PDF processing now publishes usable native text before optional page enhancement.
Keyword indexing and embeddings proceed independently of OCR. Local RapidOCR
uses one page at a time with small inference batches; a memory failure pauses
only OCR. Cloud MinerU is an alternative using the user's own API key. Only
pages requiring OCR or structural interpretation are uploaded, and result page
numbers are mapped back to the original PDF. Cached results can be resumed;
empty/unlocated results cannot silently replace usable evidence. Historical
document editions remain available for existing citations.

OCR is paused by default and requires first-use authorization for each mode.
Opening settings, saving a key and selecting a mode do not start processing.
Authorization covers all collections; the per-question retrieval scope remains
independent. The fresh-install embedding queue is also initially paused.

Settings now place reranking, embeddings and OCR inside Document processing,
followed by a collapsible Skill section. Interface language is collapsible and
follows connection status. Each chat model has its own Test and save action.
Testing a model does not change the default model. Chinese and English controls
are included.

## Verification scope

- Native Zotero settings checks cover consent refusal/acceptance, all-collection
  authorization, mode changes, independent pause controls, model-specific tests,
  section order and 320/700 px layouts in Chinese and English.
- Regression checks cover immediate draft clearing, exact quote preservation,
  cancelling scope preparation and stopping an accepted task.
- Offline cloud contract checks cover upload, polling, pause/resume without
  repeat upload, result-page mapping, tables, invalid results and safe errors.
  No live MinerU key or user PDF was used for these checks.
- Forced-CPU smoke checks processed a synthetic scanned PDF and native table
  PDF with the bundled RapidOCR/Docling resources. Native text was available
  first; the table was queued separately. Peak process RSS was about 2 GB for
  these samples, not a memory bound for arbitrary PDFs.
- Code and dependency binaries are shared across the Windows and Apple Silicon
  packages where portable. Native desktop tests in this run were on Windows;
  the Mac package still requires a Mac smoke test.

This candidate is prepared for local testing. GitHub publication is separate.
