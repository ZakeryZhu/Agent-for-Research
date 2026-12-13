import io
import struct
import threading
import time
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
import pytest
from fastapi.testclient import TestClient
from zotero_research.browser_bridge import BrowserBridge, safe_url, SESSION_TTL_SECONDS
from zotero_research.browser_host import read_frame, write_frame, MAX_FRAME
from zotero_research.browser_reader import BrowserPaperReader
from zotero_research.api import create_app


def session(bridge, name="Chrome", tab=1):
    return bridge.register(
        {
            "browser": name,
            "tabs": [
                {"id": tab, "title": "文献检索", "url": "https://kns.cnki.net/search"}
            ],
        }
    )["session_id"]


def wait_command(bridge, sid):
    for _ in range(100):
        command = bridge.poll(sid)["command"]
        if command:
            return command
        time.sleep(0.005)
    pytest.fail("command was not queued")


def test_task_tab_lease_and_session_isolation():
    bridge = BrowserBridge()
    chrome = session(bridge)
    edge = session(bridge, "Edge")
    bound = bridge.bind(chrome, 1)
    with pytest.raises(ValueError, match="另一项研究"):
        bridge.bind(chrome, 1)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(bound.request, "search", lambda: None, query="阎连科")
        command = wait_command(bridge, chrome)
        assert bridge.poll(edge)["command"] is None
        assert not bridge.result(
            edge, {"id": command["id"], "result": {"candidates": ["wrong"]}}
        )["accepted"]
        assert not future.done()
        assert bridge.result(
            chrome, {"id": command["id"], "result": {"candidates": ["right"]}}
        )["accepted"]
        assert future.result()["candidates"] == ["right"]
    bound.close()
    bridge.bind(chrome, 1).close()


@pytest.mark.parametrize("browser", ["Chrome", "Edge"])
def test_browser_can_open_task_page_without_existing_tabs(browser):
    bridge = BrowserBridge()
    sid = bridge.register({"browser": browser, "tabs": []})["session_id"]
    url = "https://www.webofscience.com/wos/woscc/basic-search"
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(bridge.open_tab, sid, url, lambda: None)
        command = wait_command(bridge, sid)
        assert command["action"] == "create_tab" and command["url"] == url
        bridge.result(
            sid,
            {
                "id": command["id"],
                "result": {"tab": {"id": 44, "url": url, "title": "WoS"}},
            },
        )
        binding = future.result(timeout=2)
        assert binding.browser == browser and binding.tab_id == 44
        binding.close()
    assert not bridge.pending and not bridge.leases


def test_browser_inventory_excludes_internal_pages_and_allows_more_than_twenty():
    bridge = BrowserBridge()
    tabs = [{"id": n, "url": f"https://example.com/{n}"} for n in range(30)]
    tabs.extend(
        [
            {"id": 31, "url": "https://127.0.0.1/private"},
            {"id": 32, "url": "chrome://settings"},
        ]
    )
    bridge.register({"browser": "Chrome", "tabs": tabs})
    assert len(bridge.public()["sessions"][0]["tabs"]) == 30


@pytest.mark.parametrize("browser", ["Chrome", "Edge"])
def test_new_site_accepts_browser_canonical_root_url(browser):
    bridge = BrowserBridge()
    sid = bridge.register({"browser": browser, "tabs": []})["session_id"]
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(
            bridge.open_tab, sid, "https://link.springer.com", lambda: None
        )
        command = wait_command(bridge, sid)
        assert command["url"] == "https://link.springer.com/"
        bridge.result(
            sid,
            {
                "id": command["id"],
                "result": {"tab": {"id": 44, "url": "https://link.springer.com/"}},
            },
        )
        binding = future.result(timeout=2)
        assert binding.tab["url"] == "https://link.springer.com/"
        binding.close()


@pytest.mark.parametrize(
    "returned", ["https://example.com/", "https://link.springer.com/other"]
)
def test_new_site_still_rejects_different_origin_or_path(returned):
    bridge = BrowserBridge()
    sid = bridge.register({"browser": "Chrome", "tabs": []})["session_id"]
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(
            bridge.open_tab, sid, "https://link.springer.com", lambda: None
        )
        command = wait_command(bridge, sid)
        bridge.result(
            sid, {"id": command["id"], "result": {"tab": {"id": 44, "url": returned}}}
        )
        with pytest.raises(ValueError, match="没有返回请求的网页"):
            future.result(timeout=2)
    assert not bridge.leases


def test_cancel_aborts_wait_and_rejects_late_result():
    bridge = BrowserBridge()
    sid = session(bridge)
    bound = bridge.bind(sid, 1)
    stop = threading.Event()

    def check():
        if stop.is_set():
            raise RuntimeError("cancelled")

    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(bound.request, "search", check, query="rhetoric")
        command = wait_command(bridge, sid)
        stop.set()
        with pytest.raises(RuntimeError, match="cancelled"):
            future.result(timeout=2)
    assert bridge.poll(sid)["command"] == {
        "action": "cancel",
        "target": command["id"],
        "tab_id": 1,
    }
    assert not bridge.result(sid, {"id": command["id"], "result": {"candidates": []}})[
        "accepted"
    ]
    bound.close()


