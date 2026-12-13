"""Search-result reading uses the discovery browser, including direct downloads."""

from pathlib import Path

import pytest

from zotero_research.browser_bridge import BrowserBridge
from zotero_research.fulltext_links import direct_pdf_url
from zotero_research.online_routing import AutoOnlinePaperReader, BrowserRoutes
from test_browser_bridge import Tokenizer
from test_browser_pdf import PDFBinding
from test_online_routing import connected


@pytest.mark.parametrize("browser", ["Chrome", "Edge"])
@pytest.mark.parametrize("pdf", [False, True])
def test_read_search_result_without_opening_a_second_primary_tab(
    monkeypatch, browser, pdf
):
    bridge = BrowserBridge()
    sid = connected(bridge, browser, [])
    other = "Edge" if browser == "Chrome" else "Chrome"
    connected(
        bridge, other, [(99, "https://publisher.example/article", "Other browser")]
    )
    opened, calls = [], []
    routes = BrowserRoutes(bridge, f"Find recent papers with {browser}")
    reader = AutoOnlinePaperReader(None, routes, lambda: None, Tokenizer())
    url = (
        "https://zenodo.org/api/records/123/files/paper.pdf/content"
        if pdf
        else "https://publisher.example/article"
    )
    row = {
        "title": "paper_file_name - repository" if pdf else "A research article",
        "url": url,
    }
    data = (Path(__file__).parent / "mac_fixtures/native-table.pdf").read_bytes()
    pdf_binding = PDFBinding(data)

    def open_tab(session, target, check):
        assert session == sid
        assert target == "https://www.bing.com/", (
            "A result must not create a download/navigation tab"
        )
        opened.append(target)
        bridge.update(session, {"tabs": [{"id": 1, "url": target}]})
        binding = bridge.bind(session, 1)

        def request(action, check, **args):
            check()
            calls.append((action, args))
            if action == "search":
                return {"kind": "results", "candidates": [row.copy()]}
            if action in {"read_pdf", "pdf_chunk", "pdf_release"}:
                assert pdf
                return pdf_binding.request(action, check, **args)
            assert action == "open" and not pdf
            return {
                "kind": "article",
                "url": url,
                "candidates": [
                    row
                    | {
                        "authors": ["A. Author"],
                        "year": "2026",
                        "sections": [
                            {
                                "title": "Results",
                                "text": "Verified body evidence. " * 60,
                            }
                        ],
                    }
                ],
            }

        monkeypatch.setattr(binding, "request", request)
        return binding

    monkeypatch.setattr(bridge, "open_tab", open_tab)
    results = reader.search("machine learning 2026")
    reader.accept_search(results)
    source = results["candidates"][0]["source"]
    read = reader.read(source, section=1)
    assert read["passage"]["text"]
    assert reader.binding.sid == sid
    assert len(opened) == 1
    assert [a for a, _ in calls if a in {"open", "read_pdf"}] == [
        "read_pdf" if pdf else "open"
    ]
    if pdf:
        assert "256" in read["passage"]["text"]
        assert next(args for action, args in calls if action == "read_pdf") == {
            "url": url
        }
    # Source validation still precedes any browser activity.
    before = len(calls)
    with pytest.raises(ValueError, match="只能打开"):
        reader.open_source("https://unobserved.example/other.pdf", source)
    assert len(calls) == before


@pytest.mark.parametrize(
    "path",
    ["/paper.pdf", "/files/paper.PDF/content", "/paper%2Epdf/download?download=1"],
)
def test_direct_pdf_transport_hint(path):
    assert direct_pdf_url("https://repository.example" + path)


@pytest.mark.parametrize(
    "path", ["/paper.pdf.html", "/article?file=paper.pdf", "/paper.pdf/references"]
)
def test_html_pages_are_not_pdf_transport_hints(path):
    assert not direct_pdf_url("https://repository.example" + path)


@pytest.mark.parametrize(
    "url,label",
    [
        ("https://repository.example/files/filename.pdf/content", "filename.pdf"),
        ("https://arxiv.org/pdf/2612.00002", "PDF · 2612.00002"),
    ],
)
def test_user_provided_pdf_url_can_be_opened_without_a_search_title(
    monkeypatch, url, label
):
    data = (Path(__file__).parent / "mac_fixtures/native-table.pdf").read_bytes()
    binding = PDFBinding(data)
    bridge = BrowserBridge()
    sid = connected(bridge, "Chrome", [])

    def open_tab(session, target, check):
        assert session == sid
        assert target == "https://www.bing.com/", (
            "Never navigate a primary tab to a download"
        )
        bridge.update(session, {"tabs": [{"id": 1, "url": target}]})
        lease = bridge.bind(session, 1)
        monkeypatch.setattr(lease, "request", binding.request)
        return lease

    monkeypatch.setattr(bridge, "open_tab", open_tab)
    reader = AutoOnlinePaperReader(
        None, BrowserRoutes(bridge, "Read " + url), lambda: None, Tokenizer()
    )
    opened = reader.open_source(url)
    assert opened["availability"] == "article_body"
    assert opened["candidates"][0]["title"] == label
    assert all(action != "open" for action, _ in binding.calls)


def test_pdf_from_an_observed_listing_link_keeps_discovery_lease(monkeypatch):
    bridge = BrowserBridge()
    sid = connected(
        bridge, "Chrome", [(1, "https://arxiv.org/list/cs.LG/current", "Recent papers")]
    )
    connected(bridge, "Edge", [(2, "https://arxiv.org/", "Different browser")])
    routes = BrowserRoutes(
        bridge, "Use Chrome to read https://arxiv.org/list/cs.LG/current"
    )
    reader = AutoOnlinePaperReader(None, routes, lambda: None, Tokenizer())
    lease = routes.bind("arxiv.org")
    pdf = PDFBinding(
        (Path(__file__).parent / "mac_fixtures/native-table.pdf").read_bytes()
    )
    target = "https://arxiv.org/pdf/2612.00002"

    def request(action, check, **args):
        if action == "open":
            return {
                "kind": "navigation",
                "url": lease.tab["url"],
                "links": [{"url": target, "text": "pdf"}],
            }
        return pdf.request(action, check, **args)

    monkeypatch.setattr(lease, "request", request)
    monkeypatch.setattr(
        bridge, "open_tab", lambda *a: pytest.fail("Duplicate navigation")
    )
    reader.open_source(lease.tab["url"])
    result = reader.open_source(target)
    assert result["availability"] == "article_body"
    assert reader.binding is lease and reader.binding.sid == sid
