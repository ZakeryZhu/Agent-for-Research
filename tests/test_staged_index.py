import json
import threading
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from zotero_research.runtime import ProfileRuntime, BoundEmbedding
from zotero_research.indexing import StagedWorker, store_text
from zotero_research.stages import StageRegistry, VectorPaused
from zotero_research.scopes import ScopedRAG
from zotero_research.channels import catalogue_id
from zotero_research.pdf_pages import classify
from zotero_research.paths import profile
from thesis_rag.embedding import EmbeddingServiceError


def runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("ZRA_HOME", str(tmp_path))
    with patch.object(StagedWorker, "start"):
        rt = ProfileRuntime(profile("test-stages"), "test-stages")
    rt.registry.authorize([{"library_id": 1}], True)
    rt.registry.pause(
        "vector", False
    )  # Fixture explicitly opts in; new users start paused.
    return rt


def attached(rt, tmp_path):
    from test_rag import sample_chunks

    p = tmp_path / "source.pdf"
    p.write_bytes(b"%PDF-1.7 unit fixture")
    rec = dict(
        path=str(p),
        title="测试论文",
        attachment_key="KEY",
        item_key="ITEM",
        library_id=1,
        collections=["COL"],
    )
    r = rt.registry
    r.reconcile([rec])
    row = r.claim(False)
    chunks = sample_chunks()
    doc = chunks[0]["document_id"]
    rag = rt.base_rag()
    store_text(rag, chunks)
    r.publish(row, "parsed", text_id=doc, document_id=doc, sha256="a" * 64)
    assert r.snapshot({"mode": "all"})["coverage"]["lexical_ready"] == 0
    rt.worker.process(r.claim(False))
    return rec, chunks


def test_pause_while_http_in_flight_and_resume_only_missing(tmp_path, monkeypatch):
    rt = runtime(tmp_path, monkeypatch)
    rec, chunks = attached(rt, tmp_path)
    registry = rt.registry
    role = dict(
        key="synthetic",
        base_url="https://example.invalid",
        model="BAAI/bge-m3",
        provider="siliconflow",
    )
    entered = threading.Event()
    release = threading.Event()
    calls = []

    def request(req):
        batch = json.loads(req.content)["input"]
        calls.append(len(batch))
        entered.set()
        assert release.wait(4)
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": i, "embedding": [0.5, 0.2]}
                    for i in reversed(range(len(batch)))
                ],
                "usage": {"total_tokens": 8},
            },
        )

    embedding = BoundEmbedding(role, rt.settings, registry, "index")
    embedding._client = httpx.Client(transport=httpx.MockTransport(request))
    embedding.embed_batch_size = 1
    rt.worker.embedding = lambda: embedding
    job = registry.claim(True)
    th = threading.Thread(target=rt.worker.process, args=(job, True))
    th.start()
    assert entered.wait(5)
    registry.pause("vector", True)
    assert {
        k: registry.controls()[k]
        for k in ("pdf_paused", "vector_paused", "vector_inflight")
    } == {"pdf_paused": False, "vector_paused": True, "vector_inflight": 1}
    release.set()
    th.join(8)
    assert not th.is_alive()
    assert calls == [1] and registry.claim(True) is None
    assert rt.base_rag().collection.count() == 1
    assert not registry.snapshot({"mode": "all"})["coverage"]["vector_ready"]
    assert registry.snapshot({"mode": "all"})["coverage"]["lexical_ready"] == 1
    reopened = StageRegistry(rt.directory)
    assert reopened.stage_paused(True) and not reopened.stage_paused(False)
    reopened.pause("vector", False)
    rt.worker.process(registry.claim(True), True)
    assert rt.base_rag().collection.count() == len(chunks)
    assert registry.snapshot({"mode": "all"})["coverage"]["vector_ready"] == 1
    assert len(calls) == len(
        set(c.get("embedding_text") or c["normalized_text"] for c in chunks)
    )
    with registry.connect() as db:
        assert db.execute(
            "SELECT count(*) FROM index_usage WHERE kind='index_embedding'"
        ).fetchone()[0] == len(calls)
    registry.reconcile([rec | {"title": "改题名", "collections": ["NEW"]}])
    assert registry.claim(True) is None and registry.claim(False) is None


