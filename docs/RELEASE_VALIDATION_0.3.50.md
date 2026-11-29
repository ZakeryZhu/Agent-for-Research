# Validation for 0.3.50

| Check | Recorded result |
| --- | --- |
| Python suite | 925 passed and two optional Gradio checks were skipped |
| Replay of saved tool parameters | 1,400 checks across 682 responses, including 673 ordinary and nine malformed responses |
| API schema validation | Both strict and default configurations passed |
| Research with real model calls | All 10 test tasks completed across 39 model requests |
| Recovery from actual malformed input | Both cases recovered after one retry. Their malformed batches were discarded |
| Research notes | Two findings and two summaries accepted. Both cited passages exactly matched their sources |
| Preservation of previous work | Earlier successful tool operations survived a later malformed batch |

Parallel tool calls and the research time budget were retained. The memory, history compression and cache implementation matched the baseline. The research tests used an isolated backend. Provider-side delays sometimes preceded delivery of tool arguments. The bounded recovery logic operates on responses as they arrive. These measurements do not establish a guaranteed latency or cache hit rate.
