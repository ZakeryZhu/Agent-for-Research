"""Citing-paper search remains scoped to one AGY task and its verified shortlist."""

import socket
import threading
import time
from types import SimpleNamespace as NS

import pytest

from zotero_research import agy_discovery as web, agy_citing
from zotero_research.agy_reading import prepare_reading
from zotero_research.tool_contracts import validate_arguments

HOME = "https://linguistics.example.org/~authors/"
HUB = HOME + "publications.html"
PDF = "https://research.example.net/archive/paper.pdf"
TITLE = "Comparing translation across two genres"
PAPERS = [
    dict(title="Different paper about translation", authors=["S. Yu"], source="W1"),
    dict(title=TITLE, authors=["J. Chen"], source="W2", doi="10.1111/x"),
]


def prepare(question="谁引用了这篇论文？列前五篇，挑一篇讲解全文。"):
    user = NS(
        permissions=NS(mode="full"), check_policy=None, mcp={"env": {}}, prompt=""
    )
    turn = NS(task_id="test", cancelled=threading.Event())
    events = []
    store = NS(record_event=lambda *args: events.append(args))
    runtime = NS(store=store)

    def miss(papers, check):
        events.append("index")
        return None, False

    runtime._agy_public_copies = NS(read=miss)
    citations = NS(check=lambda: None, instructions="trace only")
    prepare_reading(user, runtime, turn, question, citations, lambda text: None)
    reading = turn.agy_reading
    reading.shortlist = lambda: PAPERS
    return reading, events


def call(reading, **data):
    return reading.call(validate_arguments("agy_read_paper", data))


def sections(title=TITLE, author="J. Chen", length=2000):
    return [
        {"title": "1", "text": f"{title} {author}\n" + "x" * length},
        {"title": "2", "text": "Conclusions"},
    ]


@pytest.mark.parametrize(
    "case",
    [
        "verified",
        "different_title",
        "different_author",
        "changed",
        "cancel",
        "specific",
        "no_links",
        "denied",
        "site_only",
        "mismatch",
    ],
)
def test_wos_search_public_copy_follows_only_the_selected_record(monkeypatch, case):
    from zotero_research.agy_site import Site
    from zotero_research.agy_chrome import Unavailable
    from thesis_research.openalex import OpenAlex

    question = (
        "只在 Web of Science 查找并阅读一篇相关论文全文"
        if case == "site_only"
        else "请在 Chrome 的 Web of Science 找一篇并讲解论文全文"
    )
    reading, events = prepare(question)
    reading.runtime.settings = NS(
        openalex_enabled=lambda: True, openalex_key=lambda: None
    )
    attempts, urls = [], []
    record = "https://www.webofscience.com/wos/woscc/full-record/WOS:888"

    def search(site, query):
        site.rows = [
            dict(title=TITLE, url=record, links=[]),
            dict(title=PAPERS[0]["title"], url=record + "1", links=[]),
        ]
        site.wos_records = {(r["title"], r["url"]) for r in site.rows}
        return site.catalogue(1)

    def inspect(site, index):
        attempts.append(index)
        if case == "denied":
            raise Unavailable("chrome_permission_unavailable")
        if case in ("changed", "site_only"):
            raise Unavailable("page_changed")
        return site._indexed_record(site.rows[index - 1], index, set())

    def meta(index, title):
        return dict(
            title="Another work" if case == "mismatch" else title,
            doi="10.1111/x",
            authors=["J. Chen"],
            pdf_url="",
        )

    def fetch(url, *args):
        urls.append(url)
        return b"%PDF-1.7"

    def pdf(*args):
        return sections(
            title=PAPERS[0]["title"] if case == "different_title" else TITLE,
            author="I. Another" if case == "different_author" else "J. Chen",
        ), False

    monkeypatch.setattr(Site, "search", search)
    monkeypatch.setattr(Site, "_read", inspect)
    monkeypatch.setattr(OpenAlex, "resolve", meta)
    monkeypatch.setattr(web, "fetch", fetch)
    monkeypatch.setattr(web, "_extract_pdf", pdf)
    try:
        with pytest.raises(ValueError, match="public_search_not_requested"):
            call(reading, public_links=[PDF])
        assert (
            call(
                reading,
                query="translation",
                selection="specific" if case == "specific" else "choose_one",
            )["status"]
            == "choose_index"
        )
        prompt = call(reading, index=1)
        if case in {"site_only", "denied", "mismatch"}:
            assert prompt["status"] == (
                "choose_another_index" if case == "mismatch" else "blocked"
            )
            assert not urls
            return
        assert prompt["status"] == "search_public_sources" and prompt["title"] == TITLE
        if case == "cancel":
            reading.turn.cancelled.set()
            with pytest.raises(ValueError, match="client_task_not_active"):
                call(reading, public_links=[PDF])
            assert not urls
            return
        response = (
            call(reading)
            if case in {"specific", "no_links", "changed"}
            else call(reading, public_links=[PDF])
        )
        if case == "verified":
            assert response["status"] == "verified_text" and response["rank"] == 1
            assert (
                response["title"] == TITLE
                and response["site"] == "wos"
                and response["pages"] == 2
            )
        elif case == "specific":
            assert response["status"] == "blocked" and not urls
        else:
            assert response["status"] == "choose_another_index"
        if case == "changed":
            assert call(reading, index=2)["status"] == "search_public_sources"
            assert attempts == [1] and reading.site.browser_detached
        assert attempts == [1]
    finally:
        reading.close()


