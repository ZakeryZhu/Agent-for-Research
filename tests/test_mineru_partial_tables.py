"""Page provenance, encrypted PDFs and independently publishable OCR results."""

import io
import json
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.errors import DependencyError
from zotero_research.document_processing import assemble, cache_root
from zotero_research.mineru import MinerUClient, MinerUError, read_result, split_pdf
from zotero_research.paths import atomic_json
from zotero_research.scopes import ScopedRAG
from test_native_first_processing import add, finish_vectors, mixed
from test_staged_index import runtime


def archive(rows, model=None):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("paper_content_list.json", json.dumps(rows))
        if model is not None:
            z.writestr("paper_model.json", json.dumps(model))
    return b.getvalue()


def html(*rows):
    return (
        "<table>"
        + "".join(
            "<tr>" + "".join("<td>" + str(c) + "</td>" for c in r) + "</tr>"
            for r in rows
        )
        + "</table>"
    )


def native(count):
    return {
        str(n): {
            "elements": [{"text": "Native paragraph on physical page " + str(n) + "."}],
            "native_usable": True,
        }
        for n in range(1, count + 1)
    }


def test_base_runtime_can_split_aes_pdf_without_local_ocr(tmp_path):
    writer = PdfWriter()
    for n in range(3):
        writer.add_blank_page(100 + n, 200)
    writer.encrypt("", algorithm="AES-256")
    path = tmp_path / "encrypted.pdf"
    writer.write(path)
    split_pdf(path, [3, 1], tmp_path / "subset.pdf")
    pages = PdfReader(tmp_path / "subset.pdf").pages
    assert [float(p.mediabox.width) for p in pages] == [102, 100]


def test_missing_crypto_has_actionable_error(tmp_path):
    p = tmp_path / "empty.pdf"
    w = PdfWriter()
    w.add_blank_page(100, 100)
    w.write(p)
    with patch.object(
        PdfWriter,
        "add_page",
        side_effect=DependencyError("cryptography>=3.1 is required"),
    ):
        with pytest.raises(MinerUError, match="AES.*cryptography"):
            split_pdf(p, [1], tmp_path / "out.pdf")


@pytest.mark.parametrize(
    "bad",
    [
        "",
        '<table><tr><td rowspan="9000">x</td></tr></table>',
        '<td colspan="oops">x</td>',
        "<table><tr><td>unclosed",
    ],
)
def test_bad_table_does_not_hide_text_or_other_tables(tmp_path, bad):
    result = read_result(
        archive(
            [
                {
                    "type": "text",
                    "page_idx": 0,
                    "text": "Correct OCR paragraph from a scanned region.",
                },
                {"type": "table", "page_idx": 0, "table_body": bad},
                {
                    "type": "table",
                    "page_idx": 0,
                    "table_body": html(["Measure", "Count"], ["Valid", 42]),
                },
                {"type": "text", "page_idx": 1, "text": "Other page remains readable."},
            ]
        ),
        [1, 2],
        tmp_path,
    )
    chunks, _, info, tables, _ = assemble(
        "fixture.pdf", "a" * 64, native(2), [1, 2], result
    )
    text = "\n".join(c["normalized_text"] for c in chunks)
    assert "Native paragraph on physical page 1." in text
    assert (
        "Correct OCR paragraph" in text
        and "Other page remains readable." in text
        and "42" in text
    )
    assert (
        len(tables) == 1 and tables[0]["structure"]["table_cells"][-1]["text"] == "42"
    )
    assert (
        info["pending_pages"] == [1]
        and info["structured_pages"] == [1, 2]
        and not info["structural_parse"]
    )
    assert info["enhancement_issues"][0]["page"] == 1


