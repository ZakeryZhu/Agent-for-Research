# Development

The backend is in `backend/src`, the Zotero plugin in `plugin`, and the optional Chromium extension in `browser-extension`. Component versions are recorded in `versions.json`.

Use Python 3.12. In a virtual environment, install the full development dependencies with `python -m pip install -e './backend[test,ocr]'`. The `ocr` extra is optional for chat and native-text indexing. Point `ZRA_HOME` at a dedicated absolute directory when testing. Run `python -m pytest tests --import-mode=prepend` for backend regression tests, `node scripts/managed_runtime_checks.cjs` for installer transfer and integrity tests, and `python scripts/build.py --plugin-only` to build the XPI.

Runtime builders produce a base runtime plus an `Agent-for-Research-OCR-<version>-<platform>.zip` asset. Upload both platform assets to the same version's GitHub Release before publishing an XPI pinned to that version. `ocr-component.json` pins the optional asset's size and SHA-256; include it in the verified runtime manifest. Once the base service starts, optional libraries and model resources prepare automatically in a separate background job. Installing these files never authorizes document OCR. For local unpublished builds, the matching optional asset can be pre-seeded at `<ZRA_HOME>/components/<sha256>.part`; it still undergoes verification.

The XPI contains the installer and the UI. Its platform archives contain the native interpreter and dependencies. [macOS build](MACOS.md) · [Windows build](WINDOWS_BUILD.md) · [Release procedure](GITHUB_RELEASE.md)
