"""Check the counters consumed by Zotero, not just the final index."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient
from test_native_first_processing import mixed
from test_ocr_index_growth import result, scan
from test_staged_index import runtime
from zotero_research.api import create_app
from zotero_research.paths import atomic_json
from zotero_research.pdf_job import PdfPaused
from zotero_research.stages import StageRegistry


def client(rt):
    return TestClient(
        create_app("local", runtime_factory=lambda d, n: rt),
        headers={"authorization": "Bearer local"},
    )


def progress(c, *, full=False):
    response = c.get("/v1/test-stages/index" + ("" if full else "?include_size=false"))
    assert response.status_code == 200
    info = response.json()
    [source] = info["sources"]
    [counts] = info["pages"]
    assert counts["source_id"] == source["source_id"]
    return source["ocr_status"], counts["ocr_completed"], counts["ocr_candidates"]


def test_progress_before_publication_pause_and_resume(tmp_path, monkeypatch):
    rt = runtime(tmp_path, monkeypatch)
    _, root = scan(rt, tmp_path)
    worker = rt.worker.enhancement
    documents = rt.base_rag().metadata.list_documents
    samples = []
    with client(rt) as c:

        def page(func, args, cancelled):
            _, n, dest, _ = args
            samples.append((n, progress(c), len(documents())))
            if len(samples) == 3:
                raise PdfPaused()
            dest.mkdir(parents=True, exist_ok=True)
            atomic_json(dest / "result.json", result(n))

        monkeypatch.setattr(worker.process, "run", page)
        assert progress(c) == ("queued", 0, 5)
        worker.run(rt.registry.claim_enhancement())
        assert samples == [(n, ("running", n - 1, 5), 0) for n in (1, 2, 3)]
        assert progress(c, full=True) == ("queued", 2, 5)
        rt.registry = worker.registry = StageRegistry(rt.directory)
        assert progress(c) == ("queued", 2, 5)
        rt.registry.control_ocr("cloud", True)
        assert progress(c) == ("queued", 0, 5)
        rt.registry.control_ocr("local", False)
        assert progress(c) == ("queued", 2, 5)
        # A checkpoint may have landed just before an interruption, ahead of the counter.
        (root / "local/3").mkdir(parents=True)
        atomic_json(root / "local/3/result.json", result(3))
        worker.run(rt.registry.claim_enhancement())
        assert samples[3:] == [(n, ("running", n - 1, 5), 0) for n in (4, 5)]
        assert progress(c) == ("done", 5, 5)
        assert len(documents()) == 1


def test_partial_and_legacy_progress_never_counts_warnings(tmp_path, monkeypatch):
    rt = runtime(tmp_path, monkeypatch)
    scan(rt, tmp_path, 3)
    worker = rt.worker.enhancement
    calls = []

    def page(func, args, cancelled):
        _, n, dest, _ = args
        calls.append(n)
        data = result(n)
        if n == 2 and calls.count(2) == 1:
            data.update(warnings=[{"reason": "retry table"}], tables=[{"pages": [2]}])
        dest.mkdir(parents=True, exist_ok=True)
        atomic_json(dest / "result.json", data)

    monkeypatch.setattr(worker.process, "run", page)
    with client(rt) as c:
        worker.run(rt.registry.claim_enhancement())
        assert progress(c) == ("partial", 2, 3)
        info = json.loads(rt.registry.rows()[0]["text_info"])
        assert info["structured_pages"] == [1, 2, 3] and info["pending_pages"] == [2]
        # Upgrade an existing profile without a saved live count.
        with rt.registry.connect() as db:
            db.execute("DROP TABLE enhancement_progress")
        rt.registry = worker.registry = StageRegistry(rt.directory)
        assert progress(c) == ("partial", 2, 3)
        rt.registry.retry_enhancement()
        worker.run(rt.registry.claim_enhancement())
        assert calls == [1, 2, 3, 2]
        assert progress(c, full=True) == ("done", 3, 3)


def test_upgrade_recovers_unpublished_pages_for_each_ocr_mode(tmp_path, monkeypatch):
    rt = runtime(tmp_path, monkeypatch)
    _, root = scan(rt, tmp_path, 5)
    for mode, total in [("local", 2), ("cloud", 4)]:
        for n in range(1, total + 1):
            dest = root / mode / str(n)
            dest.mkdir(parents=True)
            atomic_json(dest / "result.json", result(n))
    (root / "local/3").mkdir()
    (root / "local/3/result.json").write_text("{", "utf8")
    (root / "local/4").mkdir()
    atomic_json(root / "local/4/result.json", {"elements": []})
    with rt.registry.connect() as db:
        db.execute("DROP TABLE enhancement_progress")
        db.execute("UPDATE enhancement_jobs SET status='running'")
    with client(rt) as c:
        rt.registry = StageRegistry(rt.directory)
        assert progress(c) == ("queued", 2, 5)
        rt.registry.control_ocr("cloud", True)
        assert progress(c) == ("queued", 4, 5)
        assert not rt.base_rag().metadata.list_documents()


def test_single_claim_resumes_before_queued_paper_and_ignores_old_revision(
    tmp_path, monkeypatch
):
    rt = runtime(tmp_path, monkeypatch)
    reg = rt.registry
    original, _ = scan(rt, tmp_path, 3)
    other = tmp_path / "other.pdf"
    mixed(other)
    reg.reconcile(
        [
            dict(
                library_id=1,
                item_key="ITEM",
                attachment_key=key,
                path=str(path),
                title=key,
            )
            for key, path in [("PDF", original["path"]), ("OTHER", other)]
        ]
    )
    rt.worker.process(reg.claim(False))
    with ThreadPoolExecutor(2) as pool:
        jobs = list(pool.map(lambda _: reg.claim_enhancement(), range(2)))
    [first] = [j for j in jobs if j]
    reg.record_ocr_progress(first, 1)
    reg.finish_enhancement(first, "queued")
    with reg.connect() as db:
        db.execute(
            "UPDATE attachments SET updated=0 WHERE source_id!=?", (first["source_id"],)
        )
    resumed = reg.claim_enhancement()
    assert resumed["source_id"] == first["source_id"]
    assert reg.claim_enhancement() is None
    reg.finish_enhancement(resumed, "done")
    second = reg.claim_enhancement()
    assert second["source_id"] != first["source_id"]
    reg.finish_enhancement(second, "done")
    with reg.connect() as db:
        db.execute(
            "UPDATE attachments SET revision=revision+1 WHERE source_id=?",
            (first["source_id"],),
        )
    replaced = next(a for a in reg.rows() if a["source_id"] == first["source_id"])
    reg.queue_enhancement(replaced, replaced["sha256"], [1])
    current = reg.claim_enhancement()
    reg.record_ocr_progress(first, 1)
    assert reg.enhancement_status()[current["source_id"]]["completed"] is None


def test_unreadable_middle_page_does_not_strand_the_rest(tmp_path, monkeypatch):
    rt = runtime(tmp_path, monkeypatch)
    row, root = scan(rt, tmp_path, 5)
    worker = rt.worker.enhancement
    calls = []
    (root / "local/1").mkdir(parents=True)
    (root / "local/1/result.json").write_text("{", "utf8")

    def page(func, args, cancelled):
        _, n, dest, _ = args
        calls.append(n)
        dest.mkdir(parents=True, exist_ok=True)
        data = {"elements": []} if n == 2 and calls.count(n) == 1 else result(n)
        atomic_json(dest / "result.json", data)

    monkeypatch.setattr(worker.process, "run", page)
    with client(rt) as c:
        worker.run(rt.registry.claim_enhancement())
        assert calls == [1, 2, 3, 4, 5]
        assert progress(c) == ("partial", 4, 5)
        info = json.loads(rt.registry.rows()[0]["text_info"])
        assert info["quick_pages"] == [1, 3, 4, 5] and info["pending_pages"] == [2]
        assert len(rt.base_rag().metadata.list_documents()) == 1
        assert "第 2 页" in rt.registry.status()[0]["ocr_reason"]
        rt.registry.retry_enhancement(row["source_id"])
        worker.run(rt.registry.claim_enhancement())
        assert calls == [1, 2, 3, 4, 5, 2]
        assert progress(c) == ("done", 5, 5)


def test_polling_skips_the_full_profile_walk(tmp_path, monkeypatch):
    rt = runtime(tmp_path, monkeypatch)
    scan(rt, tmp_path)
    walks = []
    walk = Path.rglob

    def track(directory, *args, **kwargs):
        if directory == rt.directory:
            walks.append(directory)
        return walk(directory, *args, **kwargs)

    monkeypatch.setattr(Path, "rglob", track)
    with client(rt) as c:
        assert progress(c) == ("queued", 0, 5)
        assert not walks
        assert c.get("/v1/test-stages/index").json()["profile_bytes"] > 0
        assert walks == [rt.directory]