def test_metadata_native_and_scope_before_and_after_replacement(tmp_path, monkeypatch):
    rt = runtime(tmp_path, monkeypatch)
    rec, chunks = attached(rt, tmp_path)
    r = rt.registry
    second = tmp_path / "other.pdf"
    second.write_bytes(b"%PDF-1.7 temporary file")
    r.reconcile(
        [
            rec,
            rec
            | dict(
                attachment_key="OTHER",
                item_key="OTHER",
                title="修辞哲学论文",
                path=str(second),
                collections=["B"],
            ),
        ]
    )
    scope = r.snapshot({"mode": "all"})
    other = next(s for s in scope["attachments"] if s["attachment_key"] == "OTHER")
    scope["native_source_ids"] = [other["source_id"]]
    rag = ScopedRAG(rt.base_rag(), scope, registry=r)
    assert rag.native_candidates() == {catalogue_id(other): "修辞哲学论文"}
    assert rag.lexical_search().metadata_search("修辞哲学", 3)[0]["chunk_count"] == 0
    assert rag.lexical_search().search("内因果", 2)
    limited = r.snapshot(
        {
            "mode": "collections",
            "collections": [{"library_id": 1, "collection_key": "COL"}],
        }
    )
    limited["native_source_ids"] = scope["native_source_ids"]
    assert not ScopedRAG(rt.base_rag(), limited, registry=r).native_candidates()
    Path(rec["path"]).write_bytes(b"%PDF-1.7 replaced PDF contents")
    r.poll_files()
    assert r.snapshot({"mode": "all"})["coverage"]["lexical_ready"] == 0
    assert not rag.get_chunk(chunks[0]["chunk_id"])
    assert rt.base_rag().get_chunk(chunks[0]["chunk_id"])  # historical immutable bytes
    r.reconcile([])
    assert not r.snapshot({"mode": "all"})["attachments"]


def test_api_index_control_and_retry_safe_defaults(tmp_path, monkeypatch):
    rt = runtime(tmp_path, monkeypatch)
    from zotero_research.api import create_app
    from fastapi.testclient import TestClient

    with TestClient(
        create_app("local", runtime_factory=lambda d, n: rt),
        headers={"authorization": "Bearer local"},
    ) as c:
        endpoint = "/v1/test-stages/index"
        assert c.post(
            endpoint + "/control", json={"stage": "vector", "paused": True}
        ).json()["vector_paused"]
        assert not c.get(endpoint).json()["queues"]["pdf_paused"]
        assert (
            c.post(
                endpoint + "/control", json={"stage": "vector", "paused": "false"}
            ).status_code
            == 422
        )
        assert (
            c.post(
                endpoint + "/control", json={"stage": "vector", "paused": False}
            ).json()["vector_paused"]
            == False
        )


def test_embedding_id_mismatch_and_page_policy(tmp_path, monkeypatch):
    rt = runtime(tmp_path, monkeypatch)
    emb = BoundEmbedding(
        dict(
            key="fixture",
            base_url="https://example.invalid",
            model="test",
            provider="siliconflow",
        ),
        rt.settings,
        rt.registry,
        "index",
    )
    emb._client = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(
                200,
                json={
                    "data": [
                        {"index": 0, "embedding": [1]},
                        {"index": 0, "embedding": [1]},
                    ]
                },
            )
        )
    )
    with pytest.raises(EmbeddingServiceError):
        emb._request(["one", "two"])
    rt.registry.pause("vector", True)
    with pytest.raises(VectorPaused):
        emb._request(["one"])
    assert classify("\ufffd\ufffd ruins the layer", False, True) == "damaged"
    assert classify("", False, False) == "blank"
    assert classify("Native text", False, True) == "native"
    assert classify("page number", True, True) == "regions"
