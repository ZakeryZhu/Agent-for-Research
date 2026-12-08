import pytest
from zotero_research.browser_bridge import BrowserBridge
from zotero_research.online_routing import (
    BrowserRoutes,
    AutoOnlinePaperReader,
    requested_domains,
)
from test_browser_bridge import Tokenizer


def connected(bridge, browser, tabs):
    return bridge.register(
        {
            "browser": browser,
            "tabs": [
                {"id": ident, "url": url, "title": title} for ident, url, title in tabs
            ],
        }
    )["session_id"]


def test_routes_by_website_in_both_browsers_and_prefers_search_page():
    bridge = BrowserBridge()
    chrome = connected(
        bridge,
        "Chrome",
        [
            (1, "https://kns.cnki.net/kcms/detail/1", "翻译旧文章"),
            (2, "https://kns.cnki.net/kns8s/defaultresult/index", "阎连科旧检索"),
        ],
    )
    edge = connected(
        bridge,
        "Edge",
        [(3, "https://www.webofscience.com/wos/woscc/smart-search", "rhetoric旧检索")],
    )
    routes = BrowserRoutes(bridge, "在知网和 WoS 找文献")
    assert routes.requested == ["cnki.net", "webofscience.com"]
    cnki = routes.bind("cnki.net")
    wos = routes.bind("webofscience.com")
    assert (cnki.sid, cnki.tab_id) == (chrome, 2)
    assert (wos.sid, wos.tab_id) == (edge, 3)
    bridge.update(
        chrome,
        {
            "tabs": [
                {
                    "id": 2,
                    "url": "https://kns.cnki.net/kns8s/defaultresult/index",
                    "title": "另一个新标题",
                }
            ]
        },
    )
    assert routes.bind("cnki.net") is cnki
    routes.close()
    assert not bridge.leases


def test_new_or_unconnected_tabs_cannot_enter_an_active_task():
    bridge = BrowserBridge()
    routes = BrowserRoutes(bridge, "在知网检索")
    connected(bridge, "Edge", [(2, "https://kns.cnki.net/search", "知网")])
    with pytest.raises(ValueError, match="尚未连接知网"):
        routes.bind("cnki.net")
    assert BrowserRoutes(bridge, "在知网检索").bind("cnki.net").browser == "Edge"


@pytest.mark.parametrize("browser", ["Chrome", "Edge"])
def test_explicit_connected_entry_wins_over_older_result_tab(browser):
    bridge = BrowserBridge()
    basic = "https://www.webofscience.com/wos/woscc/basic-search"
    connected(
        bridge,
        browser,
        [
            (1, "https://www.webofscience.com/wos/woscc/summary/old/1", "Old query"),
            (9, basic, "Document Search"),
        ],
    )
    routes = BrowserRoutes(bridge, "请从 " + basic + " 检索 translation。")
    assert routes.bind("webofscience.com").tab_id == 9
    routes.close()
    assert (
        BrowserRoutes(bridge, "在 WoS 检索 translation").bind("webofscience.com").tab_id
        == 1
    )


def test_explicit_url_opens_in_authorized_browser_without_page_connection(monkeypatch):
    bridge = BrowserBridge()
    sid = connected(bridge, "Chrome", [(1, "https://kns.cnki.net/search", "CNKI")])
    routes = BrowserRoutes(
        bridge, "从 https://www.webofscience.com/wos/woscc/basic-search 检索"
    )
    calls = []

    def opened(session, url, check):
        check()
        calls.append((session, url))
        bridge.update(session, {"tabs": [{"id": 9, "title": "WoS", "url": url}]})
        return bridge.bind(session, 9)

    monkeypatch.setattr(bridge, "open_tab", opened)
    assert routes.bind("webofscience.com").tab_id == 9
    assert calls == [(sid, "https://www.webofscience.com/wos/woscc/basic-search")]
    routes.close()


