"""Adversarial pairs for browser-first and index-first paper reading."""

from contextlib import contextmanager, nullcontext
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest

from thesis_research.paper_hunt import PaperHunt
from thesis_research.openalex import OpenAlex
from zotero_research import agy_site, public_pdf, shortlist_reading, agy_public
from zotero_research.browser_bridge import BrowserBridge, BrowserBinding
from zotero_research.browser_reader import BrowserPaperReader
from zotero_research.online_routing import AutoOnlinePaperReader, BrowserRoutes
from zotero_research.client_public import PublicReading
from test_agy_citing import paper, snap
from test_browser_bridge import FakeBinding
from test_browser_pdf import PDFBinding
from test_online_routing import connected
from test_paper_hunt_clients import task, client
from test_wos_refresh import TextTokenizer, article, published
from test_api_citation_shortlist import tools, paper as indexed

TAYLOR = "https://www.tandfonline.com/doi/full/10.1080/01234.2026.1790"
PDF = TAYLOR.replace("/full/", "/pdf/")
ACL = "https://aclanthology.org/P17-2041/"
TITLE = "Mac 研究流程测试"
RAW = (Path(__file__).parent / "mac_fixtures/native-table.pdf").read_bytes()


def forbid(*args, **kwargs):
    pytest.fail("Unrequested network operation")


def noop(*args, **kwargs):
    pass


def body():
    return published()["candidates"][0]["sections"]


def hunt_for(reader, mode="choose_one"):
    h = PaperHunt(reader, noop)
    h.configure(mode, True)
    return h


@pytest.mark.parametrize("browser", ["Chrome", "Edge"])
@pytest.mark.parametrize("already_open", [True, False])
@pytest.mark.parametrize("format_", ["pdf", "html"])
def test_signed_in_publisher_is_first_and_only_route(
    monkeypatch, browser, already_open, format_
):
    bridge = BrowserBridge()
    other = "Edge" if browser == "Chrome" else "Chrome"
    tabs = [(8, "https://www.tandfonline.com/search", "Search")]
    connected(bridge, other, tabs)
    sid = connected(bridge, browser, tabs)
    routes = BrowserRoutes(
        bridge, f"在 {browser} 的 Taylor & Francis 找一篇相关论文讲解全文"
    )
    reader = AutoOnlinePaperReader(None, routes, noop, TextTokenizer())
    item = dict(title=TITLE, url=TAYLOR, authors=["Author"], year="2026")
    actions = []
    pdf = PDFBinding(RAW)

    def request(binding, action, check, **kw):
        assert binding.sid == sid
        actions.append(action)
        if action == "search":
            return dict(kind="results", candidates=[item])
        if action == "open":
            assert kw["url"] == TAYLOR
            return dict(
                kind="article",
                url=TAYLOR,
                candidates=[dict(item, sections=body() if format_ == "html" else [])],
                links=[dict(text="PDF", url=PDF)],
            )
        return pdf.request(action, check, **kw)

    monkeypatch.setattr(BrowserBinding, "request", request)
    monkeypatch.setattr(public_pdf, "read", forbid)
    monkeypatch.setattr(OpenAlex, "resolve", forbid)
    h = hunt_for(reader)
    results = h.run("search", "", lambda: reader.search("translation"))
    reader.accept_search(results)
    s = results["candidates"][0]["source"]
    if already_open:
        h.run("open", s, lambda: reader.open_source(TAYLOR, s), TAYLOR)
    h.run("read", s, lambda: reader.read(s))
    h.run("read", s, lambda: reader.read(s))
    assert h.selected == s and reader.pages[s]
    assert actions[:2] == ["search", "open"] and actions.count("open") == 1
    assert actions.count("read_pdf") == int(format_ == "pdf")
    if format_ == "pdf":
        assert "256" in reader.pages[s][0]["text"]
        assert actions[-1] == "pdf_release"


def origin(rows, *pages):
    conn = FakeBinding(pages)
    conn.tab = dict(url="https://www.webofscience.com/wos/woscc/summary/", title="WoS")
    r = BrowserPaperReader(conn, noop, TextTokenizer())
    r.openalex_enabled = True
    candidates = r._ingest(dict(kind="results", candidates=rows))
    r.exposed.update(r.papers)
    return r, [p["source"] for p in candidates]


