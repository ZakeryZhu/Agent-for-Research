# Release 0.3.58

Components: Zotero plugin **0.3.44**, local runtime **0.3.58**, browser extension **0.2.6**.

## Requested-site search

Chrome and Edge now share support for native HTML search forms, JavaScript-intercepted forms, and clearly labelled input/button groups without a form element. The HUST library's All Search homepage and result records are supported. Search completion is checked against the applied query and rendered results; an empty page shell is not reported as zero results.

When the user specifies a library or publisher website, the Agent uses that site's connected browser entry. It does not silently replace the requested search with public web search. Reading may follow actual library and publisher links discovered along that route.

## Full-text reading

Library detail records now expose their original abstract and electronic holdings. The reader follows the current signed library link inside the browser, while keeping its changing signature out of the source catalogue. Scopus article records expose their displayed DOI and original-language title. A DOI redirect directly to a PDF is handed to the PDF reader, and article identity is verified before passages are delivered to the model.

The reader waits for a new page to finish navigation instead of accepting the previous record. Abstracts, bibliographic records and subscription previews remain distinct from article body text. Explicit access restrictions are reported as access restrictions; the update does not grant subscriptions or bypass website verification.

Metadata-only questions no longer inherit a full-text requirement from the local scope description.

## Validation

- The complete local backend suite passed **1,077 tests**, with 2 skipped. The final macOS runtime archive passed isolated startup, authorization rejection and persistence across restart. The release workflow also starts the final Windows archive with an isolated profile and checks its installer pins, source files and persisted data.
- macOS and Windows regression runs each passed 97 Python tests, plus separate Chrome and Edge bridge, lifecycle, search-entry and publisher tests. The Windows native host compiled successfully.
- Live website verification was performed on macOS Chrome: HUST library record → Scopus → displayed DOI → an open-access institutional PDF. The Agent read PDF pages 1–9 and cited body sections with printed page numbers. Edge and Windows coverage for this change is automated; it is not presented as a live website run on those browsers.
- The base interpreter and dependency libraries are retained from the verified 0.3.57 platform releases. Application code, extension, version metadata and integrity manifests are updated together. Optional OCR libraries are unchanged and supplied under the matching 0.3.58 asset names.

## Install or upgrade

Install **zotero-research-agent-0.3.44.xpi** in Zotero. It downloads the matching Windows x64 or Apple Silicon Mac runtime and preserves the existing user data directory. Both the extension and backend updates are required; replacing only the browser extension on an older installation does not apply the complete fix.

After the runtime update, open the Agent for Research popup in each connected Chrome or Edge browser to apply the extension update. If requested, reload that extension in the browser's extension manager. Existing browser authorization is retained.
