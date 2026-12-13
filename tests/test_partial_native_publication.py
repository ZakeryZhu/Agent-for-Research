import json
from unittest.mock import patch

from pypdf import PdfWriter
from rag_chunking.docling_parser import file_sha256
from test_staged_index import runtime
from thesis_research.retrieval import RetrievalAdapter
from zotero_research import document_processing
from zotero_research.channels import catalogue_id
from zotero_research.document_processing import assemble, native_pages
from zotero_research.pdf_pages import QUICK_TEXT_REVISION, VERSION, classify


PROSE = "通感话语呈两两互通的生成规律。不同感觉之间可以发生双向的相互作用。"
BROKEN = (PROSE + "\x82本觉感受\x82通觉特征\x82") * 5


def seed(rt, tmp_path):
    pdf = tmp_path / "partial.pdf"
    writer = PdfWriter()
    for _ in range(3):
        writer.add_blank_page(400, 500)
    writer.write(pdf)
    digest = file_sha256(pdf)
    rt.registry.reconcile(
        [dict(library_id=1, item_key="ITEM", attachment_key="PDF", path=str(pdf))]
    )
    plan = [
        dict(
            page=1,
            kind="native",
            native="Verified introduction to the paper.",
            ocr=None,
        ),
        dict(page=2, kind="damaged", native=BROKEN, ocr=None),
        dict(page=3, kind="blank", native="", ocr=None),
    ]
    assert classify(BROKEN, False, True) == "damaged"
    with rt.registry.connect() as db:
        db.executemany(
            "INSERT INTO pdf_pages(digest,config,page,kind,native) VALUES(?,?,?,?,?)",
            [(digest, VERSION, p["page"], p["kind"], p["native"]) for p in plan],
        )
    return pdf, digest, plan


