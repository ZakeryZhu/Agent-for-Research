"""Upgrade admission must preserve active work, profiles and persisted user data."""

import sqlite3
import threading
from types import SimpleNamespace

from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
import pytest

from zotero_research import VERSION
from zotero_research.api import create_app
from zotero_research.stages import StageRegistry


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setenv("ZRA_HOME", str(tmp_path))
    stopped = []
    runtimes = {}

    def runtime(directory, namespace):
        rt = SimpleNamespace(
            registry=StageRegistry(directory),
            chat=SimpleNamespace(lock=threading.Lock(), jobs={}),
            status={"active_jobs": 0, "ocr_active": False},
        )
        rt.worker = SimpleNamespace(pdf_runtime=lambda: rt.status, close=lambda: None)
        runtimes[namespace] = rt
        return rt

    app = create_app(
        "upgrade-fixture",
        runtime_factory=runtime,
        shutdown=lambda: stopped.append(True),
    )
    with TestClient(app, headers={"Authorization": "Bearer upgrade-fixture"}) as client:
        yield client, app, runtimes, stopped


def prepare(client, **changes):
    payload = {"expected_version": VERSION, "target_version": "99.0.0"} | changes
    return client.post("/v1/update/prepare", json=payload)


def test_upgrade_requires_auth_and_launcher_support(service):
    client, _, _, stopped = service
    assert prepare(client).status_code == 200
    assert stopped == [True]
    with TestClient(create_app("fixture", runtime_factory=lambda *_: None)) as other:
        assert prepare(other).status_code == 401
        other.headers["Authorization"] = "Bearer fixture"
        assert (
            "runtime_upgrade_v1" not in other.get("/v1/health").json()["capabilities"]
        )
        assert prepare(other).json()["detail"] == "upgrade_unavailable"


@pytest.mark.parametrize(
    "changes,status",
    [
        ({"expected_version": "0.0.1"}, 409),
        ({"target_version": VERSION}, 422),
        ({"target_version": "0.0.1"}, 422),
        ({"target_version": "../new"}, 422),
    ],
)
def test_upgrade_rejects_version_race_and_downgrade(service, changes, status):
    client, _, _, stopped = service
    assert prepare(client, **changes).status_code == status
    assert not stopped
    assert not client.get("/v1/health").json()["upgrading"]


def test_other_profile_and_active_jobs_block_then_data_survives(service, tmp_path):
    client, _, runtimes, stopped = service
    data = tmp_path / "research.sqlite3"
    with sqlite3.connect(data) as db:
        db.execute("CREATE TABLE history(message TEXT)")
        db.execute("INSERT INTO history VALUES('saved research and citations')")
    for profile in ("profile-first", "profile-second"):
        client.post(
            f"/v1/{profile}/lifecycle", json={"client_id": profile, "state": "active"}
        ).raise_for_status()
    client.post(
        "/v1/profile-first/lifecycle",
        json={"client_id": "profile-first", "state": "closing"},
    )
    assert prepare(client).json()["detail"] == "runtime_busy"
    client.post(
        "/v1/profile-second/lifecycle",
        json={"client_id": "profile-second", "state": "closing"},
    )
    rt = runtimes["profile-first"]
    rt.chat.jobs["research"] = object()
    assert prepare(client).status_code == 409
    rt.chat.jobs.clear()
    rt.registry.vector_requests = 1
    assert prepare(client).status_code == 409
    rt.registry.vector_requests = 0
    rt.status["active_jobs"] = 1
    assert prepare(client).status_code == 409
    rt.status["active_jobs"] = 0
    rt.status["ocr_active"] = True
    assert prepare(client).status_code == 409
    rt.status["ocr_active"] = False
    assert not stopped
    assert prepare(client).status_code == 200
    assert stopped == [True]
    assert (
        client.post(
            "/v1/profile-first/lifecycle", json={"client_id": "new", "state": "active"}
        ).status_code
        == 503
    )
    assert client.get("/v1/health").json()["upgrading"]
    with sqlite3.connect(data) as db:
        assert (
            db.execute("SELECT message FROM history").fetchone()[0]
            == "saved research and citations"
        )


def test_open_stream_blocks_handover_until_the_final_body(service):
    client, app, _, stopped = service
    entered = threading.Event()
    release = threading.Event()
    results = []

    def chunks():
        yield b"first"
        entered.set()
        assert release.wait(10)
        yield b"last"

    @app.get("/fixture/stream")
    def stream():
        return StreamingResponse(chunks())

    thread = threading.Thread(
        target=lambda: results.append(client.get("/fixture/stream"))
    )
    thread.start()
    try:
        assert entered.wait(5)
        assert prepare(client).json()["detail"] == "runtime_busy"
        assert not stopped
    finally:
        release.set()
        thread.join(10)
    assert not thread.is_alive() and results[0].content == b"firstlast"
    assert prepare(client).status_code == 200
