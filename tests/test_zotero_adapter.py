"""Offline adapter regression. Synthetic texts/vectors do NOT validate model quality."""

import copy
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from zotero_research.api import create_app
from zotero_research.settings import Settings, Vault, DEFAULT
from zotero_research.sources import SourceRegistry, IndexWorker
from zotero_research.scopes import ScopedRAG, ScopedHistory
from zotero_research.runtime import PluginWorkspace, ProfileRuntime, research_config
from thesis_research.store import ResearchStore
from thesis_research.retrieval import LocalLexicalSearch
from thesis_rag.embedding import EmbeddingConfigurationError


class MemoryVault:
    def __init__(self):
        self.values = {}

    def get_password(self, service, key):
        return self.values.get((service, key))

    def set_password(self, service, key, value):
        self.values[service, key] = value

    def delete_password(self, service, key):
        self.values.pop((service, key), None)


def record(path, key="ATTACH01", **kw):
    return dict(
        library_id=1,
        item_key="ITEM0001",
        attachment_key=key,
        path=str(path),
        title="合成测试资料",
        authors=["测试作者"],
        year="2026",
        abstract="元数据独有短语橙色轨道",
        tags=["实验"],
        collections=["COLLECT1"],
        collection_ancestors=[],
        **kw,
    )


def registry(tmp_path):
    r = SourceRegistry(tmp_path)
    r.authorize([{"library_id": 1}], True)
    return r


class FakeIndex:
    """No PDF parser or cloud provider; isolates atomic queue semantics."""

    def __init__(self):
        self.docs = {}
        self.calls = 0
        self.fail = False
        self.metadata = SimpleNamespace(get_document=lambda key: self.docs.get(key))

    def _require_embedding(self):
        if self.fail:
            raise EmbeddingConfigurationError("fixture missing key")

    def ingest_document(self, path, progress=None):
        from rag_chunking.docling_parser import file_sha256, stable_document_id

        self.calls += 1
        doc = stable_document_id(file_sha256(path))
        self.docs[doc] = {"status": "ready"}
        return {"document_id": doc}


def test_consent_queue_dedup_metadata_path_replacement_and_historical_version(tmp_path):
    r = SourceRegistry(tmp_path)
    p = tmp_path / "one.pdf"
    p.write_bytes(b"%PDF-1.7 synthetic first")
    with pytest.raises(ValueError):
        r.reconcile([record(p)])
    with pytest.raises(ValueError):
        r.authorize([{"library_id": 1}], False)
    r.authorize([{"library_id": 1}], True)
    r.reconcile([record(p), record(p)])
    index = FakeIndex()
    worker = IndexWorker(r, lambda: index)
    worker.process(r.next_job())
    assert index.calls == 1
    original = r.snapshot({"mode": "all"})
    r.save_scope("task-one", original)
    sid = r.rows()[0]["source_id"]
    old_doc = r.rows()[0]["document_id"]
    metadata = record(p)
    metadata["title"] = "修改标题"
    r.reconcile([metadata])
    r.poll_files()
    assert r.next_job() is None and index.calls == 1
    moved = tmp_path / "renamed.pdf"
    p.rename(moved)
    metadata["path"] = str(moved)
    r.reconcile([metadata])
    worker.process(r.next_job())
    assert index.calls == 1 and r.rows()[0]["document_id"] == old_doc
    moved.write_bytes(b"%PDF-1.7 synthetic replacement longer")
    r.poll_files()
    index.fail = True
    worker.process(r.next_job())
    assert (
        r.rows()[0]["document_id"] == old_doc
        and r.rows()[0]["status"] == "waiting_config"
    )
    r.poll_files()
    assert r.next_job() is None  # no automatic repeated paid retry
    r.retry(sid)
    index.fail = False
    worker.process(r.next_job())
    assert index.calls == 2 and r.rows()[0]["document_id"] != old_doc
    assert r.task_scope("task-one")["sources"][0]["document_id"] == old_doc
    r.reconcile([])
    assert not r.snapshot({"mode": "all"})["sources"]
    assert r.task_scope("task-one")["sources"][0]["document_id"] == old_doc
    assert moved.exists()
    with r.connect() as db:
        assert db.execute("SELECT count(*) FROM versions").fetchone()[0] == 2
    assert SourceRegistry(tmp_path).task_scope("task-one") == original