def test_formal_publication_keeps_partial_prose_and_marks_exact_quote_gaps(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    pdf, digest, plan = seed(rt, tmp_path)
    rt.worker.process(rt.registry.claim(False))
    row = rt.registry.rows(True)[0]
    info = json.loads(row["text_info"])
    assert info["quick_pages"] == [1, 2]
    assert info["partial_pages"] == [2] and info["pending_pages"] == [2]
    assert info["native_text_revision"] == document_processing.NATIVE_TEXT_REVISION
    chunks = rt.base_rag().metadata.get_document_chunks(row["text_id"])
    fragments = [f for c in chunks for f in c["source_fragments"] if f["pages"] == [2]]
    assert any(PROSE in f["normalized_text"] for f in fragments)
    assert all("\x82" not in f["normalized_text"] for f in fragments)
    assert all(f["quality_flags"][0]["code"] == "partial_pdf_text" for f in fragments)
    assert not any("本觉感受通觉特征" in f["normalized_text"] for f in fragments)
    assert rt.registry.claim_enhancement() is None
    assert file_sha256(pdf) == digest

    # Successful OCR can replace the incomplete text; failed/short OCR cannot
    # silently erase it or upgrade its quality to a complete transcription.
    pages, pending = native_pages(pdf, plan)
    enhanced = {"2": {"elements": [{"text": "Only a short caption."}]}}
    _, _, incomplete, _, _ = assemble(pdf, digest, pages, pending, enhanced)
    assert incomplete["partial_pages"] == [2] and incomplete["pending_pages"] == [2]
    enhanced["2"] = {"elements": [{"text": PROSE * 10}]}
    _, _, complete, _, _ = assemble(pdf, digest, pages, pending, enhanced)
    assert complete["partial_pages"] == []


def test_existing_native_index_recovers_on_read_without_rewriting_old_evidence(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    pdf, digest, _ = seed(rt, tmp_path)
    r = rt.registry

    def legacy_pages(*args):
        pages, pending = native_pages(*args)
        for page in pages.values():
            page.pop("native_text_revision")
            if page.pop("partial_text"):
                page.update(elements=[], native_usable=False)
        return pages, pending

    with patch.object(document_processing, "native_pages", legacy_pages):
        rt.worker.process(r.claim(False))
    rt.worker.process(r.claim(False))  # Publish the old lexical index too.
    old = r.rows(True)[0]
    old_chunks = rt.base_rag().metadata.get_document_chunks(old["text_id"])
    assert {p for c in old_chunks for p in c["pages"]} == {1}
    r.save_scope("historical", r.snapshot({"mode": "all"}))
    historical = r.task_scope("historical")
    r.pause("all", True)
    snap = r.snapshot({"mode": "all"})
    assert snap["attachments"][0]["refresh_fast_text"]
    snap["task_id"] = "new-read"
    r.save_scope("new-read", snap)
    rag = rt.service(rt.settings.snapshot(), snap).rag
    key = catalogue_id(snap["attachments"][0])
    hits = RetrievalAdapter(rag).search("两两互通", 3, key)
    assert hits and all(2 in h["pages"] for h in hits)
    assert all("通感话语呈两两互通" in h["text"] for h in hits)
    assert not any(
        h["literal_matches"] for h in rag.quick_hits(key, "本觉感受通觉特征", 3)
    )
    assert rag.document_read_note(key)["status"] == "partial_text"
    assert r.task_scope("new-read")["read_ranges"][key]["partial_pages"] == [2]
    source = rt.source("new-read", hits[0]["chunk_id"])
    assert 2 in source["pages"]
    assert source["excerpt_layout"]["gaps"]
    assert r.task_scope("historical") == historical
    assert rt.base_rag().metadata.get_document_chunks(old["text_id"]) == old_chunks
    assert r.rows(True)[0]["text_id"] == old["text_id"]
    assert r.controls()["pdf_paused"] and r.controls()["vector_paused"]
    assert file_sha256(pdf) == digest and rt.base_rag().collection.count() == 0

    # A later chat reuses the verified supplement rather than parsing again.
    snap2 = r.snapshot({"mode": "all"})
    next_rag = rt.service(rt.settings.snapshot(), snap2).rag
    with patch(
        "zotero_research.indexing.fast_chunks",
        side_effect=AssertionError("Repeated PDF read"),
    ):
        assert RetrievalAdapter(next_rag).search("两两互通", 3, key)


def test_recovery_does_not_discard_existing_readable_pages(tmp_path, monkeypatch):
    rt = runtime(tmp_path, monkeypatch)
    _, _, _ = seed(rt, tmp_path)
    rt.worker.process(rt.registry.claim(False))
    row = rt.registry.rows(True)[0]
    previous = json.loads(row["text_info"])
    with patch(
        "zotero_research.indexing.fast_chunks",
        return_value=([], None, {"quick_text_revision": QUICK_TEXT_REVISION}),
    ):
        doc, _, info = rt.worker.quick(row)
    assert doc == row["text_id"] and info["quick_pages"] == previous["quick_pages"]

    # An older quick edition may cover less than the later formal publication.
    # It must not become the fallback baseline and hide newly indexed pages.
    row.update(fast_id="old-quick", fast_pages=json.dumps({"quick_pages": [1]}))
    with patch(
        "zotero_research.indexing.fast_chunks",
        return_value=([], None, {"quick_text_revision": QUICK_TEXT_REVISION}),
    ):
        doc, _, info = rt.worker.quick(row)
    assert doc == row["text_id"] and info["quick_pages"] == previous["quick_pages"]


def test_structured_or_current_editions_are_not_replaced_by_plain_text(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    seed(rt, tmp_path)
    rt.worker.process(rt.registry.claim(False))
    assert not rt.registry.snapshot({"mode": "all"})["attachments"][0][
        "refresh_fast_text"
    ]
    row = rt.registry.rows(True)[0]
    info = json.loads(row["text_info"])
    info.pop("native_text_revision")
    info["structured_pages"] = [1]
    with rt.registry.connect() as db:
        db.execute("UPDATE attachments SET text_info=?", (json.dumps(info),))
    assert not rt.registry.snapshot({"mode": "all"})["attachments"][0][
        "refresh_fast_text"
    ]
