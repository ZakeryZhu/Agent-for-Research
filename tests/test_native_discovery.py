from types import SimpleNamespace
from unittest.mock import patch

import pytest
from pydantic import ValidationError
from thesis_research.config import ResearchConfig
from thesis_research.library import LibraryRetrieval
from thesis_research.rerank import paper_text
from thesis_research.safety import TaskSafety
from thesis_research.store import ResearchStore
from zotero_research.api import TaskInput
from zotero_research.scopes import ScopedRAG


def discovery(tmp_path, count=20):
    cfg = ResearchConfig(
        tmp_path,
        tmp_path / "research.sqlite3",
        tmp_path / "graph.sqlite3",
        "deepseek",
        "test",
        "https://example.invalid",
        None,
    )
    store = ResearchStore(cfg.sqlite_path)
    tid = store.create_task("Lumen", "AGENT", "test", "test")
    lib = object.__new__(LibraryRetrieval)
    lib.safety = TaskSafety(cfg, store, tid)
    lib.llm = lambda *a, **kw: {"queries": []}
    rows = [
        {"document_id": f"d{i:03}", "document_name": f"Broad title {i}", "score": i}
        for i in range(count)
    ]
    lib.lexical = SimpleNamespace(search=lambda *a: [])
    lib.semantic = lambda *a: []
    lib.metadata = lambda *a: rows
    lib.rag = SimpleNamespace(
        native_candidates=lambda: {"native": "Translation study"},
        native_hints=lambda: {
            "native": {
                "phrase_hit": True,
                "excerpt": "Lumen is a recurring narrative pattern.",
                "terms": ["Lumen"],
            }
        },
        snapshot={"coverage": {"vector_ready": 7}},
    )
    return lib, store, tid


def test_native_literal_match_survives_full_title_candidate_cap(tmp_path):
    lib, store, tid = discovery(tmp_path)
    submitted = []

    class Ranker:
        def __init__(self, safety):
            pass

        def rank(self, q, papers, deadline):
            submitted.extend(papers)
            assert any(
                "Lumen is a recurring narrative pattern." in paper_text(p)
                for p in papers
            )
            return [p | {"rerank_rank": i + 1} for i, p in enumerate(papers)]

    with patch("thesis_research.library.SiliconFlowReranker", Ranker):
        out = lib.retrieve("Lumen", candidate_count=20)
    assert len(out["papers"]) == len(submitted) == 20
    candidate = next(p for p in out["papers"] if p["document_id"] == "native")
    assert candidate["rrf_rank"] is None and candidate["rrf_score"] is None
    assert candidate["representative_chunk_ids"] == []
    assert candidate["native_match_terms"] == ["Lumen"]
    assert "待核查" in candidate["evidence_status"]
    assert out["coverage"]["native_not_submitted"] == 0
    assert out["coverage"]["omitted_candidates"] == 1
    assert out["coverage"]["vector_ready"] == 7
    assert (
        store.read_ids(tid) == []
    )  # A discovery snippet does not become cited PDF evidence.


def test_native_and_ranked_document_are_deduplicated_and_zero_cap_is_zero(tmp_path):
    lib, _, _ = discovery(tmp_path)
    lib.rag.native_candidates = lambda: {"d004": "Broad title 4"}
    lib.rag.native_hints = lambda: {
        "d004": {"phrase_hit": True, "excerpt": "Lumen clue", "terms": ["Lumen"]}
    }
    with patch(
        "thesis_research.library.SiliconFlowReranker.rank", lambda self, q, p, d: p
    ):
        out = lib.retrieve("Lumen", candidate_count=4)
        zero = lib.retrieve("Lumen", candidate_count=0)
    assert [p["document_id"] for p in out["papers"]].count("d004") == 1
    assert len(out["papers"]) == 4 and zero["papers"] == []
    assert out["papers"][0]["rrf_rank"] == 5


def test_native_hints_do_not_cross_attachment_scope_or_current_visibility():
    rag = object.__new__(ScopedRAG)
    rag.snapshot = {
        "attachments": [
            {"source_id": "inside", "document_id": "doc", "lexical_ready": False}
        ],
        "native_matches": [
            {"source_id": "outside", "excerpt": "foreign"},
            {"source_id": "inside", "excerpt": "authorized"},
        ],
    }
    rag.visible = lambda row: True
    assert rag.native_hints() == {
        "doc": {"source_id": "inside", "excerpt": "authorized"}
    }
    rag.visible = lambda row: False
    assert rag.native_hints() == {}


def test_native_transport_is_optional_and_bounds_discovery_snippets():
    base = {"question": "Lumen", "request_id": "request-123"}
    assert TaskInput(**base).native_matches == []
    with pytest.raises(ValidationError):
        TaskInput(**base, native_matches=[{"source_id": "a", "excerpt": "x" * 351}])
