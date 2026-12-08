from test_partial_pdf_text import make_fixture
from test_staged_index import runtime
from zotero_research.channels import catalogue_id


def test_discovered_unindexed_paper_appends_to_an_existing_task(tmp_path, monkeypatch):
    rt = runtime(tmp_path, monkeypatch)
    r = rt.registry
    path = tmp_path / "text.pdf"
    make_fixture(path, "This study examines narrative structure in translated fiction.")
    rec = {
        "library_id": 1,
        "item_key": "ITEM",
        "attachment_key": "ATTACH",
        "title": "测试论文",
        "path": str(path),
        "collections": ["X"],
    }
    r.reconcile([rec])
    snap = r.snapshot({"mode": "all"})
    snap["task_id"] = "actual-task"
    r.save_scope("actual-task", snap)
    rag = rt.service(rt.settings.snapshot(), snap).rag
    key = catalogue_id(snap["attachments"][0])
    hits = rag.quick_hits(key, "narrative", 3)
    assert hits and rag.get_chunk(hits[0]["chunk_id"])
    persisted = r.task_scope("actual-task")
    assert len(persisted["sources"]) == 1 and persisted["coverage"]["text_ready"] == 1
    assert rt.source("actual-task", hits[0]["chunk_id"])["pages"]
    r.extend_scope("actual-task", snap)
    assert len(r.task_scope("actual-task")["sources"]) == 1
    # Neither subsequent metadata changes nor removal can erase the historical excerpt.
    r.reconcile([])
    assert not rag.get_chunk(hits[0]["chunk_id"])
    assert not rt.source("actual-task", hits[0]["chunk_id"])["origins"][0]["available"]