@pytest.mark.parametrize(
    "case", ["authorized", "denied", "gate", "permission", "only", "no_pdf"]
)
def test_wos_uses_browser_then_same_article_only(monkeypatch, case):
    url = "https://publisher.example/read"
    record = dict(
        kind="article", candidates=[article()], links=[dict(text="Full text", url=url)]
    )
    response = {
        "authorized": published(),
        "denied": dict(status="access_denied"),
        "gate": dict(status="needs_user"),
        "permission": dict(status="permission_required"),
        "no_pdf": dict(kind="article", candidates=[dict(article(), url=url)]),
    }.get(case, {})
    monkeypatch.setattr("time.sleep", lambda _: None)
    r, (s,) = origin([article()], record, response, published())
    if case == "only":
        r.read_limits = ("webofscience.com",)
    h = hunt_for(r)
    events = []

    def resolve(index, key):
        assert [a[1]["url"] for a in r.binding.calls] == [article()["url"], url]
        events.append(key)
        return dict(article(), pdf_url=ACL + "dummy.pdf" if case != "no_pdf" else "")

    def download(link, title, check, *, indexed):
        assert title == article()["title"] and indexed
        events.append(link)
        return link, body()

    monkeypatch.setattr(OpenAlex, "resolve", resolve)
    monkeypatch.setattr(public_pdf, "read", download)
    out = h.run("read", s, lambda: r.read(s))
    assert bool(h.selected) == (case in {"authorized", "denied", "gate"})
    if case == "denied":
        assert len(events) == 2 and r.papers[s]["transport"] == "open_pdf"
    if case == "permission":
        assert out["fulltext_status"] == "permission"
    if case == "only":
        assert len(r.binding.calls) == 1
    if case == "gate":
        assert [a[0] for a in r.binding.calls] == ["open", "open", "snapshot"]
        assert h.selected == s and r.pages[s]
    assert len(events) == {"denied": 2, "no_pdf": 1}.get(case, 0)


def test_wos_sixth_record_resolves_once(monkeypatch):
    rows = [article(i) for i in range(1, 7)]
    r, sources = origin(rows, *[dict(kind="article", candidates=[x]) for x in rows])
    h = hunt_for(r)
    seen = []

    def resolve(index, key):
        seen.append(key)
        i = int(key.split(".")[-1])
        return dict(article(i), pdf_url=ACL + "full.pdf" if i == 6 else "")

    monkeypatch.setattr(OpenAlex, "resolve", resolve)
    monkeypatch.setattr(public_pdf, "read", lambda url, *a, **kw: (url, body()))
    for s in sources:
        h.run("read", s, lambda: r.read(s))
        h.run("read", s, lambda: r.read(s))
    assert h.selected == sources[-1]
    assert len(set(seen)) == len(seen) == len(r.binding.calls) == 6


@pytest.mark.parametrize("strict", [True, False])
def test_doi_redirect_rechecks_the_newly_discovered_repository(monkeypatch, strict):
    a = article()
    doi = "https://doi.org/" + a["doi"]
    r, (s,) = origin(
        [a],
        dict(kind="article", candidates=[a], links=[dict(text="Full text", url=doi)]),
        dict(kind="article", candidates=[dict(a, url=ACL)]),
    )
    r.openalex_enabled = False
    if strict:
        r.read_limits = ("webofscience.com",)
    visited = []

    def download(link, *args, **kwargs):
        visited.append(link)
        return link, body()

    monkeypatch.setattr(public_pdf, "read", download)
    h = hunt_for(r)
    h.run("read", s, lambda: r.read(s))
    assert visited == ([] if strict else [ACL.rstrip("/") + ".pdf"])
    assert bool(h.selected) != strict


@pytest.mark.parametrize(
    "escape", ["%2F", "%2e", "%25", "%00", "%5C", "%3F", "%23", "%0A"]
)
def test_only_safe_escapes_in_indexed_repository_filenames(escape):
    link = "https://repository.essex.ac.uk/25963/1/T%26T1589-Skoufaki-F%20%5BSS%5D.pdf"
    assert public_pdf.public_url(link, indexed=True) == link
    assert not public_pdf.public_url(link)
    assert not public_pdf.public_url(link.replace("%20", escape), indexed=True)
    assert not public_pdf.public_url(link + "?session=1234", indexed=True)