@pytest.mark.parametrize("browser", ["Chrome", "Edge"])
def test_finish_research_releases_only_its_lease_and_acknowledges_return(browser):
    bridge = BrowserBridge()
    sid = session(bridge, browser)
    bound = bridge.bind(sid, 1)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(bound.request, "snapshot", lambda: None)
        command = wait_command(bridge, sid)
        assert command["lease_id"] == bound.lease
        bridge.result(sid, {"id": command["id"], "result": {"kind": "article"}})
        assert future.result()["kind"] == "article"
        finish = pool.submit(bound.close, return_to_app=True)
        command = wait_command(bridge, sid)
        assert (
            command["action"] == "finish_research"
            and command["lease_id"] == bound.lease
        )
        bridge.result(sid, {"id": command["id"], "result": {"minimized": 1}})
        assert finish.result() is True
    assert not bridge.leases and not bridge.running
    assert bound.close(return_to_app=True) is False


def test_old_or_disconnected_browser_cannot_hold_up_stop():
    bridge = BrowserBridge()
    sid = session(bridge)
    bound = bridge.bind(sid, 1)
    started = time.monotonic()
    assert bound.close(return_to_app=True) is False
    assert time.monotonic() - started < 1.2
    assert not bridge.leases and not bridge.pending


def test_disconnect_and_expired_session_cannot_silently_retarget():
    bridge = BrowserBridge()
    sid = session(bridge)
    bound = bridge.bind(sid, 1)
    bridge.disconnect(sid)
    session(bridge, "Edge")
    with pytest.raises(ValueError, match="断开"):
        bound.request("snapshot", lambda: None)
    sid = session(bridge)
    bridge.sessions[sid]["seen"] -= SESSION_TTL_SECONDS + 1
    assert sid not in [s["id"] for s in bridge.public()["sessions"]]
    with pytest.raises(ValueError, match="断开"):
        bridge.bind(sid, 1)


def test_backend_initialization_pause_keeps_the_original_browser_session():
    bridge = BrowserBridge()
    sid = session(bridge)
    bound = bridge.bind(sid, 1)
    # Simulate an initialization pause longer than the former 15-second TTL.
    bridge.sessions[sid]["seen"] -= 25
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(bound.request, "snapshot", lambda: None)
        command = wait_command(bridge, sid)
        bridge.result(sid, {"id": command["id"], "result": {"title": "Same page"}})
        assert future.result() == {"title": "Same page"}
    assert [s["id"] for s in bridge.public()["sessions"]] == [sid]
    bridge.disconnect(sid)
    replacement = session(bridge)
    assert replacement != sid
    with pytest.raises(ValueError, match="断开"):
        bound.request("snapshot", lambda: None)


@pytest.mark.parametrize(
    "url",
    [
        "http://kns.cnki.net",
        "https://127.0.0.1/a",
        "https://localhost/a",
        "https://user:pass@example.com",
        "file:///C:/private",
        "https://192.168.1.2",
        "https://example.com:2222",
    ],
)
def test_local_or_credential_urls_rejected(url):
    with pytest.raises(ValueError):
        safe_url(url)


def test_native_frames_handle_utf8_and_short_reads():
    buf = io.BytesIO()
    write_frame(buf, {"text": "阎连科 rhetoric"})
    buf.seek(0)
    assert read_frame(buf) == {"text": "阎连科 rhetoric"} and read_frame(buf) is None
    for raw in [
        b"a",
        struct.pack("<I", MAX_FRAME + 1),
        struct.pack("<I", 9) + b"{}",
        struct.pack("<I", 2) + b"[]",
    ]:
        with pytest.raises(ValueError):
            read_frame(io.BytesIO(raw))


class Tokenizer:
    def encode(self, text, **kwargs):
        return list(text)

    def decode(self, tokens):
        return "".join(tokens)


class FakeBinding:
    browser = "Chrome"
    tab = {"url": "https://kns.cnki.net/search", "title": "CNKI"}

    def __init__(self, results):
        self.results = iter(results)
        self.calls = []

    def request(self, action, check, **args):
        check()
        self.calls.append((action, args))
        return next(self.results)


def candidate(n=1, **kwargs):
    return {
        "title": f"阎连科小说翻译研究 {n}",
        "url": f"https://kns.cnki.net/article/{n}",
        "authors": ["测试作者"],
        "year": "2025",
        **kwargs,
    }


