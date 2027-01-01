# Publishing a release

The XPI is the user-facing download. Its installer pins platform archive names, sizes and SHA-256 digests. Release **v0.3.129** targets Windows x64, macOS arm64 and Linux x86-64. The optional OCR archives cover Windows and macOS. Keep every published asset available without replacing its bytes. Older XPIs retain their original pins.

1. Review `versions.json`, the plugin manifest and the pins in `plugin/runtime-installer.js`. When the native runtime changes, upload the verified platform archives under a new version. Verify the archive roots and the expected launcher and manifest digests.
2. Run the backend tests and JavaScript suites. Test a clean Zotero profile, an interrupted transfer, extraction, launch, restart and upgrade over an existing installation. Use a private local fixture directory for research logs and answers.
3. Build the XPI with `python scripts/build.py --plugin-only`. Compute the SHA-256 of the final XPI. Generate the source inventory from the public checkout. Check that user configuration, credentials, library files and local test output are excluded.
4. Tag the reviewed commit. Upload the XPI, source, browser extension, both base runtimes, both OCR archives and checksums to a draft GitHub release. Write release notes in English and identify the paired runtime version. In both `README.md` and `README.zh-CN.md`, check the header and Quick Install links against the exact XPI asset. Check the upgrade notes and browser extension version against `versions.json` and the release tag. Verify every OCR descriptor against its uploaded asset. After publication, download the XPI anonymously and verify its contents and digest, and check the published asset digests against the local files.

The browser archive for 0.2.11 comes from the existing v0.3.72 release. Assembly checks its SHA-256 and compares all files with the extension source. The stores need no upload for this release.

## Automatic update channel

The stable XPI uses `https://github.com/ZakeryZhu/Agent-for-Research/releases/latest/download/updates.json`.
Every stable release selected as **Latest** must contain that asset. Prereleases
must not replace the stable channel. Zotero checks the manifest's addon ID,
plugin version and compatibility bounds, then verifies the XPI's SHA-256.
Its existing automatic-update preference determines whether installation is
automatic. A Git push alone neither publishes a release nor updates users.

Run **Prepare verified release** (`ocr-release.yml`) on the reviewed commit.
The workflow runs the complete quality gate, creates or refreshes an unpublished
draft, tests the Windows and macOS archives and the Linux tarball, and assembles the final XPI and update feed
from the three verified runtime descriptors. `build-info.json` records the source commit and asset
digests; `SHA256SUMS.txt` includes the update feed too. Assembly rejects archives
from different commits, missing assets, incorrect versions and changed hashes.
Published releases are never overwritten. Failed runs leave a draft that must
not be published; rerun the workflow until every job succeeds.

Review the completed draft and perform native Zotero upgrade acceptance before
publishing it as the latest stable release. The workflow itself never publishes.
`ZRA_UPDATE_UI_ONLY=1 python scripts/run_native_ui.py` exercises native Zotero
update discovery, rejects a deliberately changed XPI, retries the correct file
and checks chat retention in a disposable profile. Only that test profile allows
the loopback HTTP feed; the shipped XPI retains the production HTTPS URL. For the
one-time bridge, also run the lifecycle mode with `ZRA_LIFECYCLE_BASELINE` pointing
to the verified previously published XPI; its first upgrade installs the exact new
XPI before the subsequent lifecycle cycles.
After publication, fetch the stable update URL anonymously, download its XPI and
check its digest against `update_hash`. Keep old releases available: installed
XPIs retain their own runtime pins. Copy the assembled installer pins back into
the source checkout before merging a release change so local XPI builds use the
same archives as the published XPI.

Plugin 0.3.46 and earlier used an invalid update URL and need **Install Plugin
From File** once to enter this channel. Runtime 0.3.60 and earlier also require
one computer restart after the new runtime is downloaded because they have no
graceful handover API. Complete current tasks first. Newer runtimes stage the
replacement, wait for all profiles and jobs to become idle, then exit through
their authenticated API. Upgrade never replaces the data home or stops a process
by an unverified PID. If another profile stays connected, the UI waits up to two
minutes and offers retry through Settings.