def test_new_pages_in_existing_browser_are_automatically_available():
    bridge = BrowserBridge()
    sid = connected(bridge, "Edge", [])
    routes = BrowserRoutes(bridge, "在知网检索")
    bridge.update(sid, {"tabs": [{"id": 3, "url": "https://kns.cnki.net/search"}]})
    assert routes.bind("cnki.net").browser == "Edge"
    routes.close()


def test_unrelated_browser_tabs_do_not_enter_model_context():
    bridge = BrowserBridge()
    connected(bridge, "Chrome", [(1, "https://private.example/account", "private")])
    reader = AutoOnlinePaperReader(
        None, BrowserRoutes(bridge, "在知网检索"), lambda: None, Tokenizer()
    )
    assert "private.example" not in reader.mode_note
    assert "https://private.example/account" not in reader.allowed_urls


def test_invalid_source_cannot_create_tab(monkeypatch):
    bridge = BrowserBridge()
    connected(bridge, "Chrome", [])
    reader = AutoOnlinePaperReader(
        None, BrowserRoutes(bridge, "知网"), lambda: None, Tokenizer()
    )
    monkeypatch.setattr(
        bridge, "open_tab", lambda *a: pytest.fail("invalid source opened")
    )
    with pytest.raises(ValueError, match="只能打开"):
        reader.open_source("https://kns.cnki.net/guessed")


def test_multi_site_search_has_distinct_sources_and_independent_paging(monkeypatch):
    bridge = BrowserBridge()
    connected(
        bridge,
        "Chrome",
        [
            (1, "https://kns.cnki.net/search", "知网"),
            (2, "https://www.webofscience.com/search", "WoS"),
        ],
    )
    routes = BrowserRoutes(bridge, "在知网和WoS找文献")
    reader = AutoOnlinePaperReader(None, routes, lambda: None, Tokenizer())
    calls = []

    def request(action, **args):
        host = reader.binding.tab["url"].split("/")[2]
        calls.append((host, action, args))
        n = len(calls)
        return {
            "kind": "results",
            "has_next": True,
            "candidates": [
                {"title": f"{host} paper {n}", "url": f"https://{host}/article/{n}"}
            ],
        }

    monkeypatch.setattr(reader, "_request", request)
    a = reader.search("translation", ["cnki.net"])
    reader.accept_search(a)
    b = reader.search("translation", ["webofscience.com"])
    reader.accept_search(b)
    c = reader.search("translation", ["cnki.net"], page=2)
    assert len(reader.papers) == 3
    assert a["candidates"][0]["source"] != b["candidates"][0]["source"]
    assert calls[-1][:2] == ("kns.cnki.net", "next")
    assert c["next_page"] == 3
    assert len(reader.searches) == 3
    assert not any(
        word in reader.mode_note for word in ("旧检索", "Chrome", "TinyFish")
    )
    routes.close()


def test_named_site_defaults_from_question_and_never_falls_back_to_cloud(monkeypatch):
    import thesis_research.tinyfish as tiny

    monkeypatch.setattr(
        tiny,
        "search_papers",
        lambda *a, **k: pytest.fail("private-site request leaked to cloud"),
    )
    bridge = BrowserBridge()
    routes = BrowserRoutes(bridge, "在知网帮我找五篇翻译相关的文献")
    reader = AutoOnlinePaperReader("key", routes, lambda: None, Tokenizer())
    with pytest.raises(ValueError, match="尚未连接知网"):
        reader.search("翻译")
    with pytest.raises(ValueError, match="尚未连接知网"):
        reader.search("翻译", ["kns.cnki.net"])
    reader.allowed_urls.add("https://kns.cnki.net/article/1")
    with pytest.raises(ValueError, match="尚未连接知网"):
        reader.open_source("https://kns.cnki.net/article/1")


def test_general_search_remains_cloud_without_arbitrarily_using_a_connected_site(
    monkeypatch,
):
    from thesis_research.tinyfish import OnlinePaperReader

    bridge = BrowserBridge()
    connected(bridge, "Edge", [(1, "https://kns.cnki.net/search", "知网")])
    reader = AutoOnlinePaperReader(
        "key", BrowserRoutes(bridge, "找翻译研究"), lambda: None, Tokenizer()
    )
    got = []
    monkeypatch.setattr(
        OnlinePaperReader,
        "search",
        lambda self, q, domains, **kw: got.append((q, domains)) or {"candidates": []},
    )
    reader.search("translation")
    assert got == [("translation", [])] and not bridge.leases
    assert requested_domains(
        "不要在知网找，去 https://www.webofscience.com/wos/woscc/smart-search"
    ) == ["webofscience.com"]


