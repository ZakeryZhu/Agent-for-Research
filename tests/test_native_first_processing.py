import io
import json
import zipfile
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from pypdf import PdfReader, PdfWriter
from test_partial_pdf_text import make_fixture
from test_staged_index import runtime
from zotero_research.document_processing import assemble, cache_root
from zotero_research.mineru import MinerUClient, MinerUError, read_result
from zotero_research.pdf_job import PdfPaused
from zotero_research.stages import StageRegistry
from zotero_research.paths import atomic_json


def add(rt, path, key="PDF"):
    rt.registry.reconcile(
        [
            dict(
                library_id=1,
                item_key="ITEM",
                attachment_key=key,
                path=str(path),
                title="Local fixture",
            )
        ]
    )
    row = rt.registry.claim(False)
    rt.worker.process(row)
    return rt.registry.rows(True)[0]


def mixed(path):
    native = path.with_name("native.pdf")
    make_fixture(
        native,
        "The reliable native text discusses rhetoric and translation in academic literature.",
    )
    w = PdfWriter()
    w.add_page(PdfReader(native).pages[0])
    scan = Path(__file__).parent / "mac_fixtures/scan.pdf"
    w.add_page(PdfReader(scan).pages[0])
    w.write(path)


def zip_result(rows):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("result/content_list.json", json.dumps(rows))
    return b.getvalue()


def finish_vectors(rt):
    class Embedding:
        service_id = "fixture"
        model_name = "fixture"
        embed_batch_size = 32

        def get_text_embedding_batch(self, texts, show_progress=False):
            return [[0.2, 0.4] for _ in texts]

    rt.worker.embedding = lambda: Embedding()
    rt.registry.pause("vector", False)
    while row := rt.registry.claim(False):
        rt.worker.process(row)
    while row := rt.registry.claim(True):
        rt.worker.process(row, True)


def test_fresh_install_never_authorizes_or_starts_ocr_or_vectors(tmp_path, monkeypatch):
    monkeypatch.setenv("ZRA_HOME", str(tmp_path))
    r = StageRegistry(tmp_path)
    assert r.authorization() is None
    assert r.controls()["ocr_paused"] and r.controls()["vector_paused"]
    assert r.ocr_controls()["ocr_authorized"] == {"local": False, "cloud": False}
    r.authorize([{"library_id": 1}], True)
    with pytest.raises(ValueError, match="手动确认"):
        r.control_ocr("local", False)
    r.control_ocr("local", False, True)
    assert not StageRegistry(tmp_path).controls()["ocr_paused"]
    assert not r.ocr_controls()["ocr_authorized"]["cloud"]


