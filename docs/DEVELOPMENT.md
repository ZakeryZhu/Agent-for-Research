# Development

The backend is in `backend/src`, the Zotero plugin in `plugin`, and the optional Chromium extension in `browser-extension`. Component versions are recorded in `versions.json`.

Use Python 3.12. In a virtual environment, install the full development dependencies with `python -m pip install -e './backend[test,ocr]'`. The `ocr` extra is optional for chat and native-text indexing. Point `ZRA_HOME` at a dedicated absolute directory when testing. Run `python -m pytest tests --import-mode=prepend` for backend regression tests, `node scripts/managed_runtime_checks.cjs` for installer transfer and integrity tests, and `python scripts/build.py --plugin-only` to build the XPI.

## Required engineering checks

Use Python 3.12 and Node.js 24. From the repository root, create and activate a
Python virtual environment, then install the development dependencies:

```sh
python -m pip install -e './backend[test,ocr,debug-ui]' -r requirements-quality.txt
npm ci --ignore-scripts --no-audit --no-fund
npm run check
```

The same entry point runs in CI. `npm run check:static` runs architecture and
cycle checks, unused-code analysis, formatting, Ruff, the full-backend Pyright
gate, ESLint and the generated-translation consistency check.
`npm test` runs all offline JavaScript regression scripts and the Python suite.
These tests use fixtures and temporary runtime homes, not model API credentials.
Native Zotero UI/installation tests and real OCR model acceptance remain separate
release checks; the VM/DOM tests do not replace native application testing.
The complete Python suite requires the `ocr` dependencies. CI installs them on
all three systems, using CPU-only PyTorch wheels on Linux and Windows. GPU/MPS
selection tests mock device availability; they do not require a GPU or model
weights. Both static checks and the complete regression suite install `ocr` and
`debug-ui`, so optional backend modules are checked against their real dependency
interfaces too. These development dependencies do not change the user's runtime.

Ruff gates Python correctness rules (`E9`, `F`) across the backend, scripts and
tests. ESLint checks Zotero scripts, JXA, browser-extension scripts, the optional
web chat, Node scripts and the i18n source with their actual host globals. Generated locale bundles
are checked through `scripts/build_i18n.py --check` instead.

### Architecture, cycles, unused code and formatting

| Command | Required behavior |
| --- | --- |
| `npm run check:architecture` | Reject forbidden dependencies and Python/JavaScript import cycles. |
| `npm run check:unused` | Reject unused JS files/exports/dependencies and high-confidence Python findings; save uncertain Python candidates for review. |
| `npm run format:check` | Check Ruff formatting for Python and Prettier formatting for JS, JSON, CSS and YAML; verify generated dictionaries. |
| `npm run format` | Apply those formatters and regenerate all three dictionaries locally. |

`.importlinter` enforces Python boundaries, including indirect and lazy
imports. Shared `research_core` transport cannot depend on application packages;
chunking cannot depend on retrieval or orchestration; retrieval cannot depend on
the research/Zotero application. Storage and shared presentation/model protocols
cannot import UI or application bootstrap modules. The two application packages
still collaborate; this does not claim a complete clean-architecture migration.
Every backend package must be declared in this file. `check_architecture.py`
discovers all backend modules and rejects runtime import cycles. Imports guarded
by `TYPE_CHECKING` do not execute and are excluded from this runtime graph; Pyright
still checks their types.

The external MCP transport, tool client and schemas cannot import the backend
bootstrap, document stores or research agent packages. The backend owns the
authorized data; the CLI and MCP server share its authenticated tool API.
See [MCP and CLI](MCP_AND_CLI.md) for client setup, scope and billing boundaries.
Reverse client adapters are in `client_adapters.py`, with a bounded subprocess
transport and per-profile session mapping. Protocol tests use offline transcripts;
transport tests launch only owned fixture processes. Real signed-in client tests
are manual acceptance checks and must never run in credential-free CI.

`architecture-js.json` describes the actual Zotero, browser and web-chat hosts.
`scripts/quality/js_graph.mjs` parses standard imports, `importScripts`, Zotero's
`loadSubScript`, HTML/manifest entries and references to declared host globals.
It rejects imports between different hosts and reverse dependencies from view
helpers into the controller/bootstrap layer. Scope analysis distinguishes a
local variable from a host global. Nonliteral loader paths fail for review;
callback objects and arbitrary computed property access are not a complete
runtime call graph. New host entries/globals must be declared explicitly.

Knip uses that host graph plus native/Node test entry points to find unused JS
files, exports and dependencies. Do not mark every production file as an entry:
that would hide abandoned files. Classic scripts expose some interfaces through
globals, so ESLint also checks unused local variables and imports. Vulture scans
the **entire** Python backend: confidence >= 90 fails CI; lower-confidence
findings, including framework callbacks and serialized fields, go to
`work/quality/unused-python.json`, uploaded as the `unused-code-review` artifact.
Review these candidates before removal; neither analyzer proves all runtime code
is reachable. There is no blanket suppression list or automatic deletion step.

Formatting uses pinned Ruff/Prettier versions and LF line endings. CI checks
without rewriting or committing code. Generated `i18n.js` files are formatted
through their source `ui/runtime.js` and regenerated, never edited directly.
Negative fixture tests intentionally introduce forbidden imports, cycles,
orphan files, unused exports and invalid syntax to verify that the gates fail.

Pyright's required `basic` gate covers every Python module under `backend/src`,
including OCR, browser adapters and the optional Gradio interface. New backend
files enter the gate automatically. `npm run typecheck` and `npm run typecheck:all`
now check the same complete scope. Use a Python 3.12 environment with all the
development extras above; `npm run check` selects the active interpreter.
The required static entry point runs Pyright for Linux, Windows and Darwin
separately so platform-specific imports are checked on their supported paths.
The gate requires zero errors. Keep API boundaries and optional values accurately
typed; do not silence diagnostics or exclude modules to obtain a pass. `basic`
coverage of every file does not imply that every dynamic JSON field has a strict
schema; extend those schemas as their contracts become stable.

The `Engineering quality` workflow runs static checks on Linux and the regression
suite on Linux, Windows and macOS. Its final **Quality gate** check fails if any
required job fails, is cancelled or is skipped. There are no path filters that
could leave a required check unreported. The OCR release workflow also calls
this quality workflow before building/publishing draft assets.

Configure `main` to require pull requests and the **Quality gate** status check,
with the branch up to date before merging. Apply the rule to administrators too.
One-maintainer projects can require zero reviewer approvals while still requiring
successful checks. Adding a workflow alone does not enable branch protection.
When a check fails, reproduce it locally, fix the reported cause and push a new
commit; keep the required check enabled.

Runtime builders produce a base runtime plus an `Agent-for-Research-OCR-<version>-<platform>.zip` asset. Upload both platform assets to the same version's GitHub Release before publishing an XPI pinned to that version. `ocr-component.json` pins the optional asset's size and SHA-256; include it in the verified runtime manifest. Once the base service starts, optional libraries and model resources prepare automatically in a separate background job. Installing these files never authorizes document OCR. For local unpublished builds, the matching optional asset can be pre-seeded at `<ZRA_HOME>/components/<sha256>.part`; it still undergoes verification.

The XPI contains the installer and the UI. Its platform archives contain the native interpreter and dependencies. [macOS build](MACOS.md) · [Windows build](WINDOWS_BUILD.md) · [Release procedure](GITHUB_RELEASE.md)
