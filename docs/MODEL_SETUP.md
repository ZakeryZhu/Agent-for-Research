# Model configuration

Open Zotero settings and select Agent for Research. Under model services, add a provider, enter its API key and supply a base URL when needed. Leaving the key field blank keeps a previously stored key.

In chat models, search by name or model ID, use Enter to search immediately, or fetch the provider's full list. The search accepts differences in capitalization, spacing and common model-ID separators. Results come from the selected provider. If it does not expose a model list, you can enter an exact ID manually.

Choose **Add and test selected models**, then select a model in the chat box. The save-and-test action makes a small billable provider request. Selecting another configured model in an existing chat uses that model's own connection and key on the next turn.

Known context windows and maximum outputs come from the bundled capacity catalog. The model card identifies any missing field and any existing manual override. Advanced settings provide optional overrides and the source for catalog values. Models with incomplete capacity information can be saved and completed before use.

Embedding is optional for reading text PDFs and keyword retrieval. Configure a compatible embedding service for vector search. Preserve the embedding model when reusing its existing vector index. A separate reranker is also optional.