@pytest.mark.parametrize(
    "client_name", ["codex", "dsh", "workbuddy", "claude", "antigravity"]
)
def test_public_reader_allows_late_candidates_without_duplicate_fetch(
    client_name, monkeypatch
):
    tool = PublicReading(task(), client(), "讲解一篇文献", client_name)
    called = []

    def lookup(link, title, check):
        called.append(link)
        if len(called) == 11:
            return dict(text="Paper text", pages=9, title=title)

    monkeypatch.setattr(public_pdf, "text_copy", lookup)
    for i in range(1, 12):
        url = f"https://arxiv.org/pdf/2101.{i:04}"
        for _ in range(2):
            result = tool.call(f"Article number {i}", url, 0, "choose_one")
    assert len(called) == 11 and result["status"] == "verified_text"


def test_agy_sixth_reader_is_a_valid_candidate(monkeypatch):
    site = agy_site.Site("wos", noop, noop)
    site.rows = [paper(i) for i in range(1, 7)]
    calls = []
    monkeypatch.setattr(site, "_read", lambda i: calls.append(i) or (i == 6))
    for n in (1, 2, 3, 4, 5, 5, 6):
        found = site.read(n)
    assert found and calls == [1, 2, 3, 4, 5, 6]


@pytest.mark.parametrize("visible", [True, False])
def test_agy_uses_its_own_chrome_before_public_copy(monkeypatch, visible):
    site = agy_site.Site("wos", noop, noop)
    site.rows = [dict(paper(), links=[TAYLOR], public=[PDF])]
    events = []

    @contextmanager
    def background(link, allowed):
        assert allowed(link)
        events.append("browser")
        try:
            yield 10, link
        finally:
            events.append("closed")

    tabs = SimpleNamespace(
        original={},
        background=background,
        read=lambda *_: snap(paper()) if visible else "abstract",
    )
    monkeypatch.setattr(agy_site.chrome, "lease", lambda *a: nullcontext(tabs))
    monkeypatch.setattr(
        agy_site, "text_copy", lambda *a: events.append("public") or dict(text="text")
    )
    assert site.read(1)["rank"] == 1
    assert events == ["browser", "closed"] + ([] if visible else ["public"])


@pytest.mark.parametrize("result", ["fast", "failed", "cancelled"])
def test_parallel_citing_file_selection_is_isolated(monkeypatch, result):
    _, reader = tools()
    for i in (1, 2, 3):
        reader.papers[str(i)] = dict(indexed(i), source=str(i))
    reader.index_only = True
    started = threading.Event()
    release = threading.Event()
    exited = threading.Event()
    both = threading.Event()
    calls = []
    main = threading.current_thread()

    def fetch(row, url, poll):
        calls.append(row["source"])
        if row["source"] == "1":
            started.set()
            try:
                assert release.wait(3)
                row.update(sections=body(), fetch_checked=True)
                poll()
            finally:
                exited.set()
        else:
            assert started.is_set()
            both.set()
            if result == "fast":
                row.update(sections=body(), fetch_checked=True)
            elif result == "failed":
                raise ValueError("no PDF")

    def active():
        assert threading.current_thread() is main
        if result == "cancelled" and both.is_set():
            raise RuntimeError("turn cancelled")

    reader.check = active
    monkeypatch.setattr(shortlist_reading, "open_copy", fetch)
    try:
        if result == "cancelled":
            with pytest.raises(RuntimeError, match="turn cancelled"):
                shortlist_reading.read_one(reader, ["1", "2"], noop)
        else:
            if result == "failed":
                # A failed alternative cannot prevent a slower success.
                original = fetch

                def fail_second(row, url, poll):
                    try:
                        original(row, url, poll)
                    finally:
                        if row["source"] == "2":
                            release.set()

                monkeypatch.setattr(shortlist_reading, "open_copy", fail_second)
            chosen = shortlist_reading.read_one(reader, ["1", "2"], noop)
            assert chosen == ("2" if result == "fast" else "1")
    finally:
        release.set()
        assert exited.wait(3)
    assert both.is_set() and calls == ["1", "2"]
    assert not reader.papers["3"].get("sections")
    assert bool(reader.papers["1"].get("sections")) == (result == "failed")
    assert not reader.delivered


