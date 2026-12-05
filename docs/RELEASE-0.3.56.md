# 0.3.56 local release candidate

- The base Windows/macOS runtime excludes the heavy local OCR libraries. A pinned, platform-specific OCR archive installs automatically in the background at first startup, then prepares reusable model files. Chat and native-text indexing can run before OCR is ready. No document OCR authorization is granted by installation.
- OCR installation is resumable, verifies size and SHA-256, extracts to a private staging directory and publishes atomically. Its failures/retries do not change chat readiness or document processing consent.
- A compact circular indicator below the composer shows context-window remaining capacity, without a persistent text line. It uses the latest main-model request, replacing its estimate with validated provider input/output usage. Auxiliary requests and cumulative billing totals are excluded. Hover for the percentage and counts; switching model/connection never reuses a mismatched measurement.
- Windows and macOS export the browser extension to the visible, stable `~/Agent for Research/browser-extension` directory. Settings can open that folder or copy its path. Existing loaded browser extension directories are not moved.
- Chinese and English labels are included. User histories, saved summaries and settings remain outside runtime/component directories.
- Restored historical tasks can use an immutable evidence archive. They cannot silently resolve an old chunk ID to different text in the current index. Normal new research still uses the current authorized scope.

Publishing requires the Zotero XPI and both base-runtime and OCR archives for each OS in the same GitHub release. No separate hosting service is required. This local candidate has not been published.