def test_browser_sources_cannot_be_read_by_cloud_after_disconnect(monkeypatch):
    import thesis_research.tinyfish as tiny

    monkeypatch.setattr(
        tiny,
        "fetch_papers",
        lambda *a, **k: pytest.fail("browser source went to cloud"),
    )
    bridge = BrowserBridge()
    sid = connected(bridge, "Chrome", [(1, "https://kns.cnki.net/search", "知网")])
    reader = AutoOnlinePaperReader(
        "key", BrowserRoutes(bridge, "知网"), lambda: None, Tokenizer()
    )
    reader.papers["〔网1〕"] = {
        "source": "〔网1〕",
        "title": "article",
        "url": "https://kns.cnki.net/article/1",
        "transport": "local_browser",
    }
    reader.exposed.add("〔网1〕")
    bridge.disconnect(sid)
    with pytest.raises(ValueError, match="断开"):
        reader._load("〔网1〕")


@pytest.mark.parametrize("browser", ["Chrome", "Edge"])
def test_generic_publisher_search_uses_real_site_not_public_discovery(
    monkeypatch, browser
):
    from thesis_research.tinyfish import OnlinePaperReader

    bridge = BrowserBridge()
    connected(
        bridge,
        browser,
        [
            (1, "https://publisher.example/doi/full/10.1234/old", "Old article"),
            (2, "https://publisher.example/action/doSearch?q=old", "Search"),
        ],
    )
    routes = BrowserRoutes(bridge, "在 https://publisher.example 检索 rhetoric")
    reader = AutoOnlinePaperReader("key", routes, lambda: None, Tokenizer())
    monkeypatch.setattr(
        OnlinePaperReader,
        "search",
        lambda *a, **k: pytest.fail("silently replaced site search"),
    )
    calls = []

    def request(action, **args):
        calls.append((reader.binding.tab_id, action, args))
        return {
            "kind": "results",
            "candidates": [
                {
                    "title": "A readable relevant paper",
                    "url": "https://publisher.example/doi/full/10.1234/new",
                }
            ],
        }

    monkeypatch.setattr(reader, "_request", request)
    result = reader.search("rhetoric", ["www.publisher.example"])
    assert calls == [(2, "search", {"query": "rhetoric"})]
    assert result["candidates"][0]["title"] == "A readable relevant paper"
    assert requested_domains("在打开的tylor francis搜rhetoric") == ["tandfonline.com"]
    routes.close()


@pytest.mark.parametrize("cloud_miss", [False, True])
def test_public_candidate_read_reuses_browser_even_after_previous_cloud_miss(
    monkeypatch, cloud_miss
):
    from thesis_research.tinyfish import EXTRACTOR_VERSION
    from zotero_research.browser_bridge import BrowserBinding

    bridge = BrowserBridge()
    connected(
        bridge,
        "Chrome",
        [(1, "https://publisher.example/action/doSearch?q=rhetoric", "Search")],
    )
    reader = AutoOnlinePaperReader(
        "key", BrowserRoutes(bridge, "读检索结果"), lambda: None, Tokenizer()
    )
    source = "〔网1〕"
    url = "https://publisher.example/doi/full/10.1234/new"
    reader.papers[source] = {
        "source": source,
        "title": "A readable relevant paper",
        "url": url,
        "fetch_checked": cloud_miss,
        "extractor_version": EXTRACTOR_VERSION,
    }
    reader.exposed.add(source)
    calls = []

    def request(binding, action, check, **args):
        calls.append((binding.browser, action))
        return {
            "url": url,
            "kind": "article",
            "candidates": [
                {
                    "title": "A readable relevant paper",
                    "url": url,
                    "authors": ["A. Scholar"],
                    "year": "2020",
                    "sections": [
                        {"title": "Adaptation", "text": "Actual original body. " * 40}
                    ],
                }
            ],
        }

    monkeypatch.setattr(BrowserBinding, "request", request)
    monkeypatch.setattr(
        reader,
        "_cloud",
        lambda *a, **k: pytest.fail("connected publisher body sent to cloud"),
    )
    result = reader.read(source, section=1)
    assert calls == [("Chrome", "open")]
    assert "Actual original body" in result["passage"]["text"]
    assert reader.papers[source]["transport"] == "local_browser"
    reader.routes.close()