def test_mixed_document_indexes_native_page_without_loading_any_ocr(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    pdf = tmp_path / "mixed.pdf"
    mixed(pdf)
    with patch.object(
        rt.worker,
        "pdf_process",
        side_effect=AssertionError("Heavy parser on native path"),
    ):
        add(rt, pdf)
        finish_vectors(rt)
    snap = rt.registry.snapshot({"mode": "all"})
    assert (
        snap["coverage"]["text_ready"]
        == snap["coverage"]["lexical_ready"]
        == snap["coverage"]["vector_ready"]
        == 1
    )
    source = snap["sources"][0]
    assert (
        source["quick_pages"] == [1]
        and source["pending_pages"] == [2]
        and not source["structural_parse"]
    )
    assert all(
        c["pages"] == [1]
        for c in rt.base_rag().metadata.get_document_chunks(source["text_id"])
    )
    assert rt.registry.claim_enhancement() is None


def test_memory_failure_pauses_only_ocr_and_other_text_still_indexes(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    pdf = tmp_path / "mixed.pdf"
    mixed(pdf)
    row = add(rt, pdf)
    rt.registry.control_ocr("local", False, True)
    job = rt.registry.claim_enhancement()
    assert job
    monkeypatch.setattr(
        rt.worker.enhancement.process,
        "run",
        lambda *a: (_ for _ in ()).throw(ValueError("OSError: os error 1455")),
    )
    rt.worker.enhancement.run(job)
    assert (
        rt.registry.controls()["ocr_paused"]
        and "内存不足" in rt.registry.controls()["ocr_reason"]
    )
    assert rt.registry.claim_enhancement() is None
    finish_vectors(rt)
    assert rt.registry.snapshot({"mode": "all"})["coverage"]["vector_ready"] == 1
    assert rt.registry.rows(True)[0]["attempts"] == 0
    assert rt.registry.enhancement_status()[row["source_id"]]["status"] == "queued"


def test_enhancement_keeps_old_citations_and_rejects_stale_vector_publication(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    pdf = tmp_path / "mixed.pdf"
    mixed(pdf)
    old = add(rt, pdf)
    finish_vectors(rt)
    r = rt.registry
    old = r.rows(True)[0]
    r.save_scope("old-answer", r.snapshot({"mode": "all"}))
    old_chunks = rt.base_rag().metadata.get_document_chunks(old["text_id"])
    native = json.loads(
        (cache_root(rt.directory, old["sha256"]) / "native.json").read_text("utf-8")
    )
    enhanced = {
        "2": {
            "elements": [
                {
                    "text": "Verified OCR text from the second physical page.",
                    "element_type": "text",
                    "family": "body",
                }
            ]
        }
    }
    rt.worker.enhancement.publish_pages(old, native, enhanced)
    new = r.rows(True)[0]
    assert new["text_id"] != old["text_id"] and new["vector_id"] is None
    assert not r.publish(old, "ready", vector_id=old["text_id"])
    assert rt.base_rag().metadata.get_document_chunks(old["text_id"]) == old_chunks
    assert r.task_scope("old-answer")["sources"][0]["document_id"] == old["text_id"]
    finish_vectors(rt)
    assert r.snapshot({"mode": "all"})["sources"][0]["quick_pages"] == [1, 2]


def test_cloud_pause_resumes_same_task_without_reupload_and_maps_physical_pages(
    tmp_path,
):
    pdf = tmp_path / "input.pdf"
    w = PdfWriter()
    for _ in range(6):
        w.add_blank_page(400, 500)
    w.write(pdf)
    requests = []
    polls = 0
    result = zip_result(
        [
            {
                "type": "text",
                "text": "Evidence on the second physical page.",
                "page_idx": 0,
            },
            {
                "type": "table",
                "table_body": "<table><tr><th>Year</th><th>Count</th></tr><tr><td>2025</td><td>12</td></tr></table>",
                "page_idx": 1,
            },
        ]
    )

    def handler(req):
        nonlocal polls
        requests.append(req)
        if req.url.path.endswith("/file-urls/batch"):
            assert json.loads(req.content)["files"][0]["name"] == "selected-pages.pdf"
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "batch_id": "same-job",
                        "file_urls": ["https://upload.mineru.net/pdf"],
                    },
                },
            )
        if req.method == "PUT":
            assert (
                "Authorization" not in req.headers
                and len(PdfReader(io.BytesIO(req.content)).pages) == 2
            )
            return httpx.Response(200)
        if "/extract-results/" in req.url.path:
            polls += 1
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "extract_result": [
                            {"state": "running"}
                            if polls == 1
                            else {
                                "state": "done",
                                "full_zip_url": "https://cdn-mineru.openxlab.org.cn/result.zip",
                            }
                        ]
                    },
                },
            )
        assert "Authorization" not in req.headers
        return httpx.Response(200, content=result)

    transport = httpx.Client(transport=httpx.MockTransport(handler))
    client = MinerUClient(
        "synthetic", client=transport, wait=lambda _: (_ for _ in ()).throw(PdfPaused())
    )
    with pytest.raises(PdfPaused):
        client.parse(pdf, [2, 5], tmp_path / "job")
    assert "synthetic" not in (tmp_path / "job/cloud-task.json").read_text("utf-8")
    parsed = MinerUClient("synthetic", client=transport).parse(
        pdf, [2, 5], tmp_path / "job"
    )
    assert (
        set(parsed) == {"2", "5"}
        and "| 2025 | 12 |" in parsed["5"]["elements"][0]["text"]
    )
    structure = parsed["5"]["tables"][0]["structure"]
    assert structure["num_rows"] == 2 and structure["num_cols"] == 2
    assert (
        structure["table_cells"][-1]["text"] == "12"
        and structure["table_cells"][0]["column_header"]
    )
    assert (
        sum(r.method == "POST" for r in requests)
        == sum(r.method == "PUT" for r in requests)
        == 1
    )
    pages = {str(i): {"elements": []} for i in range(1, 7)}
    chunks, doc, info, tables, _ = assemble(pdf, "a" * 64, pages, [2, 5], parsed)
    assert {p for c in chunks for p in c["pages"]} == {2, 5}
    assert tables[0]["pages"] == [5] and info["pending_pages"] == []


def test_cloud_rejects_unlocated_and_wrong_page_results(tmp_path):
    with pytest.raises(MinerUError, match="页码"):
        read_result(zip_result([{"type": "text", "text": "unlocated"}]), [2], tmp_path)
    with pytest.raises(MinerUError, match="页码"):
        read_result(
            zip_result([{"type": "text", "text": "wrong", "page_idx": 2}]),
            [2],
            tmp_path,
        )


