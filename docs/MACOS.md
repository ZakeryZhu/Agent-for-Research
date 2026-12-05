# Apple Silicon runtime

Install the XPI through Zotero's plugin manager. On first use the plugin downloads the pinned arm64 archive, verifies SHA-256, extracts it into staging with the system archive tool, then moves the prepared app into its versioned location. Zotero uses Launch Services to open the app. The supported host is native arm64 Zotero 10.0.x on macOS 15 or later. [User installation guide](../README.md#install)

The default data directory is `~/Library/Application Support/ZoteroResearchAgent`. A newly managed app is stored in `runtimes/0.3.57.app` beneath it. An existing compatible installation can stay in its current location. Model credentials use Keychain. Chat history, indexes, pairing information and queue controls live separately from the runtime. Startup diagnostics are under `logs`. Custom installations can specify an absolute `ZRA_HOME` accessible to both Zotero and the native app. macOS applies its ordinary restrictions to protected locations such as Documents.

The native distribution currently has no Apple Developer ID notarization. Follow the system's first-open guidance if macOS asks for approval. [Apple guidance](https://support.apple.com/en-us/102445)

## Development

Use an arm64 Python 3.12 environment and the Mac dependency records in `backend`. The runtime contains the interpreter and libraries used by local parsing, OCR and indexing. A developer build can be produced with `python scripts/build_macos.py`. Run `scripts/mac_portable_smoke.py` against the extracted app to check startup, local authentication and persistence across backend restarts. `scripts/mac_index_smoke.py` exercises the indexing pipeline. Local fixture embeddings in this test verify persistence and retrieval mechanics.

To roll back a plugin update, finish active research tasks and reinstall the earlier XPI through Zotero. Retain the data directory. The native host's `--uninstall-browser` option removes browser registrations that still point to that copy of the app.