@pytest.mark.parametrize("second", ["browser", "public", "none"])
def test_overlapping_wos_misses_never_race_the_browser(monkeypatch, second):
    records = [article(1), article(2)]
    r, (a, b) = origin(
        records,
        dict(kind="article", candidates=[records[0]]),
        published(2)
        if second == "browser"
        else dict(kind="article", candidates=[records[1]]),
    )
    h = hunt_for(r)
    started = threading.Event()
    release = threading.Event()
    done = threading.Event()
    main = threading.current_thread()
    original = r.binding.request

    def request(*args, **kwargs):
        assert threading.current_thread() is main
        if r.binding.calls:
            assert started.wait(2) and not done.is_set()
        return original(*args, **kwargs)

    def lookup(index, key):
        i = int(key.split(".")[-1])
        if i == 1:
            started.set()
            try:
                assert release.wait(3)
                index.check()
            finally:
                done.set()
            return records[0]
        if second == "none":
            release.set()
            return records[1]
        assert second == "public"
        return dict(records[1], pdf_url=ACL.rstrip("/") + ".pdf")

    monkeypatch.setattr(OpenAlex, "resolve", lookup)
    monkeypatch.setattr(public_pdf, "read", lambda url, *a, **kw: (url, body()))
    monkeypatch.setattr(r.binding, "request", request)
    try:
        with r.public_batch(h):
            h.run("read", a, lambda: r.read(a))
            h.run("read", b, lambda: r.read(b))
        assert h.selected == (b if second != "none" else "")
    finally:
        release.set()
        assert done.wait(3)
    assert [kw["url"] for _, kw in r.binding.calls] == [x["url"] for x in records]
    assert not r.papers[a].get("sections")
    if second != "none":
        h.run("read", b, lambda: r.read(b))
        assert r.pages[b]
        assert len(r.binding.calls) == 2