def test_authorized_collection_subtree_and_unavailable_is_not_ready(tmp_path):
    r = SourceRegistry(tmp_path)
    p = tmp_path / "missing.pdf"
    a = record(p)
    a["collections"] = ["CHILD001"]
    a["collection_ancestors"] = ["PARENT01"]
    r.authorize(
        [{"library_id": 1, "collection_key": "PARENT01", "include_children": False}],
        True,
    )
    r.reconcile([a])
    assert r.rows() == []
    r.authorize(
        [{"library_id": 1, "collection_key": "PARENT01", "include_children": True}],
        True,
    )
    r.reconcile([a])
    r.poll_files()
    snap = r.snapshot(
        {
            "mode": "collections",
            "collections": [
                {
                    "library_id": 1,
                    "collection_key": "PARENT01",
                    "include_children": True,
                }
            ],
        }
    )
    assert snap["coverage"]["unavailable"] == 1 and snap["sources"] == []
    assert len(snap["attachments"]) == 1
    assert not r.snapshot(
        {
            "mode": "collections",
            "collections": [{"library_id": 2, "collection_key": "PARENT01"}],
        }
    )["attachments"]


def test_reconcile_validates_entire_snapshot_before_exclusion(tmp_path):
    r = registry(tmp_path)
    p = tmp_path / "one.pdf"
    r.reconcile([record(p)])
    with pytest.raises(ValueError):
        r.reconcile([{"library_id": 1}])
    r.reconcile([record("relative.pdf")])
    assert r.rows(True)[0]["status"] == "unavailable"
    assert len(r.rows(True)) == 1


@pytest.mark.parametrize("filename", ["中文文献", "文章.pdf_1", "文献.PDF "])
def test_zotero_pdf_with_nonstandard_filename_is_recognized_by_content(
    tmp_path, filename
):
    r = registry(tmp_path)
    p = tmp_path / filename
    p.write_bytes(b"%PDF-1.7\nsynthetic PDF header")
    r.reconcile([record(p)])
    assert r.rows(True)[0]["path"] == str(p)


def test_non_pdf_content_skips_only_bad_attachment(tmp_path):
    r = registry(tmp_path)
    old = tmp_path / "original.pdf"
    old.write_bytes(b"%PDF-1.7 fixture")
    bad = tmp_path / "not-a-pdf.txt"
    bad.write_text("ordinary text")
    r.reconcile([record(old), record(bad, key="BADFILE")])
    states = {row["attachment_key"]: row["status"] for row in r.rows(True)}
    assert states == {"ATTACH01": "queued", "BADFILE": "unavailable"}


def test_revoking_all_scopes_preserves_history_and_original(tmp_path):
    r = registry(tmp_path)
    p = tmp_path / "one.pdf"
    p.write_bytes(b"%PDF-1.7 synthetic fixture")
    r.reconcile([record(p)])
    worker = IndexWorker(r, lambda: FakeIndex())
    worker.process(r.next_job())
    scope = r.snapshot({"mode": "all"})
    r.save_scope("saved-task", scope)
    assert scope["sources"]
    assert r.authorize([], False) is None
    assert r.authorization() is None and not r.rows(active=True)
    assert r.task_scope("saved-task") == scope and p.exists()


def test_pdf_selection_before_index_keeps_attachment_page_and_never_invents_chunk(
    tmp_path,
):
    r = registry(tmp_path)
    p = tmp_path / "missing.pdf"
    r.reconcile([record(p)])
    store = ResearchStore(tmp_path / "research.sqlite3")
    cid = store.create_conversation()
    chat = PluginWorkspace(
        SimpleNamespace(store=store, facade=SimpleNamespace(store=store))
    )
    scope = r.snapshot({"mode": "all"})
    q = chat._quote_for_scope(
        cid,
        {
            "source_type": "pdf",
            "text": "合成 PDF 选区",
            "library_id": 1,
            "attachment_key": "ATTACH01",
            "page_index": 2,
        },
        scope,
    )
    assert q["physical_page"] == 3 and q["document_id"] is None and "chunk_id" not in q
    with pytest.raises(Exception):
        chat._quote_for_scope(cid, q | {"attachment_key": "OUTSIDE1"}, scope)


