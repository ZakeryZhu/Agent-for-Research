# Publishing a release

The XPI is the user-facing download. Its installer pins platform archive names, sizes and SHA-256 digests. Release **v0.3.59** includes matching Windows x64 and macOS arm64 base runtimes and optional OCR archives. Keep every published asset available without replacing its bytes; older XPIs retain their original pins.

1. Review `versions.json`, the plugin manifest and the pins in `plugin/runtime-installer.js`. When the native runtime changes, upload the verified platform archives under a new version. Verify the archive roots and the expected launcher and manifest digests.
2. Run the backend tests and JavaScript suites. Test a clean Zotero profile, an interrupted transfer, extraction, launch, restart and upgrade over an existing installation. Use a private local fixture directory for research logs and answers.
3. Build the XPI with `python scripts/build.py --plugin-only`. Compute the SHA-256 of the final XPI. Generate the source inventory from the public checkout. Check that user configuration, credentials, library files and local test output are excluded.
4. Tag the reviewed commit. Upload the XPI, source, browser extension, both base runtimes, both OCR archives and checksums to a draft GitHub release. Write release notes in English, identify the paired runtime version, and link from the README to the exact XPI. Verify every OCR descriptor against its uploaded asset. After publication, download the XPI anonymously and verify its contents and digest, and check the published asset digests against the local files.

Users upgrade the plugin through Zotero's **Install Plugin From File** action. The XPI handles installation of its paired native runtime.
