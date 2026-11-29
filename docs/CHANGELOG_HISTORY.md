# Historical changes

For instructions covering the current Zotero plugin and runtime, see the main installation guide. This page indexes changes from earlier releases. The original historical changelog, including its version-specific configuration and installation procedures, remains available in the archived source. [Current installation](../README.md#install) · [Complete historical changelog at v0.3.51](https://github.com/ZakeryZhu/Agent-for-Research/blob/v0.3.51/docs/CHANGELOG_HISTORY.md)

- Early releases introduced versioned PDF sources, local research tasks, model roles, library scope, screenshot OCR, browser-assisted research and source-linked answers.
- The 0.3.14–0.3.18 backend series improved continuation of literature reviews, carried evidence forward when context was shortened, normalized author–year citations, preserved PDF page mappings, and calibrated token estimates by provider, endpoint and model.
- Version 0.3.19 added configurable Chat Completions and Responses protocols. The next releases added per-conversation model and reasoning choices, persistent online-search settings, and a clearer PDF question composer.
- Version 0.3.23 introduced the 30-minute task limit and a bounded final-answer period. Versions 0.3.24–0.3.26 added follow-up questions on a user's own messages, navigation of journal-issue PDFs and bounded retries for interrupted model connections.
- The Apple Silicon port introduced native PDF processing, OCR, indexing and secure credential storage on macOS. The plugin subsequently adopted automatic library synchronization. Local attachments enter processing without collection-by-collection approval.
- The later 0.3 series added model-name lookup, cataloged capacity information, improvements to targeted browser search and recovery for malformed tool arguments. [0.3.50 validation](RELEASE_VALIDATION_0.3.50.md)
- Version 0.3.51 fixed duplicate answers in the model history, duplicate reader sidebars after upgrades and overlapping source details. [0.3.51 notes](RELEASE_NOTES_0.3.51.md)