@pytest.mark.parametrize("role", ["user", "assistant"])
def test_chat_selection_uses_saved_role_and_current_conversation(tmp_path, role):
    store = ResearchStore(tmp_path / "research.sqlite3")
    cid = store.create_conversation()
    chat = PluginWorkspace(
        SimpleNamespace(store=store, facade=SimpleNamespace(store=store))
    )
    mid = store.add_conversation_message(cid, role, "请解释时间组织与叙述视角。")
    selected = dict(
        conversation_id=cid,
        source_message_id=mid,
        text="时间组织与叙述视角",
        source_type="assistant" if role == "user" else "user",
    )
    result = chat._quote_for_scope(cid, selected, {"sources": []})
    assert result == selected | {"source_type": role}
    with pytest.raises(HTTPException) as error:
        chat._quote_for_scope(store.create_conversation(), selected, {"sources": []})
    assert error.value.status_code == 422
    with pytest.raises(HTTPException) as error:
        chat._quote_for_scope(
            cid, selected | {"text": "未出现过的内容"}, {"sources": []}
        )
    assert error.value.status_code == 422


def test_user_question_selection_preserves_literal_citation_numbers(tmp_path):
    store = ResearchStore(tmp_path / "research.sqlite3")
    cid = store.create_conversation()
    chat = PluginWorkspace(
        SimpleNamespace(store=store, facade=SimpleNamespace(store=store))
    )
    mid = store.add_conversation_message(
        cid, "user", "为什么 [1] 和 **[2]** 不是同一篇？"
    )
    selected = dict(
        conversation_id=cid, source_message_id=mid, text="[1]", source_type="user"
    )
    assert chat._quote_for_scope(cid, selected, {"sources": []}) == selected
    with pytest.raises(HTTPException) as error:
        chat._quote_for_scope(cid, selected | {"text": "[999]"}, {"sources": []})
    assert error.value.status_code == 422


def test_connections_keys_not_in_config_and_roles_snapshotted(tmp_path):
    vault = Vault("test", MemoryVault())
    settings = Settings(tmp_path, "test", vault)
    payload = copy.deepcopy(DEFAULT)
    payload["connections"][0]["api_key"] = "synthetic-private-test-value"
    data = settings.save(payload)
    assert data["connections"][0]["has_key"]
    assert "synthetic-private-test-value" not in settings.path.read_text()
    assert "api_key" not in json.dumps(data)
    first = settings.snapshot()
    payload["roles"]["main"]["model"] = "another-test-model"
    settings.save(payload)
    assert (
        first["main"]["model"] == "deepseek-flash"
        and settings.snapshot()["main"]["model"] == "another-test-model"
    )
    settings.bind_dimension(settings.identity(settings.read()), 1024)
    payload["roles"]["embedding"]["model"] = "different"
    with pytest.raises(ValueError):
        settings.save(payload)
    with pytest.raises(ValueError):
        settings.bind_dimension(settings.identity(settings.read()), 768)


def test_vault_no_plaintext_fallback_and_explicit_session(tmp_path):
    vault = Vault("test", MemoryVault())
    vault.backend = None
    with pytest.raises(ValueError):
        vault.put("key", "fixture")
    assert vault.put("key", "fixture", True) == "session"
    assert vault.get("key") == "fixture"
    vault.clear("key")
    assert vault.get("key") is None


