# Release 0.3.53

Components: Zotero plugin 0.3.37, local runtime 0.3.53, browser extension 0.2.3.

Quoting an older user question now resolves its original message and the answer
from the same task. An intervening conversation or identical question text no
longer replaces that association. The selected question and associated answer
are supplied explicitly to the model, including when ordinary history has been
compacted. An absent answer is reported as absent rather than borrowed from the
next task. Citation repair preserves the requested expansion instead of turning
it into a source-only answer. Historical answers remain context, not proof of a
new source reading.

Settings, chat controls, progress labels and browser extension controls now
support English and Simplified Chinese. Choose Follow Zotero, 简体中文, or English
in settings and restart Zotero. Document text, selected quotations, conversation
content and model answers are not translated by this display feature.

## Validation

- 58 Python regression checks passed; one Unix-only check was skipped on Windows.
- Three live DeepSeek follow-ups using an isolated copy of the reported chat and
  its previously read excerpts stayed on the selected paper. The real chat was
  not edited by the replay.
- Native Zotero checks passed for English (13), following Chinese Zotero (13),
  and English composer interactions (20), including quoted-message submission,
  immediate draft clearing and stopping.
- 657 display translations and placeholder checks, browser popup controls and
  draft/cancellation regressions passed.

## Platform scope

The XPI, quote resolver and language resources are shared by Windows and Apple
Silicon macOS. Both runtime archives include the changed Python and browser
assets; archive manifests and hashes are verified. Native libraries and Python
binaries are reused unchanged from the published 0.3.51 runtimes. This release
was tested on Windows; the refreshed Mac package has not had a new Mac desktop
smoke test. macOS 15+ and arm64 Zotero remain required.

Install the XPI from this release. It downloads the matching runtime. Runtime
ZIPs do not contain a second installable XPI. Existing profiles, credentials and
indexes remain outside the runtime and are retained.