def test_no_implicit_fallback_when_verified_tab_was_closed(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    rows = [article(1), article(2)]
    r, (a, b) = origin(rows, dict(status="needs_user"), dict(error="tab closed"))
    r.openalex_enabled = False
    h = hunt_for(r, "specific")
    assert h.run("read", a, lambda: r.read(a))["fulltext_status"] == "verification_lost"
    assert h.run("read", b, forbid)["fulltext_status"] == "pinned"
    assert len(r.binding.calls) == 2 and not h.selected


@pytest.mark.parametrize("selection", ["specific", "choose_one"])
def test_gate_keeps_authenticated_article(monkeypatch, selection):
    monkeypatch.setattr("time.sleep", lambda _: None)
    monkeypatch.setattr(public_pdf, "read", forbid)
    initial = article()
    initial["url"] = TAYLOR
    page = published()
    page["url"] = page["candidates"][0]["url"] = TAYLOR
    r, (s,) = origin([initial], dict(status="needs_user"), page)
    r.openalex_enabled = False
    h = hunt_for(r, selection)
    h.run("read", s, lambda: r.read(s))
    assert r.papers[s]["sections"] and len(r.binding.calls) == 2
    assert h.selected == s and r.binding.calls[-1][0] == "snapshot"


def test_nonbrowser_public_match_never_starts_chrome(monkeypatch):
    bridge = BrowserBridge()
    connected(
        bridge, "Chrome", [(7, "https://publisher.example/my-research", "Research")]
    )
    reader = AutoOnlinePaperReader(
        None, BrowserRoutes(bridge, "联网读一篇论文"), noop, TextTokenizer()
    )
    monkeypatch.setattr(bridge, "open_tab", forbid)
    monkeypatch.setattr(bridge, "bind", forbid)
    monkeypatch.setattr(public_pdf, "read", lambda url, *a, **kw: (url, body()))
    s = "〔网1〕"
    reader.papers[s] = dict(indexed(1), source=s)
    reader.exposed.add(s)
    h = hunt_for(reader)
    h.run("read", s, lambda: reader.read(s))
    assert h.selected == s and reader.papers[s]["transport"] == "open_pdf"


def test_agy_reaches_later_citing_candidates(monkeypatch):
    papers = [dict(indexed(i), source=str(i)) for i in range(1, 12)]

    def fetch(link, p, check):
        if p["source"] == "11":
            return dict(source="11", text="complete")

    monkeypatch.setattr(agy_public, "indexed_copy", lambda *_: "")
    monkeypatch.setattr(agy_public, "extract", fetch)
    assert agy_public.find_one(papers, noop)["source"] == "11"


def test_agy_page_twenty_one_does_not_reopen_first_result(monkeypatch):
    from zotero_research.agy_reading import Reading
    from zotero_research.tool_contracts import validate_arguments

    turn = task()
    guided = Reading(turn, turn, client(), "wos", None, "找一篇读全文", noop)
    guided.selection = "choose_one"
    site = guided.site = agy_site.Site("wos", noop, noop)
    site.rows = [dict(paper(i), links=[]) for i in range(1, 51)]
    tried = []

    def open_paper(i):
        tried.append(i)
        if i == 21:
            return dict(title=paper(i)["title"], text="全文", rank=i)

    monkeypatch.setattr(site, "_read", open_paper)

    def call(**kwargs):
        return guided.call(validate_arguments("agy_read_paper", kwargs))

    assert call(query="translation")["next_page"] == 2
    for i in range(1, 21):
        result = call(index=i)
    assert result["untried_page"] == 2
    assert call(page=2)["records"][0]["title"] == paper(21)["title"]
    assert call(page=2, index=1)["rank"] == 21
    assert tried == list(range(1, 22))
    guided.close()


def test_partial_text_or_preview_cannot_win_over_verified_copy(monkeypatch):
    a = article(1)
    r, (s,) = origin(
        [a],
        dict(
            kind="article",
            candidates=[
                dict(
                    a,
                    sections=[dict(title="Intro", text="Partial content. " * 160)],
                    body_truncated=True,
                )
            ],
        ),
    )
    h = hunt_for(r)
    monkeypatch.setattr(
        OpenAlex, "resolve", lambda *args: dict(a, pdf_url=ACL.rstrip("/") + ".pdf")
    )
    monkeypatch.setattr(public_pdf, "read", lambda url, *args, **kw: (url, body()))
    h.run("read", s, lambda: r.read(s))
    assert h.selected == s
    assert r.papers[s]["transport"] == "open_pdf"
    assert all("Partial" not in p["text"] for p in r.pages[s])


@pytest.mark.parametrize("kind", ["needs_user", "access_denied", "permission_required"])
def test_gated_publisher_url_is_not_replayed_anonymously(monkeypatch, kind):
    monkeypatch.setattr("time.sleep", lambda _: None)
    r, (s,) = origin(
        [dict(title=TITLE, url=TAYLOR)], dict(status=kind), dict(status="access_denied")
    )
    h = hunt_for(r)
    monkeypatch.setattr(public_pdf, "read", forbid)
    monkeypatch.setattr(OpenAlex, "resolve", forbid)
    h.run("read", s, lambda: r.read(s))
    h.run("read", s, lambda: r.read(s))
    assert not h.selected and len(r.binding.calls) == 1 + int(kind == "needs_user")


def test_metadata_only_question_makes_no_public_read(monkeypatch):
    monkeypatch.setattr(public_pdf, "read", forbid)
    monkeypatch.setattr(OpenAlex, "resolve", forbid)
    r, (s,) = origin([article()], dict(kind="article", candidates=[article()]))
    h = hunt_for(r, "lookup")
    h.run("open", s, lambda: r.open_source(article()["url"], s))
    assert not h.selected and not r.delivered and len(r.binding.calls) == 1


def test_preview_and_abstract_never_count_as_full_text(monkeypatch):
    a = article()
    r, (s,) = origin(
        [a],
        dict(
            kind="article", status="preview_only", candidates=[dict(a, sections=body())]
        ),
    )
    r.openalex_enabled = False
    monkeypatch.setattr(public_pdf, "read", forbid)
    h = hunt_for(r)
    for _ in range(2):
        out = h.run("read", s, lambda: r.read(s))
        assert out["fulltext_status"] == "denied" and not out.get("passage")
    assert not h.selected and not r.delivered and len(r.binding.calls) == 1


def test_strict_scope_rejects_redirect_even_when_title_matches():
    r, (s,) = origin([article()], published())
    r.read_limits = ("webofscience.com",)
    with pytest.raises(ValueError, match="限定"):
        r.read(s)
    assert not r.papers[s].get("sections")


def test_duplicate_miss_after_three_minutes_still_uses_saved_result(monkeypatch):
    from thesis_research import paper_hunt

    now = [0]
    monkeypatch.setattr(paper_hunt, "time", SimpleNamespace(monotonic=lambda: now[0]))
    tool = PublicReading(task(), client(), "解释一篇", "codex")
    monkeypatch.setattr(public_pdf, "text_copy", noop)
    assert tool.call(TITLE, PDF, 0, "choose_one")["status"] == "unavailable"
    now[0] = 181
    monkeypatch.setattr(public_pdf, "text_copy", forbid)
    reply = tool.call(TITLE, PDF, 0, "choose_one")
    assert reply["reason"] == "no_verified_public_text"
