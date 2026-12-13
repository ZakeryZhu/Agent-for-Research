"""A failed public service can continue in the task's authorized browser."""

import pytest

from thesis_research import tinyfish
from zotero_research.browser_bridge import BrowserBridge
from zotero_research.online_routing import AutoOnlinePaperReader, BrowserRoutes
from zotero_research.settings import Settings, Vault
from test_browser_bridge import Tokenizer
from test_online_routing import connected
from test_zotero_adapter import MemoryVault


@pytest.mark.parametrize("browser", ["Chrome", "Edge"])
@pytest.mark.parametrize(
    "failure", ["timeout", "auth", "response_format", "no_key", "disabled"]
)
def test_public_failure_continues_once_in_dedicated_browser_tab(
    monkeypatch, tmp_path, browser, failure
):
    bridge = BrowserBridge()
    sid = connected(
        bridge, browser, [(1, "https://private.example/account", "Private")]
    )
    events, notices, opened, calls, cloud_calls = [], [], [], [], []

    def cloud(*args, **kwargs):
        cloud_calls.append(1)
        raise tinyfish.TinyFishSearchError("synthetic failure", code=failure)

    def open_tab(session, url, check):
        check()
        opened.append((session, url))
        bridge.update(session, {"tabs": [{"id": 2, "url": url}]})
        return bridge.bind(session, 2)

    monkeypatch.setattr(tinyfish, "search_papers", cloud)
    monkeypatch.setattr(bridge, "open_tab", open_tab)
    routes = BrowserRoutes(bridge, "Find public information")
    settings = Settings(tmp_path, "public-search-test", Vault("fixture", MemoryVault()))
    if failure != "no_key":
        settings.save_tinyfish({"api_key": "secret"})
    if failure == "disabled":
        settings.save_tinyfish({"enabled": False})
        assert settings.tinyfish_status()["has_key"]
    reader = AutoOnlinePaperReader(
        settings.tinyfish_key(),
        routes,
        lambda: None,
        Tokenizer(),
        notices.append,
        events.append,
    )

    def request(action, **args):
        calls.append((action, args))
        return {
            "kind": "results",
            "has_next": True,
            "candidates": [
                {
                    "title": "An observed public result",
                    "url": "https://publisher.example/paper",
                }
            ],
        }

    monkeypatch.setattr(reader, "_request", request)
    first = reader.search("exact original query", domain_type="web")
    assert opened == [(sid, "https://www.bing.com/")]
    assert calls == [("search", {"query": "exact original query"})]
    assert first["transport"] == "local_browser" and first["domain_type"] == "web"
    source = first["candidates"][0]["source"]
    assert reader.papers[source]["source_kind"] == "webpage"
    reader.search("exact original query", page=2, domain_type="web")
    assert calls[-1][0] == "next"
    reader.search("another query", domain_type="web")
    assert len(cloud_calls) == (0 if failure in {"no_key", "disabled"} else 1)
    assert len(opened) == 1
    assert "private.example" not in reader.allowed_urls
    assert events[-1]["purpose"] == (
        "public_search"
        if failure in {"no_key", "disabled"}
        else "public_search_fallback"
    )
    routes.close()
    assert not bridge.leases


def test_fallback_preserves_explicit_public_domain_and_filters_other_hits(monkeypatch):
    bridge = BrowserBridge()
    connected(bridge, "Chrome", [])
    reader = AutoOnlinePaperReader(
        None, BrowserRoutes(bridge, "Find on Wikipedia"), lambda: None, Tokenizer()
    )
    queries = []
    monkeypatch.setattr(
        reader.routes,
        "public_search",
        lambda check: type(
            "Binding",
            (),
            {"tab": {"url": "https://www.bing.com/"}, "describe": lambda self: {}},
        )(),
    )

    def request(action, **args):
        queries.append(args["query"])
        return {
            "kind": "results",
            "candidates": [
                {
                    "title": "Requested domain result",
                    "url": "https://en.wikipedia.org/wiki/Rhetoric",
                },
                {
                    "title": "Another website result",
                    "url": "https://other.example/article",
                },
            ],
        }

    monkeypatch.setattr(reader, "_request", request)
    result = reader.search("rhetoric", domain_type="web")
    assert queries == ["(rhetoric) (site:wikipedia.org)"]
    assert len(result["candidates"]) == 1
    assert result["candidates"][0]["url"].startswith("https://en.wikipedia.org/")


