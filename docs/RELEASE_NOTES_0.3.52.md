# Agent for Research 0.3.52

Install one [Zotero plugin](https://github.com/ZakeryZhu/Agent-for-Research/releases/download/v0.3.52/zotero-research-agent-0.3.35.xpi). In Zotero, choose **Tools → Plugins → gear → Install Plugin From File…** and select the XPI. The plugin prepares and starts the local runtime automatically. For a new installation, configure a chat provider and key in the plugin's settings. [Complete installation guide](../README.md#install)

## What changed

- First-run setup selects the Apple Silicon or Windows x64 archive, downloads it, validates its size and SHA-256, and extracts it into a versioned directory before starting the service. Zotero settings show progress and offer a retry after failure.
- Interrupted downloads can resume at the saved byte. Subsequent launches reuse a compatible service or installed runtime. The download is about 423 MiB on Mac and 440 MiB on Windows.
- An upgrade retains the data directory, model configuration, pairing information, chats, index and manual pause settings. The Zotero plugin is **0.3.35**, the native runtime is **0.3.51** and the optional browser extension is **0.2.2**.
- The main installation and configuration guides are available in English. Optional targeted browser search has a separate Chrome/Edge authorization step. [Browser setup](browser-search.md)

## Validation

A fresh Apple Silicon Zotero profile with only the release XPI installed downloaded the runtime, started it and created its first conversation in 47.83 seconds on this connection. A separate isolated profile was forcibly closed after downloading 4 MiB. On restart the transfer continued from that offset. A second cold launch reused the installed copy without downloading it again. Upgrading an existing profile preserved its existing settings, conversations and tool records. The Windows package passed archive integrity and per-file verification.

The backend regression suite passed 950 tests with two optional skips. Nine native Zotero window suites passed 336 checks. After deployment, a 10-paper bilingual corpus was used for 70 questions across 14 research capabilities, with 80 formal executions and 13 supporting turns or retries. Five reader tasks identified the current PDF and resolved its citations. Five questions were repeated in three independent conversations each, with consistent key facts. Interrupting vector indexing at 32 committed vectors preserved those 32 and the worker continued to 327.

Of the 70 questions, 64 met their full rubric. One WoS task found the paper but could not verify a DOI on its record. Another answer reproduced the published figures but made a supplementary arithmetic error that it corrected on follow-up. Four follow-up questions answered correctly and missed the 95% provider cache-hit target, with measured rates from 89.35% to 91.87%. Provider connectivity and response time varied during the run. Individual conversation data and paper contents are excluded from the release.

The native Mac runtime has no Developer ID notarization. macOS may display a first-open prompt. A restricted custom data directory can require system permission. The normal per-user data directory passed the installation and restart tests. [Mac requirements](MACOS.md) · [Windows requirements](WINDOWS_BUILD.md)
