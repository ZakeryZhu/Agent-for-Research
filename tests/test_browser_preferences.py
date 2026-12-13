import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from zotero_research.api import create_app
from zotero_research.browser_bridge import BrowserBridge
from zotero_research.online_routing import BrowserRoutes


def register(bridge, browser):
    return bridge.register(
        {"browser": browser, "tabs": [{"id": 1, "url": "https://example.com/"}]}
    )["session_id"]


def test_browser_permission_is_independent_and_persists(tmp_path):
    path = tmp_path / "browser-preferences.json"
    bridge = BrowserBridge(path)
    chrome, edge = register(bridge, "Chrome"), register(bridge, "Edge")
    state = bridge.set_enabled({"browser": "Chrome", "enabled": False})
    assert state["connected_browsers"] == ["Chrome", "Edge"]
    assert [s["id"] for s in state["sessions"]] == [edge]
    assert bridge.poll(chrome) == {"command": None}
    for call in (
        lambda: bridge.bind(chrome, 1),
        lambda: bridge.open_tab(chrome, "https://example.org/", lambda: None),
        lambda: bridge.request(chrome, {"action": "snapshot"}, lambda: None),
    ):
        with pytest.raises(ValueError, match="访问已关闭"):
            call()
    assert not bridge.pending
    assert [s["browser"] for s in BrowserRoutes(bridge, "Find a paper").sessions] == [
        "Edge"
    ]
    restored = BrowserBridge(path)
    register(restored, "Chrome")
    assert not restored.public()["sessions"]
    assert restored.public()["enabled"] == {"Chrome": False, "Edge": True}
    restored.set_enabled({"browser": "Chrome", "enabled": True})
    assert len(restored.public()["sessions"]) == 1


def test_switch_off_cancels_inflight_and_never_replays_queued_commands():
    bridge = BrowserBridge()
    sid = register(bridge, "Chrome")
    ready = threading.Event()

    def checked():
        if bridge.pending:
            ready.set()

    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(
            bridge.request, sid, {"action": "snapshot", "tab_id": 1}, checked
        )
        assert ready.wait(2)
        command = bridge.poll(sid)["command"]
        assert command
        ready.clear()
        second = pool.submit(
            bridge.request, sid, {"action": "search", "tab_id": 1}, checked
        )
        assert ready.wait(2)
        bridge.set_enabled({"browser": "Chrome", "enabled": False})
        cancel = bridge.poll(sid)["command"]
        assert cancel == {"action": "cancel", "target": command["id"]}
        for future in (first, second):
            with pytest.raises(ValueError, match="访问已关闭"):
                future.result(timeout=2)
        assert not bridge.result(
            sid, {"id": command["id"], "result": {"text": "late"}}
        )["accepted"]
        bridge.set_enabled({"browser": "Chrome", "enabled": True})
        assert bridge.poll(sid) == {"command": None}
        assert not bridge.pending and not bridge.running


def test_invalid_permission_file_does_not_enable_browsers(tmp_path):
    path = tmp_path / "browser-preferences.json"
    path.write_text('{"Chrome": "false"}', encoding="utf-8")
    assert BrowserBridge(path).public()["enabled"] == {"Chrome": False, "Edge": False}


def test_failed_persistence_does_not_change_access(tmp_path, monkeypatch):
    from zotero_research import paths

    bridge = BrowserBridge(tmp_path / "browser-preferences.json")
    register(bridge, "Chrome")

    def fail(*_):
        raise OSError("disk failure")

    monkeypatch.setattr(paths, "atomic_json", fail)
    with pytest.raises(OSError):
        bridge.set_enabled({"browser": "Chrome", "enabled": False})
    assert bridge.public()["enabled"]["Chrome"]
    assert len(bridge.public()["sessions"]) == 1


def test_browser_preferences_api_auth_validation_and_restart(tmp_path):
    headers = {"Authorization": "Bearer synthetic-token"}
    route = "/v1/browser/preferences"
    change = {"browser": "Chrome", "enabled": False}
    with TestClient(create_app("synthetic-token")) as client:
        assert client.put(route, json=change).status_code == 401
        assert (
            client.put(
                route, headers=headers | {"Origin": "https://example.org"}, json=change
            ).status_code
            == 403
        )
        for invalid in (
            {"browser": "Safari", "enabled": True},
            {"browser": [], "enabled": True},
            {"browser": "Chrome", "enabled": "false"},
        ):
            assert client.put(route, headers=headers, json=invalid).status_code == 422
        assert client.put(route, headers=headers, json=change).json()["enabled"] == {
            "Chrome": False,
            "Edge": True,
        }
    with TestClient(create_app("synthetic-token")) as client:
        assert not client.get("/v1/browser", headers=headers).json()["enabled"][
            "Chrome"
        ]
    assert json.loads(
        (tmp_path / "runtime-home/browser-preferences.json").read_text()
    ) == {"Chrome": False, "Edge": True}