def cross_page_result(tmp_path, numbers):
    first = html(["Item", "Value"], ["A", 12])
    second = html(["B", 34])
    merged = html(["Item", "Value"], ["A", 12], ["B", 34])
    box = [100, 100, 900, 900]
    rows = [
        {"type": "table", "page_idx": 0, "bbox": box, "table_body": merged},
        {"type": "table", "page_idx": 1, "bbox": box},
    ]
    model = [
        [{"type": "table", "bbox": [0.1, 0.1, 0.9, 0.9], "content": first}],
        [{"type": "table", "bbox": [0.1, 0.1, 0.9, 0.9], "content": second}],
    ]
    return read_result(archive(rows, model), numbers, tmp_path)


def test_cross_page_table_has_both_physical_pages_and_no_duplicate(tmp_path):
    result = cross_page_result(tmp_path, [7, 8])
    chunks, _, info, tables, _ = assemble(
        "fixture.pdf",
        "a" * 64,
        {str(n): {"elements": []} for n in range(1, 9)},
        [7, 8],
        result,
    )
    assert len(tables) == 1 and tables[0]["pages"] == [7, 8]
    assert tables[0]["structure"]["num_rows"] == 3
    assert tables[0]["structure"]["source_pages"] == [7, 8]
    assert "| B | 34 |" in tables[0]["markdown"]
    assert len(result["8"]["elements"]) == 0 and result["8"]["covered_by_tables"]
    assert info["quick_pages"] == [7, 8] and info["pending_pages"] == []
    assert {p for c in chunks for p in c["pages"]} == {7, 8}


def test_nonadjacent_original_pages_are_not_falsely_joined(tmp_path):
    result = cross_page_result(tmp_path, [2, 5])
    assert result["2"]["tables"][0]["pages"] == [2]
    assert result["5"]["tables"][0]["pages"] == [5]
    assert "34" not in result["2"]["tables"][0]["markdown"]
    assert not result["5"].get("covered_by_tables")


def test_unproven_empty_table_stays_incomplete(tmp_path):
    result = read_result(archive([{"type": "table", "page_idx": 0}]), [4], tmp_path)
    assert result["4"]["warnings"] and not result["4"].get("covered_by_tables")


def test_cached_cloud_result_requires_no_new_upload(tmp_path, monkeypatch):
    (tmp_path / "result.zip").write_bytes(
        archive([{"type": "text", "page_idx": 0, "text": "Cached evidence."}])
    )
    client = MinerUClient("synthetic")
    monkeypatch.setattr(
        client, "api", lambda *a, **k: pytest.fail("Unexpected API request")
    )
    try:
        assert (
            client.parse("no-source-needed.pdf", [9], tmp_path)["9"]["elements"][0][
                "text"
            ]
            == "Cached evidence."
        )
    finally:
        client.close()


def test_wait_boundary_never_passes_negative_sleep(monkeypatch):
    from zotero_research import mineru

    times = iter([10, 10.9, 11.1])
    sleeps = []
    monkeypatch.setattr(mineru.time, "monotonic", lambda: next(times))
    monkeypatch.setattr(mineru.time, "sleep", sleeps.append)
    client = MinerUClient("synthetic")
    try:
        client._wait(1)
    finally:
        client.close()
    assert sleeps and all(s > 0 for s in sleeps)


def test_paused_cached_result_does_not_delete_or_publish_checkpoint(tmp_path):
    from zotero_research.pdf_job import PdfPaused

    saved = archive([{"type": "text", "page_idx": 0, "text": "Cached evidence."}])
    (tmp_path / "result.zip").write_bytes(saved)
    client = MinerUClient("synthetic", cancelled=lambda: True)
    try:
        with pytest.raises(PdfPaused):
            client.parse("fixture.pdf", [1], tmp_path, refresh=True)
    finally:
        client.close()
    assert (tmp_path / "result.zip").read_bytes() == saved