@pytest.mark.parametrize("browser", ["Chrome", "Edge"])
@pytest.mark.parametrize("targeted", [False, True])
def test_browser_alone_searches_pages_and_reads_without_tinyfish(
    tmp_path, monkeypatch, browser, targeted
):
    settings = Settings(tmp_path, "browser-only", Vault("fixture", MemoryVault()))
    settings.save_tinyfish({"api_key": "saved-secret", "enabled": False})
    for name in ("search_papers", "fetch_papers", "fetch_records"):
        monkeypatch.setattr(
            tinyfish, name, lambda *a, **kw: pytest.fail("TinyFish was disabled")
        )
    bridge, opened, actions, events = BrowserBridge(), [], [], []
    sid = connected(bridge, browser, [])
    question = "Find rhetoric papers" + (
        " at https://publisher.example/search" if targeted else ""
    )
    routes = BrowserRoutes(bridge, question)
    reader = AutoOnlinePaperReader(
        settings.tinyfish_key(),
        routes,
        lambda: None,
        Tokenizer(),
        on_route=events.append,
    )
    paper = {
        "title": "Rhetoric in research",
        "url": "https://publisher.example/article",
        "authors": ["A. Scholar"],
        "year": "2020",
    }

    def open_tab(session, url, check):
        check()
        assert session == sid
        opened.append(url)
        bridge.update(session, {"tabs": [{"id": len(opened), "url": url}]})
        return bridge.bind(session, len(opened))

    def request(action, **kwargs):
        actions.append(action)
        if action in {"search", "next"}:
            return {
                "kind": "results",
                "has_next": action == "search",
                "candidates": [paper.copy()],
            }
        return {
            "kind": "article",
            "url": paper["url"],
            "candidates": [
                paper
                | {
                    "sections": [
                        {"title": "Body", "text": "Actual source prose. " * 60}
                    ]
                }
            ],
        }

    monkeypatch.setattr(bridge, "open_tab", open_tab)
    monkeypatch.setattr(reader, "_request", request)
    first = reader.search("rhetoric", domain_type="research_paper")
    reader.accept_search(first)
    source = first["candidates"][0]["source"]
    assert reader.search("rhetoric", page=2)["next_page"] is None
    assert actions[:2] == ["search", "next"]
    reader.open_source(paper["url"], source)
    assert "Actual source prose." in reader.read(source, section=1)["passage"]["text"]
    assert opened[0] == (
        "https://publisher.example/search" if targeted else "https://www.bing.com/"
    )
    assert all(e["transport"] == "local_browser" for e in events)
    assert settings.tinyfish_status()["has_key"]
    routes.close()
    assert not bridge.leases


def test_no_fallback_without_task_authorization_and_no_cached_failed_query(monkeypatch):
    bridge = BrowserBridge()
    reader = AutoOnlinePaperReader(
        "secret", BrowserRoutes(bridge, "Search"), lambda: None, Tokenizer()
    )
    calls = []

    def fail(*a, **kw):
        calls.append(1)
        raise tinyfish.TinyFishSearchError("failure", code="timeout", attempts=3)

    monkeypatch.setattr(tinyfish, "search_papers", fail)
    connected(bridge, "Chrome", [])  # Connected after the task was authorized.
    monkeypatch.setattr(
        bridge, "open_tab", lambda *a: pytest.fail("unapproved session")
    )
    for _ in range(2):
        result = reader.search("same query")
        assert result["search_error"]["attempts"] == 3
    assert len(calls) == 2 and not reader.searches


def test_disconnected_browser_and_cancelled_task_do_not_open_another_browser(
    monkeypatch,
):
    bridge = BrowserBridge()
    sid = connected(bridge, "Chrome", [])
    routes = BrowserRoutes(bridge, "Search")
    bridge.disconnect(sid)
    connected(bridge, "Edge", [])
    monkeypatch.setattr(
        bridge, "open_tab", lambda *a: pytest.fail("unapproved session")
    )
    with pytest.raises(ValueError, match="没有本轮"):
        routes.public_search(lambda: None)
    routes = BrowserRoutes(bridge, "Search")

    def cancelled():
        raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        routes.public_search(cancelled)


