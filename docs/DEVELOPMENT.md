# Development

The backend is in `backend/src`, the Zotero plugin in `plugin`, and the optional Chromium extension in `browser-extension`. Component versions are recorded in `versions.json`.

Use Python 3.12. In a virtual environment, install the development dependencies with `python -m pip install -e './backend[test]'`. Point `ZRA_HOME` at a dedicated absolute directory when testing. Run `python -m pytest tests --import-mode=prepend` for backend regression tests, `node scripts/managed_runtime_checks.cjs` for installer transfer and integrity tests, and `python scripts/build.py --plugin-only` to build the XPI.

The XPI contains the installer and the UI. Its platform archives contain the native interpreter and dependencies. [macOS build](MACOS.md) · [Windows build](WINDOWS_BUILD.md) · [Release procedure](GITHUB_RELEASE.md)