def test_partial_batch_publishes_later_pages_and_vectors_then_retries_only_failed_page(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    pdf = tmp_path / "many.pdf"
    mixed(pdf)
    r = PdfReader(pdf)
    w = PdfWriter()
    for _ in range(12):
        w.add_page(r.pages[0])
    w.write(pdf)
    row = add(rt, pdf)
    finish_vectors(rt)
    old = rt.registry.rows(True)[0]
    rt.registry.save_scope("old-answer", rt.registry.snapshot({"mode": "all"}))
    old_chunks = rt.base_rag().metadata.get_document_chunks(old["text_id"])
    numbers = list(range(1, 13))
    root = cache_root(rt.directory, row["sha256"])
    saved = json.loads((root / "native.json").read_text("utf8"))
    saved["pending"] = numbers
    atomic_json(root / "native.json", saved)
    with rt.registry.connect() as db:
        db.execute(
            "UPDATE enhancement_jobs SET pages=?,status='queued' WHERE source_id=?",
            (json.dumps(numbers), row["source_id"]),
        )
    rt.settings.save_mineru({"api_key": "synthetic", "session_only": True})
    rt.registry.control_ocr("cloud", False, True)
    calls = []
    live_counts = []

    def parse(self, path, pages, dest, **kwargs):
        calls.append((pages, kwargs))
        live_counts.append(rt.registry.status()[0]["ocr_completed"])
        rows = []
        for idx, n in enumerate(pages):
            rows.append(
                {
                    "type": "text",
                    "page_idx": idx,
                    "text": "Recognized prose for physical page " + str(n),
                }
            )
            rows.append(
                {"type": "table", "page_idx": idx, "table_body": html(["Valid", n])}
            )
            if n == 1 and len(calls) == 1:
                rows.append({"type": "table", "page_idx": idx})
        return read_result(archive(rows), pages, dest)

    monkeypatch.setattr(MinerUClient, "parse", parse)
    metadata = rt.base_rag().metadata
    before = len(metadata.list_documents())
    rt.worker.enhancement.run(rt.registry.claim_enhancement())
    assert [x[0] for x in calls] == [list(range(1, 11)), [11, 12]]
    assert live_counts == [0, 9]  # One table in the first batch needs a retry.
    assert rt.registry.status()[0]["ocr_completed"] == 11
    assert len(metadata.list_documents()) == before + 1
    state = rt.registry.enhancement_status()[row["source_id"]]
    assert state["status"] == "partial" and "第 1 页" in state["reason"]
    assert rt.registry.claim_enhancement() is None
    finish_vectors(rt)
    snap = rt.registry.snapshot({"mode": "all"})
    source = snap["sources"][0]
    assert source["vector_ready"] and source["pending_pages"] == [1]
    rag = ScopedRAG(rt.base_rag(), snap, registry=rt.registry)
    assert rag.structured_ready(source["document_id"])
    assert len(rag.list_tables(source["document_id"])) == 12
    assert (
        rag.read_coverage(source["document_id"])["enhancement_issues"][0]["page"] == 1
    )
    assert rt.base_rag().metadata.get_document_chunks(old["text_id"]) == old_chunks
    assert (
        rt.registry.task_scope("old-answer")["sources"][0]["document_id"]
        == old["text_id"]
    )
    rt.registry.retry_enhancement(row["source_id"])
    rt.worker.enhancement.run(rt.registry.claim_enhancement())
    assert calls[-1] == ([1], {"refresh": True})
    assert live_counts[-1] == 11
    assert rt.registry.status()[0]["ocr_completed"] == 12
    assert len(metadata.list_documents()) == before + 2
    assert rt.registry.enhancement_status()[row["source_id"]]["status"] == "done"
    assert rt.registry.snapshot({"mode": "all"})["sources"][0]["pending_pages"] == []


def test_crypto_is_in_base_bundle_and_both_platform_locks():
    root = Path(__file__).resolve().parents[1]
    import sys

    sys.path.insert(0, str(root / "scripts"))
    from ocr_bundle import optional

    for name in ("cryptography", "cffi", "_cffi_backend.pyd", "pycparser"):
        assert not optional(".runtime/Lib/site-packages/" + name + "/module.py")
    for platform in ("windows", "macos-arm64"):
        lock = (root / "backend" / f"requirements-{platform}-lock.txt").read_text(
            "utf8"
        )
        assert "pypdf[crypto]==" in lock and "cryptography==51.0.1" in lock
