# Agent for Research 0.3.51

This historical release paired runtime 0.3.51, Zotero plugin 0.3.34 and browser extension 0.2.2. For a current installation, follow the single-XPI instructions. [Installation](../README.md#install) · [Archived release](https://github.com/ZakeryZhu/Agent-for-Research/releases/tag/v0.3.51)

The research engine started storing each new final answer once in subsequent model requests. Existing history was retained. The plugin removed duplicate sidebars following a hot upgrade and corrected overlap between long source titles and excerpts. The settings page gained collapsible model sections, a common online-search section for TinyFish and the browser extension, and revised spacing.

Version 0.3.51 retained the parsing and indexing queues, parallel tool calls, task time budget, compression and provider cache accounting. The standalone runtime archives from this release also serve as the verified payloads for 0.3.52. Its original standalone installation procedure is available on the historical release page.

The full backend suite recorded 950 passing checks and two optional skips. Seventeen targeted checks covered duplicate final answers. Three consecutive real model turns preserved the preceding answers once each. The companion plugin recorded 303 Mac checks covering windows, lifecycle, sources, settings and hot upgrades. [Version-specific validation](RELEASE_VALIDATION_0.3.51.md)

The Apple Silicon distribution requires macOS 15 or later and has no Apple Developer ID notarization. Online records can omit metadata and some source links can fail. Provider latency and cache-hit percentages vary with the request. The Windows portable package includes its runtime. The historical source dependency list has constraints that may need reconciliation when rebuilding that environment.
