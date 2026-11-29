# Publishing a release

The XPI is the user-facing download. Its installer pins immutable platform archive names, sizes and SHA-256 digests. Release **v0.3.52** reuses the runtime archives published with **v0.3.51**. Keep those assets available at their published URLs.

1. Review `versions.json`, the plugin manifest and the pins in `plugin/runtime-installer.js`. When the native runtime changes, upload the verified platform archives under a new version. Verify the archive roots and the expected launcher and manifest digests.
2. Run the backend tests and JavaScript suites. Test a clean Zotero profile, an interrupted transfer, extraction, launch, restart and upgrade over an existing installation. Use a private local fixture directory for research logs and answers.
3. Build the XPI with `python scripts/build.py --plugin-only`. Compute the SHA-256 of the final XPI. Generate the source inventory from the public checkout. Check that user configuration, credentials, library files and local test output are excluded.
4. Tag the reviewed commit. Upload the XPI and checksums to a draft GitHub release. Write release notes in English, identify the paired runtime version, and link from the README to the exact XPI. After publication, download it anonymously and verify the contents and digest.

Users upgrade the plugin through Zotero's **Install Plugin From File** action. The XPI handles installation of its paired native runtime.