def test_author_page_to_paper_preserves_rank_and_paging(monkeypatch):
    reading, events = prepare()
    seen = []
    files = {
        HOME: b'<a href="publications.html">Selected <b>Publications</b></a>',
        HUB: f'<a href="unrelated.pdf">Unrelated</a><li>{TITLE} <a href="{PDF}">PDF</a></li>'.encode(),
        PDF: b"%PDF-1.6",
    }

    def fetch(url, check, until, clients):
        seen.append(url)
        return files[url]

    monkeypatch.setattr(web, "fetch", fetch)
    monkeypatch.setattr(
        web, "_extract_pdf", lambda *a: (sections(length=100000), False)
    )
    monkeypatch.setattr(
        agy_citing, "read_shortlist", lambda *a: pytest.fail("unexpected Chrome")
    )
    with pytest.raises(ValueError, match="not_requested"):
        call(reading, public_links=[HOME])
    assert call(reading)["status"] == "search_public_sources"
    first = call(reading, public_links=[HOME])
    assert first["rank"] == 2 and first["source"] == "W2" and first["url"] == PDF
    assert first["pages"] == 2 and first["next_offset"] == 96000
    last = call(reading, offset=first["next_offset"])
    assert last["next_offset"] is None and last["text"].endswith("Conclusions")
    assert events.count("index") == 1 and seen == [HOME, HUB, PDF]
    assert reading.client.prompt.count("search_web") >= 1
    with pytest.raises(ValueError, match="not_requested"):
        call(reading, public_links=[PDF])


@pytest.mark.parametrize(
    "pages,cut",
    [
        (sections(author="Mary Lee"), False),
        (sections(title="A different title"), False),
        (sections(), True),
        (sections()[:1], False),
        (sections(length=30), False),
    ],
)
def test_incomplete_or_wrong_copy_is_rejected(monkeypatch, pages, cut):
    monkeypatch.setattr(web, "_extract_pdf", lambda *a: (pages, cut))
    assert not web.verified(b"%PDF", {web.normal(TITLE): PAPERS[1]}, PDF, lambda: None)


@pytest.mark.parametrize(
    "url",
    [
        "file:///C:/library/a.pdf",
        "https://127.0.0.1/x.pdf",
        "https://[::1]/p",
        "https://localhost/abc",
        "https://x.local/paper",
        "https://author.example.org:444/abc",
        "https://user:pass@example.org/scan",
        HOME + "a.pdf?auth=abc",
        HOME + "%2e%2e/pass",
        HOME + "logout",
        HOME + "account/save",
        "http://author.example.org/p.pdf",
    ],
)
def test_no_unsafe_links(url):
    assert not web.safe_link(url)


def test_legacy_author_links_only_use_tls(monkeypatch):
    seen = []

    def serve(url, check, until, clients):
        seen.append(url)
        return (
            b"%PDF-1.7"
            if url == PDF
            else b'<a href="http://research.example.net/archive/paper.pdf#page=1">Comparing translation across two genres</a>'
        )

    monkeypatch.setattr(web, "fetch", serve)
    monkeypatch.setattr(web, "_extract_pdf", lambda *a: (sections(), False))
    result = web.Discovery().read(
        PAPERS,
        [
            "http://user:pass@localhost/secret",
            "http://linguistics.example.org/%7Eauthors/publications.html#selected",
        ],
        lambda: None,
        lambda *a, **kw: None,
    )
    assert result["url"] == PDF and seen == [HUB, PDF]