@pytest.mark.parametrize("role", sorted(set(DEFAULT["roles"]) - {"memory"}))
def test_role_smokes_independent_endpoints_and_usage(tmp_path, monkeypatch, role):
    settings = Settings(tmp_path, "test", Vault("test", MemoryVault()))
    p = copy.deepcopy(DEFAULT)
    for c in p["connections"]:
        c["api_key"] = "synthetic-role-key"
    settings.save(p)
    requests = []

    def post(url, **kw):
        requests.append((url, kw["json"]))
        if role == "embedding":
            data = {
                "data": [
                    {"index": 1, "embedding": [0.0, 1.0]},
                    {"index": 0, "embedding": [1.0, 0.0]},
                ],
                "usage": {"total_tokens": 4},
            }
        elif role == "rerank":
            data = {
                "results": [
                    {"index": 1, "relevance_score": 0.1},
                    {"index": 0, "relevance_score": 0.9},
                ],
                "meta": {"tokens": {"input_tokens": 12, "output_tokens": 0}},
            }
        elif role == "main":
            data = {
                "choices": [
                    {
                        "message": {
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "fixture-call",
                                    "type": "function",
                                    "function": {
                                        "name": "zra_connection_check",
                                        "arguments": '{"ok":true}',
                                    },
                                }
                            ],
                        }
                    }
                ],
                "usage": {"prompt_tokens": 4, "completion_tokens": 3},
            }
        else:
            data = {
                "choices": [
                    {
                        "message": {
                            "content": '{"ok":true}' if role == "memory" else "连接成功"
                        }
                    }
                ],
                "usage": {"prompt_tokens": 4, "completion_tokens": 3},
            }
        return httpx.Response(200, json=data)

    monkeypatch.setattr(httpx, "post", post)
    result = settings.test_role(role)
    assert result["ok"] and len(requests) == 1 and result["usage"]
    assert requests[0][0].endswith(
        {"embedding": "/embeddings", "rerank": "/rerank"}.get(role, "/chat/completions")
    )
    if role == "rerank":
        assert result["scores"] == [0.9, 0.1]


def test_role_auth_error_does_not_retry_or_echo_credentials(tmp_path, monkeypatch):
    settings = Settings(tmp_path, "test", Vault("test", MemoryVault()))
    p = copy.deepcopy(DEFAULT)
    p["connections"][0]["api_key"] = "synthetic-secret"
    settings.save(p)
    seen = []

    def post(*args, **kw):
        seen.append(1)
        return httpx.Response(401, text="synthetic-secret")

    monkeypatch.setattr(httpx, "post", post)
    result = settings.test_role("main")
    assert result["error"].startswith("HTTP 401") and len(seen) == 1
    assert "secret" not in str(result)


def test_scope_filters_actual_chroma_bm25_metadata_and_direct_reads_before_limit(
    tmp_path,
):
    from test_rag import config, KeywordEmbedding, sample_chunks
    from thesis_rag.service import RAGService

    rag = RAGService(config(tmp_path), embedding=KeywordEmbedding())
    for name in ["allowed", "outside"]:
        folder = tmp_path / name
        folder.mkdir()
        rows = sample_chunks()
        for row in rows:
            row["document_id"] = "doc_" + name
            row["chunk_id"] = row["chunk_id"].replace("doc_test", "doc_" + name)
            for key in ("prev_chunk_id", "next_chunk_id"):
                if row[key]:
                    row[key] = row[key].replace("doc_test", "doc_" + name)
            row["source_sha256"] = ("a" if name == "allowed" else "b") * 64
        (folder / "chunks.jsonl").write_text(
            "\n".join(json.dumps(r) for r in rows), encoding="utf-8"
        )
        (folder / "tables.jsonl").write_text(
            json.dumps(
                {
                    "table_id": name + "_table",
                    "document_id": "doc_" + name,
                    "pages": [1],
                    "markdown": "| test |",
                }
            ),
            encoding="utf-8",
        )
        (folder / "images.jsonl").write_text(
            json.dumps(
                {
                    "image_id": name + "_image",
                    "document_id": "doc_" + name,
                    "pages": [1],
                    "file_path": str(folder / "image.png"),
                }
            ),
            encoding="utf-8",
        )
        rag.ingest_prechunked(folder / "chunks.jsonl")
    src = {
        "source_id": "s1",
        "document_id": "doc_allowed",
        "path": str(tmp_path / "actual.pdf"),
        "sha256": "a" * 64,
        "attachment_key": "ATTACH01",
        "metadata": record(tmp_path / "actual.pdf"),
    }
    scoped = ScopedRAG(
        rag,
        {"sources": [src], "coverage": {"total": 1, "ready": 1}},
        KeywordEmbedding(),
    )
    assert {r["document_id"] for r in scoped.search("内因果", 1)} == {"doc_allowed"}
    lex = LocalLexicalSearch(scoped)
    assert {r["document_id"] for r in lex.search("内因果", 1)} == {"doc_allowed"}
    assert lex.metadata_search("橙色轨道", 1)[0]["document_id"] == "doc_allowed"
    for method, key in [
        ("get_chunk", "doc_outside_chunk_0000"),
        ("get_table", "outside_table"),
        ("get_image", "outside_image"),
    ]:
        assert getattr(scoped, method)(key) is None
    assert scoped.get_document_chunks("doc_outside") == []
    assert scoped.get_neighbors("doc_outside_chunk_0000", 1, 1) == []
    assert scoped.get_chunk("doc_allowed_chunk_0000")["document_name"] == "合成测试资料"
    store = ResearchStore(tmp_path / "research.sqlite3")
    cid = store.create_conversation()
    store.add_conversation_message(
        cid, "assistant", "范围外结论", source_chunk_ids=["doc_outside_chunk_0000"]
    )
    filtered = ScopedHistory(store, scoped).conversation_messages(cid)
    assert (
        filtered[0]["content"] == "范围外结论"
        and filtered[0]["source_chunk_ids"] == ["doc_outside_chunk_0000"]
    )  # Historical context stays intact; ScopedRAG continues to enforce evidence authorization.
    assert store.conversation_messages(cid)[0]["content"] == "范围外结论"
    empty = ScopedRAG(rag, {"sources": [], "coverage": {}}, KeywordEmbedding())
    assert empty.search("内因果", 5) == []


