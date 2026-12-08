import json
from unittest.mock import patch

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from rag_chunking.docling_parser import file_sha256
from zotero_research.channels import catalogue_id
from zotero_research.pdf_pages import (
    QUICK_TEXT_REVISION,
    VERSION,
    classify,
    quick_page_texts,
)
from zotero_research.stages import StageRegistry
from thesis_research.retrieval import RetrievalAdapter
from test_staged_index import runtime


def make_fixture(path, text=None):
    writer = PdfWriter()
    page = writer.add_blank_page(400, 500)
    if text:
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {
                NameObject("/Font"): DictionaryObject(
                    {NameObject("/F1"): writer._add_object(font)}
                )
            }
        )
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 40 430 Td (" + text.encode("ascii") + b") Tj ET")
        page[NameObject("/Contents")] = writer._add_object(stream)
    writer.add_blank_page(400, 500)
    writer.write(path)


def test_old_damaged_page_cache_is_searchable_without_vectors_or_ocr(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    r = rt.registry
    r.pause("all", True)
    pdf = tmp_path / "sample.pdf"
    make_fixture(pdf)
    digest = file_sha256(pdf)
    r.reconcile(
        [
            dict(
                library_id=1,
                item_key="ITEM",
                attachment_key="PDF",
                path=str(pdf),
                title="文本阅读",
            )
        ]
    )
    text = (
        "译者的叙事声\n音保留了原作中的节奏\x82复杂的地理意象也得到了保留\x82通感\x82"
        * 5
    )
    assert classify(text, False, True) == "damaged"
    with r.connect() as db:
        db.executemany(
            "INSERT INTO pdf_pages(digest,config,page,kind,native) VALUES(?,?,?,?,?)",
            [(digest, VERSION, 1, "damaged", text), (digest, VERSION, 2, "blank", "")],
        )
    snap = r.snapshot({"mode": "all"})
    snap["task_id"] = "actual-read"
    r.save_scope(snap["task_id"], snap)
    rag = rt.service(rt.settings.snapshot(), snap).rag
    key = catalogue_id(snap["attachments"][0])
    found = RetrievalAdapter(rag).search("叙事声音", 3, key)
    assert found and all(row["pages"] == [1] for row in found)
    assert any(
        "叙事声音" in "".join(row["text"].split()) and "\x82" not in row["text"]
        for row in found
    )
    assert found[0]["literal_matches"] > 0
    assert all(
        not row["literal_matches"] for row in rag.quick_hits(key, "节奏复杂", 3)
    )  # A damaged gap is not a line wrap.
    assert rag.quick_hits(
        key, "通感", 3
    )  # Preserve even short spans between damaged glyphs.
    assert rag.document_read_note(key)["status"] == "partial_text"
    assert r.task_scope("actual-read")["read_ranges"][key]["partial_pages"] == [1]
    assert rt.source("actual-read", found[0]["chunk_id"])["pages"] == [1]
    assert r.controls()["pdf_paused"] and r.controls()["vector_paused"]
    assert rt.base_rag().collection.count() == 0 and file_sha256(pdf) == digest
    with r.connect() as db:
        assert db.execute("SELECT count(*) FROM index_usage").fetchone()[0] == 0


def test_second_decoder_recovers_same_physical_page_and_reports_blank_page(tmp_path):
    pdf = tmp_path / "secondary.pdf"
    make_fixture(pdf, "Lexical evidence on this page")
    plan = [
        dict(page=1, kind="damaged", native="\ufffd\ufffd(cid:9)", ocr=None),
        dict(page=2, kind="regions", native="", ocr=None),
    ]
    reopened = list(quick_page_texts(pdf, plan))
    assert reopened[0][2] == "reopened" and "Lexical evidence" in "".join(
        reopened[0][1]
    )
    # The other branch covers a page where neither PDFium handle decodes the glyphs.
    with patch("zotero_research.pdf_pages._retry_page", return_value=("", True)):
        pages = list(quick_page_texts(pdf, plan))
    assert pages[0][0] == 1 and pages[0][2] == "alternate"
    assert "Lexical evidence on this page" in "".join(pages[0][1])
    assert pages[1] == (2, [], "awaiting_text")


def test_empty_read_carries_status_not_a_claim_about_text_layer(tmp_path, monkeypatch):
    rt = runtime(tmp_path, monkeypatch)
    r = rt.registry
    r.pause("all", True)
    pdf = tmp_path / "blank.pdf"
    make_fixture(pdf)
    r.reconcile(
        [
            dict(
                library_id=1,
                item_key="ITEM",
                attachment_key="SCAN",
                path=str(pdf),
                title="扫描测试",
            )
        ]
    )
    snap = r.snapshot({"mode": "all"})
    snap["task_id"] = "empty-read"
    r.save_scope(snap["task_id"], snap)
    rag = rt.service(rt.settings.snapshot(), snap).rag
    key = catalogue_id(snap["attachments"][0])
    assert rag.quick_hits(key, "文本", 3) == [] and rag.get_document_chunks(key) == []
    assert rag.document_read_note(key)["status"] == "text_unavailable"
    assert r.task_scope("empty-read")["read_ranges"][key]["pages"] == []


def test_global_empty_search_verifies_scoped_title_candidates_and_bounds_new_reads(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    r = rt.registry
    r.pause("all", True)
    records = []
    for i in range(5):
        path = tmp_path / f"paper{i}.pdf"
        make_fixture(path, f"Lumen passage from paper {i}")
        records.append(
            dict(
                library_id=1,
                item_key=f"ITEM{i}",
                attachment_key=f"PDF{i}",
                path=str(path),
                title=f"Lumen {i}",
                collections=["inside"] if i < 4 else ["outside"],
            )
        )
    r.reconcile(records)
    snap = r.snapshot(
        {
            "mode": "collections",
            "collections": [{"library_id": 1, "collection_key": "inside"}],
        }
    )
    snap["task_id"] = "bounded-read"
    r.save_scope(snap["task_id"], snap)
    rag = rt.service(rt.settings.snapshot(), snap).rag
    adapter = RetrievalAdapter(rag)
    hits = adapter.search("Lumen", 5)
    assert hits and all(row["pages"] == [1] and "Lumen" in row["text"] for row in hits)
    assert len(r.task_scope("bounded-read")["read_ranges"]) <= 3
    assert not any("paper4" in row["source_path"] for row in hits)
    assert len(adapter.search("Lumen", 5)) <= 5
    assert (
        len(r.task_scope("bounded-read")["read_ranges"]) <= 3
        and rt.base_rag().collection.count() == 0
    )
    assert (
        adapter.search("unrelated", 5) == []
    )  # No clue cannot trigger a whole-library read.


def test_migration_refreshes_only_incomplete_legacy_fast_pointer(tmp_path, monkeypatch):
    rt = runtime(tmp_path, monkeypatch)
    r = rt.registry
    pdf = tmp_path / "doc.pdf"
    make_fixture(pdf)
    r.reconcile(
        [
            dict(
                library_id=1,
                item_key="ITEM",
                attachment_key="OLD",
                path=str(pdf),
                title="历史附件",
            ),
            dict(
                library_id=1,
                item_key="ITEM2",
                attachment_key="FORMAL",
                path=str(pdf),
                title="已正式入库",
            ),
        ]
    )
    digest = file_sha256(pdf)
    old_info = json.dumps({"quick_pages": [1], "page_count": 2})
    with r.connect() as db:
        db.execute(
            "UPDATE attachments SET sha256=?,fast_id='old-fast',fast_pages=? WHERE attachment_key='OLD'",
            (digest, old_info),
        )
        db.execute(
            "UPDATE attachments SET text_id='formal',lexical_id='formal',vector_id='formal',document_id='formal' WHERE attachment_key='FORMAL'"
        )
        db.execute(
            "INSERT INTO pdf_pages(digest,config,page,kind,native) VALUES(?,?,2,'damaged','readable')",
            (digest, VERSION),
        )
    old = r.snapshot({"mode": "all"})
    r.save_scope("old-task", old)
    reopened = StageRegistry(rt.directory)
    rows = {r["attachment_key"]: r for r in reopened.rows(True)}
    assert (
        rows["OLD"]["fast_id"] == "old-fast" and rows["FORMAL"]["vector_id"] == "formal"
    )
    pending = reopened.snapshot({"mode": "all"})
    assert next(r for r in pending["attachments"] if r["attachment_key"] == "OLD")[
        "refresh_fast_text"
    ]
    assert any(
        r["document_id"] == "old-fast"
        for r in reopened.task_scope("old-task")["sources"]
    )
    with reopened.connect() as db:
        current = json.dumps(
            {
                "quick_pages": [1],
                "page_count": 2,
                "quick_text_revision": QUICK_TEXT_REVISION,
            }
        )
        db.execute(
            "UPDATE attachments SET fast_id='refreshed',fast_pages=? WHERE attachment_key='OLD'",
            (current,),
        )
    assert any(
        r["fast_id"] == "refreshed" for r in StageRegistry(rt.directory).rows(True)
    )


def test_global_search_verifies_native_phrase_when_semantic_results_are_only_approximate(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    r = rt.registry
    r.pause("all", True)
    pdf = tmp_path / "other.pdf"
    make_fixture(pdf, "A verified passage about Lumen.")
    r.reconcile(
        [
            dict(
                library_id=1,
                item_key="ITEM",
                attachment_key="PDF",
                path=str(pdf),
                title="另一个标题",
            )
        ]
    )
    snap = r.snapshot({"mode": "all"})
    record = snap["attachments"][0]
    snap["native_matches"] = [
        {"source_id": record["source_id"], "excerpt": "about Lumen", "phrase_hit": True}
    ]
    rag = rt.service(rt.settings.snapshot(), snap).rag
    adapter = RetrievalAdapter(rag)
    semantic = {
        "chunk_id": "semantic-neighbor",
        "score": 0.8,
        "score_semantics": "similarity",
        "text": "Another topic.",
    }
    with patch.object(rag, "search", return_value=[semantic]):
        hits = adapter.search("Lumen是什么？", 2)
    assert [
        (h["retrieval_method"], h["chunk_id"] == semantic["chunk_id"]) for h in hits
    ] == [("pdf_text", False), ("hybrid_rrf", True)]
    assert (
        hits[0]["pages"] == [1]
        and hits[0]["literal_matches"] > 0
        and "Lumen" in hits[0]["text"]
    )
    # A confirmed body-text hit may keep the normal ranking without opening more PDFs.
    with (
        patch.object(
            rag, "search", return_value=[semantic | {"text": "A discussion of Lumen."}]
        ),
        patch.object(
            rag,
            "read_matching_candidates",
            side_effect=AssertionError("Unnecessary PDF scan"),
        ),
    ):
        assert adapter.search("Lumen是什么？", 2)[0]["chunk_id"] == semantic["chunk_id"]


def test_partial_legacy_read_is_extended_without_breaking_its_original_citations(
    tmp_path, monkeypatch
):
    from zotero_research.indexing import store_text
    from zotero_research.pdf_pages import fast_chunks

    rt = runtime(tmp_path, monkeypatch)
    r = rt.registry
    r.pause("all", True)
    pdf = tmp_path / "two-pages.pdf"
    make_fixture(pdf)
    digest = file_sha256(pdf)
    r.reconcile(
        [
            dict(
                library_id=1,
                item_key="ITEM",
                attachment_key="LEGACY",
                path=str(pdf),
                title="历史版本",
            )
        ]
    )
    old_plan = [
        dict(page=1, kind="native", native="First verified page.", ocr=None),
        dict(page=2, kind="blank", native="", ocr=None),
    ]
    chunks, old_id, _ = fast_chunks(pdf, digest, old_plan)
    store_text(rt.base_rag(), chunks)
    body = "不同的论文也能找到冷门术语\x82这是一段实际的证据文字\x82" * 4
    with r.connect() as db:
        db.execute(
            "UPDATE attachments SET sha256=?,fast_id=?,fast_pages=?",
            (digest, old_id, json.dumps({"quick_pages": [1], "page_count": 2})),
        )
        db.executemany(
            "INSERT INTO pdf_pages(digest,config,page,kind,native) VALUES(?,?,?,?,?)",
            [
                (digest, VERSION, 1, "native", "First verified page."),
                (digest, VERSION, 2, "damaged", body),
            ],
        )
    r.save_scope("old-research", r.snapshot({"mode": "all"}))
    snap = r.snapshot({"mode": "all"})
    snap["task_id"] = "new-research"
    r.save_scope(snap["task_id"], snap)
    rag = rt.service(rt.settings.snapshot(), snap).rag
    hits = RetrievalAdapter(rag).search("冷门术语", 3, old_id)
    assert hits and hits[0]["document_id"] != old_id and 2 in hits[0]["pages"]
    assert rt.source("old-research", chunks[0]["chunk_id"])["pages"] == [1]
    assert 2 in rt.source("new-research", hits[0]["chunk_id"])["pages"]
    assert r.task_scope("new-research")["coverage"]["text_ready"] == 1
