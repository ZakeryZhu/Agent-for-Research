import sqlite3
import threading
import time

from test_staged_index import runtime
from zotero_research.pdf_job import run_interruptibly


def checkpoint_pages(database, limit):
    with sqlite3.connect(database) as db:
        for page in range(1, limit + 1):
            if db.execute(
                "SELECT 1 FROM fixture_pages WHERE page=?", (page,)
            ).fetchone():
                continue
            time.sleep(0.08)
            with db:
                db.execute("INSERT INTO fixture_pages VALUES(?)", (page,))


def test_pause_waits_for_active_child_and_resume_reuses_committed_work(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    r = rt.registry
    source = tmp_path / "fixture.pdf"
    source.write_bytes(b"%PDF-1.7 pause fixture")
    r.reconcile(
        [
            dict(
                library_id=1,
                item_key="TEST",
                attachment_key="ATT",
                path=str(source),
                title="pause",
            )
        ]
    )
    with r.connect() as db:
        db.execute("CREATE TABLE fixture_pages(page INTEGER PRIMARY KEY)")

    def count():
        with r.connect() as db:
            return db.execute("SELECT COUNT(*) FROM fixture_pages").fetchone()[0]

    def parse(row, stop):
        run_interruptibly(checkpoint_pages, (r.path, 18), stop.is_set)
        r.publish(row, "parsed")
        return {}

    monkeypatch.setattr(rt.worker, "parse", parse)
    r.pause("vector", True)
    task = threading.Thread(target=rt.worker.process, args=(r.claim(False),))
    task.start()
    deadline = time.monotonic() + 25
    while count() < 2 and time.monotonic() < deadline and task.is_alive():
        time.sleep(0.025)
    assert count() >= 2
    rt.worker.control("pdf", True)
    task.join(3)
    assert not task.is_alive()
    committed = count()
    assert 2 <= committed < 18 and r.rows(True)[0]["status"] == "queued"
    time.sleep(0.25)
    assert count() == committed and not r.claim(False)
    assert rt.worker.control("pdf", False)["vector_paused"]
    rt.worker.process(r.claim(False))
    assert count() == 18 and r.rows(True)[0]["status"] == "parsed"


def test_cancelled_lexical_transaction_never_publishes_partial_index(
    tmp_path, monkeypatch
):
    from test_rag import sample_chunks
    from zotero_research.indexing import create_fts, store_text
    from zotero_research.pdf_job import PdfPaused
    import pytest

    rt = runtime(tmp_path, monkeypatch)
    rag = rt.base_rag()
    rows = sample_chunks()
    doc = rows[0]["document_id"]
    store_text(rag, rows)
    with pytest.raises(PdfPaused):
        create_fts(rag, doc, lambda: True)
    create_fts(rag, doc)
    with rag.metadata.connect() as db:
        assert db.execute(
            "SELECT count(*) FROM plugin_fts WHERE document_id=?", (doc,)
        ).fetchone()[0] == len(rows)


def test_gpu_ocr_keeps_dynamic_width_recognition_on_safe_batches():
    from unittest.mock import patch
    from docling.datamodel.base_models import InputFormat
    from rag_chunking.docling_parser import DoclingPdfParser

    for cuda in (True, False):
        with (
            patch("torch.cuda.is_available", return_value=cuda),
            patch(
                "onnxruntime.get_available_providers",
                return_value=["CUDAExecutionProvider", "CPUExecutionProvider"],
            ),
            patch("docling.document_converter.DocumentConverter") as converter,
        ):
            parser = DoclingPdfParser()
        options = converter.call_args.kwargs["format_options"][
            InputFormat.PDF
        ].pipeline_options.ocr_options
        assert parser.accelerator_device == ("cuda" if cuda else "cpu")
        assert (options.rapidocr_params or {}).get("Rec.rec_batch_num") == (
            1 if cuda else None
        )