def test_new_api_auth_stream_idempotency_reconnect_and_isolated_paths(
    tmp_path, monkeypatch
):
    from test_chat_workspace import fixture_service

    monkeypatch.setenv("ZRA_HOME", str(tmp_path / "runtime"))
    monkeypatch.setattr(IndexWorker, "start", lambda self: None)
    runtimes = []
    services = []

    def factory(directory, ns):
        rt = ProfileRuntime(directory, ns)
        service = fixture_service(directory)
        rt.settings.vault = Vault(ns, MemoryVault())
        p = copy.deepcopy(DEFAULT)
        p["connections"][0]["api_key"] = "synthetic-test-key"
        p["roles"]["main"]["model"] = service.config.agent_model
        p["chat_models"] = [
            {
                "id": "fixture-main",
                "name": "Fixture",
                "connection": "deepseek",
                "model": service.config.agent_model,
                "context_window": 1_000_000,
                "max_output_tokens": 32_000,
            }
        ]
        rt.settings.save(p)
        rt.registry.authorize([{"library_id": 1}], True)
        rt.store = service.store
        rt.service = lambda roles, scope, **kwargs: service
        rt.facade.store = rt.store
        rt.chat = PluginWorkspace(rt)
        runtimes.append(rt)
        services.append(service)
        return rt

    app = create_app("test-pairing", factory)
    headers = {"Authorization": "Bearer test-pairing"}
    with TestClient(app) as client:
        assert client.get("/v1/health").status_code == 401
        assert (
            client.get(
                "/v1/health", headers=headers | {"Origin": "https://hostile.invalid"}
            ).status_code
            == 403
        )
        assert (
            client.get(
                "/v1/health", headers=headers | {"Host": "hostile.invalid"}
            ).status_code
            == 403
        )
        health = client.get("/v1/health", headers=headers).json()
        assert (
            health["service"] == "zotero-research-agent"
            and "model_connections_v1" in health["capabilities"]
        )
        prefix = "/v1/test-profile/conversations"
        cid = client.post(prefix, headers=headers).json()["id"]
        body = {
            "question": "直接回答",
            "model": services[0].config.agent_model,
            "request_id": "same-request-001",
            "scope": {"mode": "all"},
        }
        task = client.post(
            prefix + "/" + cid + "/tasks", headers=headers, json=body
        ).json()
        duplicate = client.post(
            prefix + "/" + cid + "/tasks", headers=headers, json=body
        ).json()
        assert duplicate["task_id"] == task["task_id"] and not duplicate["created"]
        path = prefix + "/" + cid + "/tasks/" + task["task_id"] + "/events"
        with client.stream("GET", path, headers=headers) as response:
            lines = list(response.iter_lines())
        assert any("completed" in x for x in lines), lines
        assert "内部推理" not in "".join(lines)
        before = services[0].get_task(task["task_id"])["prompt_tokens"]
        client.get(path, headers=headers)
        assert services[0].get_task(task["task_id"])["prompt_tokens"] == before
        messages = client.get(prefix + "/" + cid, headers=headers).json()["messages"]
        assert len(messages) == 2 and messages[-1]["status"] == "completed"
        assert (
            runtimes[0].registry.task_scope(task["task_id"])["coverage"]["total"] == 0
        )
        assert (
            client.post("/v1/other-profile/conversations", headers=headers).json()["id"]
            != cid
        )
        assert (
            client.get(
                "/v1/other-profile/conversations/" + cid, headers=headers
            ).status_code
            == 404
        )
    restarted = ResearchStore(runtimes[0].directory / "research.sqlite3")
    assert len(restarted.conversation_messages(cid)) == 2