def test_no_private_dns_or_redirect(monkeypatch):
    addresses = [(None, None, None, None, (a, 443)) for a in ["8.8.8.8", "192.168.1.1"]]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: addresses)
    monkeypatch.setattr(web.httpx, "Client", lambda **kw: pytest.fail("private IP"))
    assert web.fetch(PDF, lambda: None, time.monotonic() + 4, {}) is None
    seen = []

    def redirect(url, check, until, clients):
        seen.append(url)
        return "https://127.0.0.1/data"

    monkeypatch.setattr(web, "fetch", redirect)
    assert not web.Discovery().read(PAPERS, [HOME], lambda: None, lambda *a, **k: None)
    assert seen == [HOME]


@pytest.mark.parametrize("links", [[], [HOME, HOME], [HOME, HUB]])
def test_native_miss_resumes_one_managed_job(monkeypatch, links):
    reading, events = prepare()
    seen = []
    opened = []

    def miss(url, check, until, clients):
        seen.append(url)
        return b"Abstract. No full text"

    def chrome(papers, check, event, limits, *, clock):
        opened.append(papers)
        return dict(papers[0], text="Verified document", via="agy_chrome")

    monkeypatch.setattr(web, "fetch", miss)
    monkeypatch.setattr(agy_citing, "read_shortlist", chrome)
    assert call(reading)["status"] == "search_public_sources"
    if links:
        assert (
            call(reading, public_links=links[:1])["status"] == "search_public_sources"
        )
    result = call(reading, public_links=links[1:])
    assert result["rank"] == 1 and result["via"] == "agy_chrome"
    assert call(reading) == result
    assert opened == [PAPERS] and events.count("index") == 1
    assert seen == list(dict.fromkeys(links))


def test_limits_and_permission_changes(monkeypatch):
    restricted, _ = prepare("只在 Springer 找引用这篇的前五篇，挑一篇读全文")
    assert restricted.discovery is None
    with pytest.raises(ValueError, match="not_requested"):
        call(restricted, public_links=[PDF])
    reading, _ = prepare()
    assert call(reading)["status"] == "search_public_sources"
    reading.client.permissions.mode = "ask"
    with pytest.raises(ValueError, match="policy_changed"):
        call(reading, public_links=[HOME])
    with pytest.raises(ValueError, match="invalid_tool_arguments"):
        validate_arguments("agy_read_paper", {"public_links": [HOME] * 4})


def test_explicit_site_never_uses_another_site_or_an_old_copy(monkeypatch):
    from zotero_research import agy_public as public

    cache = public.PublicCopies()
    paper = dict(PAPERS[1], pdf_url=PDF)
    cache.items[cache.key(paper)] = (time.monotonic(), dict(paper, url=PDF))
    monkeypatch.setattr(public, "get", lambda *a: pytest.fail("out of scope"))
    assert cache.read([paper], lambda: None, limits=("springer.com",)) == (None, False)
    assert cache.read([paper], lambda: None)[1]


def test_hub_author_page_and_metadata(monkeypatch):
    reading, _ = prepare()
    files = {
        HOME: b'<a href="http://linguistics.example.org/%7Echen/">J. Chen</a>',
        "https://linguistics.example.org/~chen/": b'<a href="../~authors/publications.html">Papers</a>',
        HUB: f'<meta name="citation_pdf_url" content="{PDF}">'.encode(),
        PDF: b"%PDF-1.7",
    }
    monkeypatch.setattr(web, "fetch", lambda url, check, until, clients: files[url])
    monkeypatch.setattr(web, "_extract_pdf", lambda *a: (sections(), False))
    assert call(reading)["status"] == "search_public_sources"
    assert call(reading, public_links=[HOME])["source"] == "W2"


def test_cancelled_public_fetch_never_opens_browser(monkeypatch):
    reading, _ = prepare()
    assert call(reading)["status"] == "search_public_sources"

    def cancel(url, check, until, clients):
        reading.turn.cancelled.set()
        check()

    monkeypatch.setattr(web, "fetch", cancel)
    monkeypatch.setattr(
        agy_citing, "read_shortlist", lambda *a: pytest.fail("cancelled")
    )
    with pytest.raises(ValueError, match="client_task_not_active"):
        call(reading, public_links=[HOME])


def test_only_one_transport_retry_no_repeat_for_empty_page(monkeypatch):
    seen = []

    def transient(url, check, until, clients):
        seen.append(url)
        if url == HOME:
            raise web.httpx.ReadTimeout("slow link")
        return None

    monkeypatch.setattr(web, "fetch", transient)
    discovery = web.Discovery()
    assert not discovery.read(
        PAPERS, [HOME, HOME, HUB], lambda: None, lambda *a, **kw: None
    )
    assert seen == [HOME, HOME, HUB]
