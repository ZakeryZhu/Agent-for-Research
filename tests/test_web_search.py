"""General web discovery, original text receipts, routing and resume regression."""

import pytest
import tiktoken

from thesis_research import tinyfish, online_history
from zotero_research.browser_bridge import BrowserBridge
from zotero_research.online_routing import (
    AutoOnlinePaperReader,
    BrowserRoutes,
    requested_domains,
)
from test_online_review_coverage import Store


URL = "https://zh.wikipedia.org/wiki/Example_theorem"
LEAD = "示例定理讨论产权与交易成本。这里是百科开头的定义，不是论文摘要。"
BODY = "## 适用条件\n\n这些是原页面中明确列出的假设和适用条件。"


def make_reader(question="去维基百科查这个定理", bridge=None):
    return AutoOnlinePaperReader(
        "fixture-key",
        BrowserRoutes(bridge or BrowserBridge(), question),
        lambda: None,
        tiktoken.get_encoding("cl100k_base"),
    )


def install_upstream(monkeypatch):
    calls = []

    def request(method, url, key, check, **kwargs):
        calls.append((method, url, kwargs))
        if url == tinyfish.SEARCH_URL:
            return {
                "results": [
                    {
                        "title": "示例定理",
                        "url": URL,
                        "snippet": "仅用于发现的检索片段。",
                    },
                    {"title": "Unrelated", "url": "https://notwikipedia.org/other"},
                    {"title": "Private", "url": "https://127.0.0.1/private"},
                ]
            }
        assert kwargs["json"]["urls"] == [URL]
        return {
            "results": [
                {
                    "url": URL,
                    "final_url": URL,
                    "title": "示例定理 - 维基百科",
                    "text": LEAD + "\n\n" + BODY,
                    "links": [
                        {"text": "说明", "url": "https://example.org/actual-link"}
                    ],
                }
            ]
        }

    monkeypatch.setattr(tinyfish, "_request_json", request)
    return calls


@pytest.mark.parametrize(
    "question, expected",
    [
        ("你找一下维基百科怎么解释这个定律的", ["wikipedia.org"]),
        ("Find Coase theorem on Wikipedia", ["wikipedia.org"]),
        ("不用维基百科，在 WoS 检索", ["webofscience.com"]),
        ("从 https://zh.wikipedia.org/wiki/Example 找定义", ["wikipedia.org"]),
    ],
)
def test_named_public_site_without_article_url(question, expected):
    assert requested_domains(question) == expected


@pytest.mark.parametrize("connected", [False, True])
def test_wikipedia_uses_web_discovery_and_reads_lead_without_browser_gate(
    monkeypatch, connected
):
    calls = install_upstream(monkeypatch)
    bridge = BrowserBridge()
    if connected:
        bridge.register(
            {"browser": "Chrome", "tabs": [{"id": 1, "url": URL, "title": "Existing"}]}
        )
    reader = make_reader(bridge=bridge)
    result = reader.search("示例定理")  # No URL or type supplied by the model.
    assert calls[0][2]["params"] == {
        "query": "示例定理",
        "domain_type": "web",
        "include_domains": "wikipedia.org",
    }
    assert len(result["candidates"]) == 1 and not bridge.leases
    item = result["candidates"][0]
    assert item["source_kind"] == "webpage" and item["body_available"]
    assert "abstract" not in item and LEAD not in str(result)
    reader.accept_search(result)
    assert reader.coverage()["body_papers_read"] == 0
    page = reader.read(item["source"])
    assert page["passage"]["text"] == LEAD and page["passage"]["kind"] == "网页正文"
    reader.accept(page)
    assert reader.coverage()["body_papers_read"] == 1
    assert reader.coverage()["original_abstracts_read"] == 0
    assert reader.tokens_read > 0
    assert "网页开头" in reader.read(item["source"])["status"]
    assert len(calls) == 2


def test_general_site_uses_web_search_even_with_connected_tab(monkeypatch):
    calls = install_upstream(monkeypatch)
    bridge = BrowserBridge()
    bridge.register(
        {
            "browser": "Chrome",
            "tabs": [{"id": 1, "url": "https://docs.example.org/", "title": "Docs"}],
        }
    )
    reader = make_reader("查找公开官网说明", bridge)
    reader.search("example docs", ["docs.example.org"], domain_type="web")
    assert calls[0][2]["params"]["include_domains"] == "docs.example.org"
    assert calls[0][2]["params"]["domain_type"] == "web" and not bridge.leases


def test_web_and_paper_cache_are_distinct_and_resume_preserves_type(
    monkeypatch, tmp_path
):
    calls = install_upstream(monkeypatch)
    reader = tinyfish.OnlinePaperReader(
        "fixture-key", [], lambda: None, tiktoken.get_encoding("cl100k_base")
    )
    reader.search("same query", ["wikipedia.org"])
    # A prior paper query must not suppress discovery/extraction as a webpage.
    reader.search("same query", ["wikipedia.org"], domain_type="web")
    assert [
        c[2]["params"]["domain_type"] for c in calls if c[1] == tinyfish.SEARCH_URL
    ] == ["research_paper", "web"]
    store = Store(tmp_path / "sources.sqlite")
    online_history.save(reader, store, "c", "t")
    resumed = tinyfish.OnlinePaperReader(
        "fixture-key", [], lambda: None, tiktoken.get_encoding("cl100k_base")
    )
    online_history.restore(resumed, store, "c", "t")
    count = len(calls)
    resumed.search("same query", ["wikipedia.org"], domain_type="web")
    assert len(calls) == count


def test_discovered_links_open_but_guessed_or_private_urls_never_fetch(monkeypatch):
    calls = install_upstream(monkeypatch)
    reader = make_reader()
    result = reader.search("示例定理")
    reader.accept_search(result)
    before = len(calls)
    with pytest.raises(ValueError, match="只能打开"):
        reader.open_source("https://zh.wikipedia.org/wiki/Guessed")
    with pytest.raises(ValueError):
        reader.open_source("https://127.0.0.1/private")
    assert len(calls) == before
    opened = reader.open_source(URL, result["candidates"][0]["source"])
    assert opened["cached"] and opened["availability"] == "webpage_body"
    assert reader.coverage()["body_papers_read"] == 0
    assert "https://example.org/actual-link" in reader.known_urls()
    assert len(calls) == before


def test_webpages_keep_first_paragraph_and_do_not_merge_similar_titles():
    text = "# Overview\n\nA short official explanation.\n\n## Details\n\nFurther requirements."
    reading = tinyfish._read_web_record({"text": text})
    assert reading["sections"][0]["text"].startswith("# Overview\n\nA short")
    assert "abstract" not in reading and len(reading["sections"]) == 2
    left = {
        "source_kind": "webpage",
        "title": "Overview",
        "url": "https://example.org/a",
    }
    right = left | {"url": "https://example.org/b"}
    assert not tinyfish.same_paper(left, right)
    assert tinyfish.same_paper(left, left | {"title": "Updated overview"})


def test_invalid_search_type_is_rejected_before_network(monkeypatch):
    monkeypatch.setattr(
        tinyfish, "_request_json", lambda *a, **kw: pytest.fail("unexpected network")
    )
    with pytest.raises(ValueError, match="domain_type"):
        make_reader().search("example", domain_type="unknown")
