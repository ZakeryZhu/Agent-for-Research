import os
from pathlib import Path
from unittest.mock import Mock, patch

import psutil
from test_staged_index import runtime
from zotero_research.pdf_job import PdfParsers


def write_pid(path):
    with Path(path).open("a", encoding="utf-8") as stream:
        stream.write(str(os.getpid()) + "\n")


def test_warm_worker_reuses_process_then_releases_it_on_pause_and_idle(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    pool = rt.worker.pdf_process()
    record = tmp_path / "pids"
    pool.run(write_pid, (record,), lambda: False)
    pool.run(write_pid, (record,), lambda: False)
    first, second = map(int, record.read_text("utf-8").splitlines())
    assert first == second and psutil.pid_exists(first)
    rt.worker.control("pdf", True)
    assert not psutil.pid_exists(first)
    rt.worker.control("pdf", False)
    pool = rt.worker.pdf_process()
    pool.run(write_pid, (record,), lambda: False)
    restarted = int(record.read_text("utf-8").splitlines()[-1])
    pool.last_used -= 60
    pool.expire()
    assert not psutil.pid_exists(restarted)
    rt.worker.close()


def test_reuse_rebinds_page_modes_caches_and_callback_for_each_pdf(tmp_path):
    session = PdfParsers()
    old = Mock()
    new = Mock()
    with patch("rag_chunking.docling_parser.DoclingPdfParser") as build:
        with session.use(
            True, {}, tmp_path, {1: "damaged"}, {1: ["old"]}, old
        ) as first:
            session.record_page(1, ["a"])
        assert not session.modes and not session.cached and session.completed is None
        with session.use(
            True, {}, tmp_path, {3: "regions"}, {3: ["new"]}, new
        ) as second:
            assert (
                first is second
                and session.modes == {3: "regions"}
                and session.cached == {3: ["new"]}
            )
            session.record_page(3, ["b"])
        assert build.call_count == 1
        old.assert_called_once_with(1, ["a"])
        new.assert_called_once_with(3, ["b"])
        with session.use(False, {}, tmp_path, {1: "native"}, {}, old):
            pass
        assert build.call_count == 2


def test_parsed_document_publishes_before_another_full_parse_at_same_priority(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    r = rt.registry
    rows = []
    for key in ("PARSED", "OTHER"):
        path = tmp_path / (key + ".pdf")
        path.write_bytes(b"%PDF-1.7")
        rows.append(
            dict(
                library_id=1,
                item_key="I" + key,
                attachment_key=key,
                path=str(path),
                title=key,
            )
        )
    r.reconcile(rows)
    with r.connect() as db:
        db.execute("UPDATE attachments SET updated=0 WHERE attachment_key='OTHER'")
        db.execute(
            "UPDATE attachments SET text_id='ready-text',status='parsed' WHERE attachment_key='PARSED'"
        )
    assert r.claim(False)["attachment_key"] == "PARSED"