def test_safety_settings_preserved(tmp_path):
    settings = Settings(tmp_path, "test", Vault("test", MemoryVault()))
    cfg = research_config(tmp_path, settings.snapshot())
    assert (
        cfg.token_limit,
        cfg.model_call_limit,
        cfg.time_limit_seconds,
        cfg.tool_batch_limit,
    ) == (None, 100, 1800, 10)
    assert (
        cfg.retrieval_warning_at,
        cfg.retrieval_call_limit,
        cfg.no_progress_limit,
        cfg.failed_round_limit,
    ) == (100, 200, 20, 3)


def test_plugin_conversation_delete_is_scoped_atomic_and_preserves_records(
    tmp_path, monkeypatch
):
    from test_chat_workspace import fixture_service
    from thesis_research.workspace import ChatWorkspace

    monkeypatch.setenv("ZRA_HOME", str(tmp_path / "runtime"))
    profiles = {}

    def factory(directory, ns):
        service = fixture_service(directory)
        rt = SimpleNamespace(
            store=service.store,
            chat=ChatWorkspace(service),
            settings=SimpleNamespace(snapshot=lambda: {"main": {"model": "fixture"}}),
            worker=SimpleNamespace(close=lambda: None),
        )
        profiles[ns] = rt
        return rt

    headers = {"Authorization": "Bearer test-delete"}
    with TestClient(create_app("test-delete", factory)) as client:
        path = "/v1/delete-test/conversations"
        cid = client.post(path, headers=headers).json()["id"]
        store = profiles["delete-test"].store
        mid = store.add_conversation_message(cid, "user", "Retain original saved text")
        task, reply, _ = store.prepare_chat_turn(
            cid, "Running question", "fixture", "delete-test-request", None
        )
        assert client.delete(path + "/" + cid, headers=headers).status_code == 409
        assert store.get_conversation(cid)["archived_at"] is None
        assert (
            client.delete(
                "/v1/other-profile/conversations/" + cid, headers=headers
            ).status_code
            == 404
        )
        store.finish_chat_turn(
            task, reply, "completed", "agent_finished", "Saved answer", "", [], ""
        )
        assert client.delete(path + "/" + cid, headers=headers).status_code == 200
        assert (
            client.delete(path + "/" + cid, headers=headers).status_code == 200
        )  # retry is safe
        assert client.get(path + "/" + cid, headers=headers).status_code == 404
        assert not client.get(path, headers=headers).json()["conversations"]
        assert store.get_conversation(cid)["archived_at"]
        assert store.conversation_messages(cid)[0]["message_id"] == mid
        assert store.get_task(task)["result"] == "Saved answer"
        with pytest.raises(KeyError):
            store.prepare_chat_turn(
                cid, "Cannot revive", "fixture", "deleted-retry-task", None
            )