@pytest.mark.parametrize("browser", ["Chrome", "Edge"])
@pytest.mark.parametrize("path", ["open", "read", "prefetch"])
def test_failed_fetch_continues_reading_original_source_without_repeated_cloud_waits(
    monkeypatch, browser, path
):
    bridge = BrowserBridge()
    connected(bridge, browser, [])
    routes = BrowserRoutes(bridge, "Find and read public information")
    notices, events, cloud, opened = [], [], [], []
    reader = AutoOnlinePaperReader(
        "secret", routes, lambda: None, Tokenizer(), notices.append, events.append
    )
    paper = {
        "title": "Actual source title",
        "url": "https://publisher.example/article",
        "source_kind": "webpage",
        "authors": ["A. Scholar"],
        "year": "2020",
    }

    def fail(*a, **kw):
        cloud.append(1)
        raise tinyfish.TinyFishSearchError(
            "Synthetic timeout", code="timeout", attempts=3
        )

    def open_tab(sid, url, check):
        check()
        opened.append(url)
        bridge.update(sid, {"tabs": [{"id": len(opened), "url": url}]})
        return bridge.bind(sid, len(opened))

    monkeypatch.setattr(tinyfish, "fetch_papers", fail)
    monkeypatch.setattr(tinyfish, "fetch_records", fail)
    monkeypatch.setattr(tinyfish, "search_papers", lambda *a, **kw: [paper.copy()])
    monkeypatch.setattr(bridge, "open_tab", open_tab)
    monkeypatch.setattr(
        reader,
        "_request",
        lambda *a, **kw: {
            "kind": "article",
            "url": paper["url"],
            "candidates": [
                paper
                | {
                    "sections": [
                        {
                            "title": "Original body",
                            "text": "Verified original prose. " * 50,
                        }
                    ]
                }
            ],
        },
    )
    if path == "prefetch":
        result = reader.search("original query", domain_type="web")
        assert (
            len(result["candidates"]) == 1
            and result["fetch_error"]["code"] == "timeout"
        )
        assert not opened  # Fetch failure does not throw away successful search hits.
    else:
        reader.papers["〔网1〕"] = paper | {"source": "〔网1〕"}
    reader.exposed.add("〔网1〕")
    if path == "open":
        result = reader.open_source(paper["url"], "〔网1〕")
        assert result["candidates"]
    result = reader.read("〔网1〕", section=1)
    assert "Verified original prose" in result["passage"]["text"]
    assert len(cloud) == 1 and opened == [paper["url"]]
    assert any(e.get("purpose") == "public_fetch_fallback" for e in events)
    assert reader.papers["〔网1〕"]["transport"] == "local_browser"
    # Another hit in the same task must not spend another timeout on fetch.
    monkeypatch.setattr(
        tinyfish,
        "search_papers",
        lambda *a, **kw: [
            paper
            | {
                "url": "https://another.example/article",
                "title": "Another actual source",
            }
        ],
    )
    reader.search("next query", domain_type="web")
    assert len(cloud) == 1
    routes.close()


def test_fetch_failure_without_browser_stays_a_reported_failure(monkeypatch):
    reader = AutoOnlinePaperReader(
        "secret", BrowserRoutes(BrowserBridge(), "Read"), lambda: None, Tokenizer()
    )
    reader.allowed_urls.add("https://publisher.example/article")

    def fail(*a, **kw):
        raise tinyfish.TinyFishSearchError("Synthetic timeout", code="timeout")

    monkeypatch.setattr(tinyfish, "fetch_records", fail)
    result = reader.open_source("https://publisher.example/article")
    assert result["fetch_error"]["code"] == "timeout" and not result["candidates"]


def test_browser_web_source_rejects_text_from_an_unrelated_url():
    reader = AutoOnlinePaperReader(
        "secret", BrowserRoutes(BrowserBridge(), "Read"), lambda: None, Tokenizer()
    )
    source = "〔网1〕"
    reader.papers[source] = {
        "source": source,
        "source_kind": "webpage",
        "title": "Same visible title",
        "url": "https://publisher.example/original",
    }
    rows = reader._ingest(
        {
            "kind": "article",
            "candidates": [
                {
                    "title": "Same visible title",
                    "url": "https://unrelated.example/page",
                    "sections": [{"title": "Text", "text": "Unrelated body"}],
                }
            ],
        },
        source,
    )
    assert not rows and not reader.papers[source].get("sections")
