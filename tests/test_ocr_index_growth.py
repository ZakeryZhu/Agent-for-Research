import json
import sqlite3
from pathlib import Path

import pytest
from pypdf import PdfReader, PdfWriter
from test_native_first_processing import add
from test_staged_index import runtime
from thesis_rag import index_maintenance
from thesis_rag.index_maintenance import recover
from thesis_rag.metadata import MetadataStore, decode_fragments, encode_fragments
from zotero_research.indexing import create_fts
from zotero_research.document_processing import cache_root
from zotero_research.paths import atomic_json
from zotero_research.pdf_job import PdfPaused
from zotero_research.stages import StageRegistry


def scan(rt, tmp_path, count=5):
    pdf = tmp_path / "scan.pdf"
    scan_page = PdfReader(Path(__file__).parent / "mac_fixtures/scan.pdf").pages[0]
    writer = PdfWriter()
    for _ in range(count):
        writer.add_page(scan_page)
    writer.write(pdf)
    rt.registry.pause("vector", True)
    row = add(rt, pdf)
    rt.registry.control_ocr("local", False, True)
    return row, cache_root(rt.directory, row["sha256"])


def result(n):
    return {"elements": [{"text": f"Readable OCR evidence on physical page {n}."}]}


def test_local_pause_restart_and_cached_final_checkpoint(tmp_path, monkeypatch):
    rt = runtime(tmp_path, monkeypatch)
    row, root = scan(rt, tmp_path)
    worker = rt.worker.enhancement
    meta = rt.base_rag().metadata
    calls = []

    def page(func, args, cancelled):
        _, n, dest, _ = args
        calls.append(n)
        if calls == [1, 2, 3]:
            raise PdfPaused()
        dest.mkdir(parents=True, exist_ok=True)
        atomic_json(dest / "result.json", result(n))

    monkeypatch.setattr(worker.process, "run", page)
    worker.run(rt.registry.claim_enhancement())
    assert (root / "local/2/result.json").is_file()
    assert not meta.list_documents()
    assert rt.registry.enhancement_status()[row["source_id"]]["status"] == "queued"
    worker.run(rt.registry.claim_enhancement())
    assert calls == [1, 2, 3, 3, 4, 5]
    [doc] = meta.list_documents()
    assert rt.registry.rows(True)[0]["text_id"] == doc["document_id"]
    chunks = meta.get_document_chunks(doc["document_id"])
    assert {p for c in chunks for p in c["pages"]} == set(range(1, 6))

    # Simulate an exit after the last checkpoint, before the final status update.
    with rt.registry.connect() as db:
        db.execute("UPDATE enhancement_jobs SET status='running'")
    worker.registry = StageRegistry(rt.directory)
    worker.run(worker.registry.claim_enhancement())
    assert worker.registry.enhancement_status()[row["source_id"]]["status"] == "done"
    assert calls == [1, 2, 3, 3, 4, 5]
    assert meta.list_documents() == [doc]
    assert meta.get_document_chunks(doc["document_id"]) == chunks


def test_only_terminal_failure_publishes_recoverable_pages(tmp_path, monkeypatch):
    rt = runtime(tmp_path, monkeypatch)
    row, root = scan(rt, tmp_path)
    worker = rt.worker.enhancement
    meta = rt.base_rag().metadata

    def page(func, args, cancelled):
        _, n, dest, _ = args
        if n == 4:
            raise ValueError("unreadable page")
        dest.mkdir(parents=True, exist_ok=True)
        atomic_json(dest / "result.json", result(n))

    monkeypatch.setattr(worker.process, "run", page)
    for attempt in range(3):
        with rt.registry.connect() as db:
            db.execute("UPDATE enhancement_jobs SET retry_at=0")
        worker.run(rt.registry.claim_enhancement())
        assert len(meta.list_documents()) == int(attempt == 2)
        assert rt.registry.status()[0]["ocr_completed"] == 3
    assert rt.registry.enhancement_status()[row["source_id"]]["status"] == "failed"
    assert json.loads(rt.registry.rows(True)[0]["text_info"])["quick_pages"] == [
        1,
        2,
        3,
    ]
    assert (root / "local/3/result.json").is_file()


