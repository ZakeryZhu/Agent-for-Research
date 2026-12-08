import time
from unittest.mock import patch
from zotero_research.stages import StageRegistry
from test_staged_index import runtime


def test_lifecycle_expiry_restart_and_manual_controls(tmp_path, monkeypatch):
    r = StageRegistry(tmp_path)
    assert not r.automatically_paused()
    r.pause("vector", True)
    r.lifecycle("first", "active")
    assert not r.stage_paused(False) and r.stage_paused(True)
    r.lifecycle("first", "closing")
    assert r.automatically_paused()
    r.lifecycle(
        "first", "active"
    )  # a delayed in-flight heartbeat cannot reopen a closed client
    assert r.automatically_paused()
    r.lifecycle("second", "active")
    assert not r.stage_paused(False) and r.stage_paused(True)
    with patch(
        "zotero_research.stages.time.monotonic", return_value=time.monotonic() + 31
    ):
        assert r.automatically_paused()
    restarted = StageRegistry(tmp_path)
    assert restarted.automatically_paused()
    restarted.lifecycle("third", "active")
    assert not restarted.stage_paused(False) and restarted.stage_paused(True)


def test_lifecycle_api_and_invalid_request(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from zotero_research.api import create_app

    rt = runtime(tmp_path, monkeypatch)
    with TestClient(
        create_app("fixture", runtime_factory=lambda d, n: rt),
        headers={"Authorization": "Bearer fixture"},
    ) as c:
        p = "/v1/test-stages/lifecycle"
        assert c.post(p, json={"client_id": "one", "state": "active"}).json()[
            "connected"
        ]
        assert c.post(p, json={"client_id": "one", "state": "closing"}).json()[
            "auto_paused"
        ]
        assert c.post(p, json={"client_id": "", "state": "active"}).status_code == 422
        assert c.post(p, json={"client_id": "one", "state": True}).status_code == 422


def test_missing_foreign_corrupt_and_valid_pdf_do_not_block(tmp_path):
    r = StageRegistry(tmp_path)
    r.authorize([{"library_id": 1}], True)
    valid = tmp_path / "valid.pdf"
    valid.write_bytes(b"%PDF-1.7 synthetic")
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a PDF")
    paths = [
        "",
        r"C:\\Users\\old\\paper.pdf",
        str(tmp_path / "missing.pdf"),
        str(bad),
        str(valid),
    ]
    records = [
        dict(library_id=1, item_key="I" + str(i), attachment_key="A" + str(i), path=p)
        for i, p in enumerate(paths)
    ]
    r.reconcile(records)
    assert sum(x["status"] == "unavailable" for x in r.rows()) == 4
    assert r.claim(False)["attachment_key"] == "A4"
    # A later local download is automatically requeued.
    (tmp_path / "missing.pdf").write_bytes(b"%PDF-1.7 downloaded")
    r.poll_files()
    assert (
        next(x for x in r.rows() if x["attachment_key"] == "A2")["status"] == "queued"
    )