def test_real_receipt_distinguishes_candidate_abstract_and_body(monkeypatch):
    import thesis_research.tinyfish as tiny

    monkeypatch.setattr(
        tiny,
        "fetch_papers",
        lambda *a, **k: pytest.fail("Browser must never call TinyFish"),
    )
    binding = FakeBinding(
        [
            {"kind": "results", "candidates": [candidate()], "has_next": True},
            {
                "kind": "article",
                "candidates": [
                    candidate(
                        abstract="真实原始摘要。",
                        sections=[
                            {
                                "title": "结论",
                                "text": "本文研究翻译和叙事的关系。" * 100,
                            }
                        ],
                    )
                ],
            },
            {"kind": "results", "candidates": [candidate(2)]},
        ]
    )
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    result = reader.search("阎连科")
    reader.accept_search(result)
    source = next(iter(reader.papers))
    paper = reader.papers[source]
    assert not paper.get("abstract_read") and not paper.get("body_read")
    opened = reader.open_source(paper["url"], source)
    reader.accept_search(opened)
    assert paper.get("abstract_read") and not paper.get("body_read")
    result = reader.read(source)
    reader.accept(result)
    assert paper.get("body_read") or paper.get("conclusion_read")
    page2 = reader.search("阎连科", page=2)
    assert len(page2["candidates"]) == 1 and binding.calls[-1][0] == "next"
    reader.search("阎连科", page=1)
    assert len(binding.calls) == 3
    with pytest.raises(ValueError, match="顺序翻页"):
        reader.search("另一个词", page=3)


def test_unrelated_record_cannot_be_attached_to_requested_paper():
    reader = BrowserPaperReader(FakeBinding([]), lambda: None, Tokenizer())
    reader._ingest({"candidates": [candidate()]})
    source = next(iter(reader.papers))
    assert not reader._ingest(
        {
            "kind": "article",
            "candidates": [
                {
                    "title": "A wholly unrelated physics article",
                    "url": "https://example.com/other",
                    "abstract": "wrong",
                }
            ],
        },
        source,
    )
    assert "abstract" not in reader.papers[source]


def test_open_result_url_reports_candidates_without_claiming_article_read():
    page_url = "https://www.webofscience.com/wos/woscc/summary/test/relevance/1"
    binding = FakeBinding(
        [{"url": page_url, "kind": "results", "candidates": [candidate()]}]
    )
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    reader.allowed_urls.add(page_url)
    opened = reader.open_source(page_url)
    assert opened["availability"] == "search_results"
    assert len(opened["candidates"]) == 1
    assert not any(
        p.get("fetch_checked") or p.get("abstract_read") or p.get("body_read")
        for p in reader.papers.values()
    )


def test_empty_shell_error_is_not_cached_as_zero_hit_search():
    reader = BrowserPaperReader(
        FakeBinding([{"error": "检索结果尚未载入完成"}]), lambda: None, Tokenizer()
    )
    with pytest.raises(ValueError, match="尚未载入"):
        reader.search("translation")
    assert not reader.searches and not reader.papers
    assert reader.search_query is None and reader.search_page == 0


def test_browser_api_stays_authenticated_and_rejects_arbitrary_web_origins():
    with TestClient(create_app("synthetic-token")) as client:
        assert client.get("/v1/browser").status_code == 401
        headers = {"Authorization": "Bearer synthetic-token"}
        assert (
            client.get(
                "/v1/browser", headers=headers | {"Origin": "https://kns.cnki.net"}
            ).status_code
            == 403
        )
        status = client.get("/v1/browser", headers=headers).json()
        assert status["sessions"] == []
        assert status["enabled"] == {"Chrome": True, "Edge": True}
        response = client.post(
            "/v1/browser/hello", headers=headers, json={"browser": "Chrome", "tabs": []}
        )
        assert response.status_code == 200
        assert len(client.get("/v1/browser", headers=headers).json()["sessions"]) == 1


def test_store_preparation_api_keeps_legacy_export_and_authentication(monkeypatch):
    from zotero_research import browser_install

    calls = []

    def prepare(*, export_extension=True):
        calls.append(export_extension)
        return {
            "store_ready": True,
            "extension_path": "folder" if export_extension else None,
        }

    monkeypatch.setattr(browser_install, "install", prepare)
    with TestClient(create_app("synthetic-token")) as client:
        route = "/v1/browser/install?store=true"
        assert client.post(route, json={}).status_code == 401
        headers = {"Authorization": "Bearer synthetic-token"}
        assert (
            client.post(
                route, headers=headers | {"Origin": "https://example.com"}, json={}
            ).status_code
            == 403
        )
        assert not calls
        result = client.post(route, headers=headers, json={})
        assert result.json() == {"store_ready": True, "extension_path": None}
        assert (
            client.post("/v1/browser/install", headers=headers, json={}).json()[
                "extension_path"
            ]
            == "folder"
        )
        assert calls == [False, True]


def test_retry_returns_existing_task_without_rebinding_browser():
    from zotero_research.runtime import PluginWorkspace

    # A small store stub checks ordering without creating an actual research job.
    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def execute(self, *a):
            return self

        def fetchone(self):
            return ("task-a", 2)

    obj = object.__new__(PluginWorkspace)
    obj.lock = threading.Lock()
    obj.start_lock = threading.Lock()
    obj.store = SimpleNamespace(connect=Connection)
    obj.runtime = SimpleNamespace(
        registry=SimpleNamespace(task_scope=lambda tid: {"coverage": {"available": 1}})
    )
    result = obj.start("conversation-a", SimpleNamespace(request_id="same-request"))
    assert result["task_id"] == "task-a" and result["created"] is False