def test_cloud_network_error_does_not_reveal_key_or_provider_body():
    client = MinerUClient(
        "private-key",
        client=httpx.Client(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(401, text="private-key in upstream error")
            )
        ),
    )
    with pytest.raises(MinerUError) as e:
        client.api("POST", "/file-urls/batch", {})
    assert "private-key" not in str(e.value) and "401" in str(e.value)


def test_upgrade_recovers_old_memory_failures_but_keeps_ready_editions(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    pdf = tmp_path / "mixed.pdf"
    mixed(pdf)
    add(rt, pdf)
    r = rt.registry
    with r.connect() as db:
        db.execute("DROP TABLE ocr_controls")
        db.execute(
            "UPDATE attachments SET text_id=NULL,status='text_failed',attempts=3,reason='OSError 1455'"
        )
    new = StageRegistry(rt.directory)
    assert (
        new.rows(True)[0]["status"] == "queued" and new.rows(True)[0]["attempts"] == 0
    )
    assert new.controls()["ocr_paused"]


def test_mineru_key_is_separate_and_saving_does_not_enable_ocr(tmp_path, monkeypatch):
    rt = runtime(tmp_path, monkeypatch)
    rt.settings.save_mineru({"api_key": "mineru-synthetic-key", "session_only": True})
    public = rt.settings.public()
    assert public["mineru"]["has_key"] and "mineru-synthetic-key" not in json.dumps(
        public
    )
    assert (
        not rt.settings.path.exists()
        or "mineru-synthetic-key" not in rt.settings.path.read_text("utf-8")
    )
    assert rt.registry.controls()["ocr_paused"]
    from fastapi.testclient import TestClient
    from zotero_research.api import create_app

    with TestClient(
        create_app("fixture", runtime_factory=lambda d, n: rt),
        headers={"authorization": "Bearer fixture"},
    ) as c:
        url = "/v1/test-stages/index/ocr-control"
        assert c.post(url, json={"mode": "cloud", "paused": False}).status_code == 422
        assert (
            c.post(
                url, json={"mode": "cloud", "paused": False, "consent": True}
            ).status_code
            == 200
        )
        assert c.post(url, json={"mode": "cloud", "paused": True}).json()["ocr_paused"]


def test_empty_ocr_checkpoint_is_retried_and_cannot_be_marked_complete(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    pdf = tmp_path / "mixed.pdf"
    mixed(pdf)
    row = add(rt, pdf)
    dest = cache_root(rt.directory, row["sha256"]) / "local/2"
    dest.mkdir(parents=True)
    atomic_json(dest / "result.json", {"elements": []})
    rt.registry.control_ocr("local", False, True)
    calls = []

    def empty(*args):
        calls.append(True)

    monkeypatch.setattr(rt.worker.enhancement.process, "run", empty)
    rt.worker.enhancement.run(rt.registry.claim_enhancement())
    assert (
        calls
        and rt.registry.enhancement_status()[row["source_id"]]["status"] == "failed"
    )
    assert rt.registry.snapshot({"mode": "all"})["sources"][0]["quick_pages"] == [1]


def test_finished_checkpoint_is_published_after_restart_without_repeating_ocr(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    pdf = tmp_path / "mixed.pdf"
    mixed(pdf)
    row = add(rt, pdf)
    dest = cache_root(rt.directory, row["sha256"]) / "local/2"
    dest.mkdir(parents=True)
    atomic_json(
        dest / "result.json",
        {
            "elements": [
                {"text": "Verified recognized text on the second physical page."}
            ]
        },
    )
    rt.registry.control_ocr("local", False, True)
    monkeypatch.setattr(
        rt.worker.enhancement.process, "run", lambda *a: pytest.fail("Repeated OCR")
    )
    rt.worker.enhancement.run(rt.registry.claim_enhancement())
    assert rt.registry.snapshot({"mode": "all"})["sources"][0]["quick_pages"] == [1, 2]


def test_blocked_ocr_does_not_block_another_pdf_or_vector_queue(tmp_path, monkeypatch):
    import threading

    rt = runtime(tmp_path, monkeypatch)
    pdf = tmp_path / "mixed.pdf"
    mixed(pdf)
    add(rt, pdf)
    rt.registry.control_ocr("local", False, True)
    entered = threading.Event()
    release = threading.Event()

    def stalled(*args):
        entered.set()
        release.wait(15)
        raise PdfPaused()

    monkeypatch.setattr(rt.worker.enhancement.process, "run", stalled)
    thread = threading.Thread(
        target=rt.worker.enhancement.run, args=(rt.registry.claim_enhancement(),)
    )
    thread.start()
    try:
        assert entered.wait(3)
        second = tmp_path / "native-two.pdf"
        make_fixture(
            second,
            "Independent native evidence stays readable while an optional OCR request is stalled.",
        )
        rt.registry.reconcile(
            [
                dict(
                    library_id=1, item_key="ITEM", attachment_key="PDF", path=str(pdf)
                ),
                dict(
                    library_id=1,
                    item_key="ITEM2",
                    attachment_key="PDF2",
                    path=str(second),
                ),
            ]
        )
        finish_vectors(rt)
        coverage = rt.registry.snapshot({"mode": "all"})["coverage"]
        assert (
            coverage["text_ready"]
            == coverage["lexical_ready"]
            == coverage["vector_ready"]
            == 2
        )
        assert thread.is_alive()
    finally:
        release.set()
        thread.join(5)


def test_native_table_is_indexed_and_separately_queued_for_structure(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    add(rt, Path(__file__).parent / "mac_fixtures/native-table.pdf")
    finish_vectors(rt)
    source = rt.registry.snapshot({"mode": "all"})["sources"][0]
    assert (
        source["text_ready"]
        and source["vector_ready"]
        and source["pending_pages"] == [1]
    )
    assert rt.registry.claim_enhancement() is None


def test_enhancement_table_does_not_erase_longer_native_prose():
    prose = "Verified native prose about the reported results. " * 12
    chunks, _, info, tables, _ = assemble(
        "sample.pdf",
        "a" * 64,
        {"1": {"elements": [{"text": prose}]}},
        [1],
        {
            "1": {
                "elements": [
                    {
                        "family": "table",
                        "element_type": "table",
                        "text": "| Group | Value |\n| A | 12 |",
                        "docling_ref": "#/table/1",
                    }
                ],
                "tables": [{"docling_ref": "#/table/1"}],
            }
        },
    )
    assert prose.strip() in "\n".join(c["normalized_text"] for c in chunks)
    assert tables[0]["pages"] == [1] and not info["pending_pages"]


def test_chat_model_test_uses_chosen_connection_without_changing_default(
    tmp_path, monkeypatch
):
    from test_model_connections import configured, tool_test_response

    settings = configured(tmp_path)
    before = settings.path.read_bytes()
    requests = []

    def post(url, **kwargs):
        requests.append((url, kwargs))
        return httpx.Response(200, json=tool_test_response())

    monkeypatch.setattr(httpx, "post", post)
    assert settings.test_role("main", "model-b")["ok"]
    assert requests[0][0] == "https://b.example.invalid/openai/v1/chat/completions"
    assert requests[0][1]["headers"]["Authorization"] == "Bearer synthetic-b"
    assert settings.path.read_bytes() == before


def test_cloud_merged_cells_retain_coordinates(tmp_path):
    result = read_result(
        zip_result(
            [
                {
                    "type": "table",
                    "page_idx": 0,
                    "table_body": '<table><tr><th rowspan="2">Group</th><th colspan="2">Results</th></tr>'
                    "<tr><th>Before</th><th>After</th></tr><tr><td>A</td><td>12</td><td>16</td></tr></table>",
                }
            ]
        ),
        [5],
        tmp_path,
    )
    shape = result["5"]["tables"][0]["structure"]
    assert (shape["num_rows"], shape["num_cols"]) == (3, 3)
    before = next(c for c in shape["table_cells"] if c["text"] == "Before")
    assert before["start_row_offset_idx"] == 1 and before["start_col_offset_idx"] == 1


def test_completed_table_pages_are_available_while_another_page_waits(
    tmp_path, monkeypatch
):
    from zotero_research.scopes import ScopedRAG

    rt = runtime(tmp_path, monkeypatch)
    pdf = tmp_path / "three.pdf"
    mixed(pdf)
    writer = PdfWriter()
    reader = PdfReader(pdf)
    for page in reader.pages:
        writer.add_page(page)
    writer.add_page(reader.pages[-1])
    writer.write(pdf)
    row = add(rt, pdf)
    native = json.loads(
        (cache_root(rt.directory, row["sha256"]) / "native.json").read_text("utf-8")
    )
    result = read_result(
        zip_result(
            [
                {
                    "type": "table",
                    "page_idx": 0,
                    "table_body": "<table><tr><th>Count</th></tr><tr><td>12</td></tr></table>",
                }
            ]
        ),
        [2],
        tmp_path,
    )
    rt.worker.enhancement.publish_pages(row, native, result)
    snap = rt.registry.snapshot({"mode": "all"})
    doc = snap["sources"][0]["document_id"]
    rag = ScopedRAG(rt.base_rag(), snap, registry=rt.registry)
    assert rag.structured_ready(doc) and rag.read_coverage(doc)["pending_pages"] == [3]
    table = rag.list_tables(doc)[0]
    assert (
        table["pages"] == [2]
        and rag.get_table(table["table_id"])["structure"]["table_cells"][-1]["text"]
        == "12"
    )