def test_exact_fragment_deduplication_preserves_differences_and_legacy_rows():
    text = "On the same page 原文" * 100
    fragments = [
        dict(
            text=text, raw_text=text, normalized_text=text, pages=[1], bboxes=[{"l": 2}]
        ),
        dict(text="a", raw_text="Ａ", normalized_text="a", pages=[2]),
        dict(text="partial"),
    ]
    old = json.dumps(fragments, ensure_ascii=False)
    new = encode_fragments(fragments)
    assert len(new) < len(old) / 2
    assert decode_fragments(new) == decode_fragments(old) == fragments


def old_index(rt, tmp_path, pages):
    row, root = scan(rt, tmp_path, pages)
    native = json.loads((root / "native.json").read_text("utf8"))
    data = {}
    docs = []
    for n in range(1, pages + 1):
        data[str(n)] = dict(
            result(n), tables=[{"markdown": "table"}], images=[{"status": "saved"}]
        )
        rt.worker.enhancement.publish_pages(row, native, data)
        doc = rt.registry.rows(True)[0]["text_id"]
        create_fts(rt.base_rag(), doc)
        docs.append(doc)
    return docs


def test_offline_copy_protects_all_references_and_preserves_lookup(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    docs = old_index(rt, tmp_path, 9)
    rag = rt.base_rag()
    assert len(set(docs)) == 9
    # The initial version and the current edition must also survive.
    rt.registry.save_scope("old", {"sources": [{"document_id": docs[1]}]})
    with rt.registry.connect() as db:
        db.execute("UPDATE attachments SET fast_id=?,lexical_id=?", (docs[4], docs[5]))
    with sqlite3.connect(rt.directory / "research.sqlite3") as db:
        db.execute(
            "INSERT INTO research_tasks(task_id,question,mode,route_reason,status,model) VALUES ('t','q','RAG','r','completed','test')"
        )
        db.execute(
            "INSERT INTO evidence(evidence_id,task_id,chunk_id,relevance,nature,verification) VALUES ('e','t',?,'r','hypothesis','chunk_matched')",
            (docs[2] + "_chunk_0000",),
        )
        db.execute(
            "INSERT INTO read_chunks(task_id,chunk_id) VALUES ('t',?)",
            (docs[6] + "_chunk_0000",),
        )
    rag.collection.upsert(
        ids=[docs[3] + "_chunk_0000"],
        embeddings=[[1.0, 0.0]],
        metadatas=[{"document_id": docs[3]}],
    )
    output = tmp_path / "recovered.db"
    preview = recover(rt.directory)
    assert preview["unused_editions"] == 1
    assert preview["unused_chunks"] == len(rag.metadata.get_document_chunks(docs[7]))
    assert not output.exists()
    actual = recover(rt.directory, output)
    assert actual["copy_bytes"] == output.stat().st_size
    assert len(rag.metadata.list_documents()) == 9
    recovered = MetadataStore(output)
    assert not recovered.get_document(docs[7])
    for d in set(docs) - {docs[7]}:
        assert recovered.get_document_chunks(d) == rag.metadata.get_document_chunks(d)
        assert recovered.list_images(d) == rag.metadata.list_images(d)
        assert recovered.list_tables(d) == rag.metadata.list_tables(d)
    with recovered.connect() as db:
        assert {
            r[0]
            for r in db.execute(
                "SELECT document_id FROM plugin_fts WHERE plugin_fts MATCH 'evidence'"
            )
        } == set(docs) - {docs[7]}
        assert not db.execute(
            "SELECT 1 FROM plugin_fts_commits WHERE document_id=?", (docs[7],)
        ).fetchone()
    with pytest.raises(ValueError, match="new file"):
        recover(rt.directory, output)
    with pytest.raises(ValueError, match="outside"):
        recover(rt.directory, rt.directory / "corpus/new.db")


def test_offline_copy_rejects_concurrent_writes_or_unknown_schema(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    old_index(rt, tmp_path, 3)
    output = tmp_path / "copy.db"
    copy_index = index_maintenance.copy_index

    def change(*args):
        copy_index(*args)
        rt.registry.save_scope("new", {"sources": []})

    monkeypatch.setattr(index_maintenance, "copy_index", change)
    with pytest.raises(ValueError, match="changed during copy"):
        recover(rt.directory, output)
    assert not output.exists()
    with rt.base_rag().metadata.connect() as db:
        db.execute("CREATE TABLE future_data (id)")
    with pytest.raises(ValueError, match="schema"):
        recover(rt.directory, output)
    assert not output.exists()