def test_open_public_candidate_promotes_transport_after_verified_article(monkeypatch):
    from zotero_research.browser_reader import BrowserPaperReader
    from test_browser_bridge import FakeBinding

    reader = BrowserPaperReader(FakeBinding([]), lambda: None, Tokenizer())
    source = "〔网1〕"
    url = "https://publisher.example/article/1"
    reader.papers[source] = {"source": source, "url": url, "title": "Actual paper"}
    reader._ingest(
        {
            "kind": "article",
            "candidates": [
                {"url": url, "title": "Actual paper", "abstract": "Original abstract"}
            ],
        },
        source,
    )
    assert reader.papers[source]["transport"] == "local_browser"


@pytest.mark.parametrize("browser", ["Chrome", "Edge"])
@pytest.mark.parametrize("domain_type", ["web", "research_paper"])
def test_library_search_keeps_explicit_site_for_every_search_type(
    monkeypatch, browser, domain_type
):
    from thesis_research.tinyfish import OnlinePaperReader

    bridge = BrowserBridge()
    connected(
        bridge,
        browser,
        [(1, "https://lib.hust.edu.cn/index.html#/resource", "华中科技大学图书馆")],
    )
    routes = BrowserRoutes(bridge, "通过华科图书馆找 translation and society")
    reader = AutoOnlinePaperReader("key", routes, lambda: None, Tokenizer())
    monkeypatch.setattr(
        OnlinePaperReader,
        "search",
        lambda *a, **k: pytest.fail("specified library fell back to public search"),
    )
    calls = []

    def request(action, **args):
        calls.append((action, args))
        return {
            "kind": "results",
            "candidates": [
                {
                    "title": "Translation and society",
                    "url": "https://lib.hust.edu.cn/asset/detail/0/123",
                }
            ],
        }

    monkeypatch.setattr(reader, "_request", request)
    result = reader.search("translation and society", domain_type=domain_type)
    assert calls == [("search", {"query": "translation and society"})]
    assert result["candidates"][0]["url"].startswith("https://lib.hust.edu.cn/")
    with pytest.raises(ValueError, match="更换检索网站需要用户同意"):
        reader.search("translation", ["webofscience.com"])
    routes.close()


def test_explicit_library_failure_and_disconnect_do_not_change_transport(monkeypatch):
    from thesis_research.tinyfish import OnlinePaperReader

    bridge = BrowserBridge()
    question = "从 https://lib.hust.edu.cn/index.html#/resource 找文献"
    monkeypatch.setattr(
        OnlinePaperReader,
        "search",
        lambda *a, **k: pytest.fail("unexpected public search"),
    )
    reader = AutoOnlinePaperReader(
        "key", BrowserRoutes(bridge, question), lambda: None, Tokenizer()
    )
    with pytest.raises(ValueError, match="尚未连接"):
        reader.search("translation", domain_type="web")
    connected(
        bridge,
        "Chrome",
        [(1, "https://lib.hust.edu.cn/index.html#/resource", "Library")],
    )
    reader = AutoOnlinePaperReader(
        "key", BrowserRoutes(bridge, question), lambda: None, Tokenizer()
    )

    def unavailable(*args, **kwargs):
        raise ValueError("检索结果尚未载入完成")

    monkeypatch.setattr(reader, "_request", unavailable)
    with pytest.raises(ValueError, match="尚未载入"):
        reader.search("translation")
    reader.routes.close()
