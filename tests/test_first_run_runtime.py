"""Exercise a neutral first install and real keyword retrieval without cloud calls."""

import httpx
import pytest
from langchain_core.messages import AIMessage

from zotero_research.runtime import ProfileRuntime, research_config
from zotero_research.settings import Vault
from zotero_research.indexing import store_text, create_fts
from thesis_rag.embedding import EmbeddingConfigurationError
from thesis_research.library import LibraryRetrieval
from thesis_research.safety import TaskSafety
from test_model_connections import MemoryVault
from test_rag import sample_chunks


def test_single_custom_platform_can_start_without_hidden_vendor_roles_or_vectors(
    tmp_path, monkeypatch
):
    # Requests in this test must remain local; the expansion model below is synthetic.
    monkeypatch.setattr(
        httpx, "post", lambda *a, **kw: pytest.fail("Unexpected cloud request")
    )
    rt = ProfileRuntime(tmp_path, "first-user")
    rt.settings.vault = Vault("first-user", MemoryVault())
    try:
        public = rt.settings.public()
        assert public["connections"] == [] and public["chat_models"] == []
        assert not rt.settings.path.exists()
        rag = rt.base_rag()
        assert rag.embedding is None and rag.collection.count() == 0

        public["connections"] = [
            {
                "id": "my-platform",
                "name": "My platform",
                "provider": "openai_compatible",
                "base_url": "https://my-platform.invalid/v1",
                "api_key": "synthetic-only-key",
            }
        ]
        public["chat_models"] = [
            {
                "id": "my-model",
                "name": "My model",
                "connection": "my-platform",
                "model": "my-chat-id",
                "context_window": 1_000_000,
                "max_output_tokens": 32_000,
            }
        ]
        public["roles"]["main"] = {"connection": "my-platform", "model": "my-chat-id"}
        saved = rt.settings.save(public)
        assert [c["id"] for c in saved["connections"]] == ["my-platform"]
        roles = rt.settings.snapshot(model_choice="my-model")
        assert roles["main"] == roles["expansion"] and "memory" not in roles
        assert roles["rerank"]["key"] is None and roles["embedding"]["key"] is None
        assert rt.embedder(roles) is None

        rows = sample_chunks()
        store_text(rag, rows)
        create_fts(rag, rows[0]["document_id"])
        cfg = research_config(tmp_path, roles)
        task_id = rt.store.create_task(
            "通感", "AGENT", "offline first-use check", cfg.agent_model
        )
        safety = TaskSafety(cfg, rt.store, task_id)

        class Expansion:
            def invoke(self, messages):
                return AIMessage(
                    content='{"queries":[]}',
                    usage_metadata={
                        "input_tokens": 10,
                        "output_tokens": 5,
                        "total_tokens": 15,
                    },
                )

        result = LibraryRetrieval(rag, safety, model=Expansion()).retrieve("通感")
        assert result["papers"] and result["papers"][0]["document_id"] == "doc_test"
        assert result["expansion_status"] == "ok"
        assert (
            result["rerank_status"] == "failed_fallback_rrf"
            and result["rerank_error_type"] == "missing_credential"
        )
        assert (
            rag.get_chunk(rows[-1]["chunk_id"])["normalized_text"]
            == rows[-1]["normalized_text"]
        )
        with pytest.raises(EmbeddingConfigurationError, match="文献向量模型"):
            rt.worker.vectorize({"lexical_id": "doc_test"})

        # Adding the chosen embedding later can configure the empty vector collection,
        # without replacing text or contacting a default vendor in the meantime.
        saved["roles"]["embedding"] = {
            "connection": "my-platform",
            "model": "my-embedding-id",
        }
        rt.settings.save(saved)
        assert rt.base_rag().config.embedding_model == "my-embedding-id"
        assert rt.base_rag().metadata.get_document_chunks("doc_test")

        # A detached index remains readable, including after reopening Chroma.
        rt.settings.bind_dimension(rt.settings.identity(rt.settings.read()), 2)
        rag.collection.add(ids=["test-bound"], embeddings=[[1.0, 0.0]])
        rt.settings.remove_processing_model(
            "embedding", saved["roles"]["embedding"], rt.registry
        )
        assert rt.embedder(rt.settings.snapshot()) is None
        assert rt.base_rag().collection.count() == 1
        rt._rag = None
        reopened = rt.base_rag()
        assert reopened.collection.get(ids=["test-bound"])["ids"] == ["test-bound"]
        assert reopened.metadata.get_document_chunks("doc_test")
        assert reopened.embedding is None
        rt.settings.save(saved)
        assert rt.base_rag().collection.count() == 1
        assert rt.embedder(rt.settings.snapshot()) is not None
    finally:
        rt.worker.close()
