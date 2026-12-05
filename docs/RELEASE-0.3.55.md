# 0.3.55 local acceptance build

Zotero plugin 0.3.40, runtime 0.3.55, browser extension 0.2.4.

- Stop cancels native async model HTTP requests, including silent reasoning and
  history compression. Online fetch, query embedding and reranking use the same
  interruptible transport during a research task. Completed partial output stays
  in the chat. Background indexing and OCR controls are unchanged.
- Clicking an inline citation aligns its specific source entry near the top of
  the chat viewport, focuses it and retains a numbered visual highlight. Exact
  chunk IDs take precedence; consecutive clicks and delayed detail loading are
  protected against stale navigation.
- A task releases the browser windows it brought forward. Chrome and Edge
  minimize those windows after completion/cancellation; the active Zotero chat
  regains focus after acknowledgement. Shared windows stay open for concurrent
  tasks, and login/verification prompts remain visible.

Validation includes real loopback sockets for stalled requests, native Zotero
UI checks with synthetic data, and both browser extension lifecycle contracts.
The portable code is included in both platform packages. macOS has not been
physically retested in this Windows session. No public release was published.

The browser extension installation location has not changed in this build.
