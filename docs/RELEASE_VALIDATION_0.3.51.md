# Validation for 0.3.51

| Check | Recorded result |
| --- | --- |
| Backend Python suite on Apple Silicon, macOS 26.3 | 950 passed, two optional Gradio checks skipped |
| JavaScript regressions | Nine suites passed |
| Final-answer persistence | All 17 targeted checks passed, compared with 5 passes and 12 failures before the fix |
| Three consecutive model turns, using the Responses protocol | All three completed. The second request contained the first answer once. The third contained the first and second answers once each |
| Serialized request prefix | The tested prefix was preserved. This short conversation did not trigger compression |
| Packaged runtime | Startup from an isolated staging directory passed |
| Companion plugin 0.3.34 | 64 source-layout checks, 186 native-window checks, 23 lifecycle checks, 26 settings checks and four hot-upgrade checks passed |
| Installed Mac profile | Runtime 0.3.51, one sidebar, and the previous history, settings and processing pause states were confirmed |

The rebuilt XPI matched the deployed XPI's SHA-256. Among the package's 322 arm64 native files, 18 declared macOS 15 as their minimum, including a PDF dependency. This determined the advertised minimum.

The model turns used synthetic questions and a warm prefix. Their hit rates apply to those requests. Model tool parameters can arrive late, online records may be incomplete and Chinese-language search relevance varies. For the 10 research tasks and 1,400 replay checks conducted on the preceding release, see its separate report. [0.3.50 validation](RELEASE_VALIDATION_0.3.50.md)
