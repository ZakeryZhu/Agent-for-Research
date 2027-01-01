"""API search regressions: the directed graph and paper reads have different stopping rules."""

import json
import time
from types import SimpleNamespace
import pytest

from thesis_research import citing_indexes as indexes
from thesis_research.citation_shortlist import applies
from thesis_research.lineage_tools import CitationTools
from thesis_research.openalex import IndexUnavailable
from thesis_research.tinyfish import OnlinePaperReader
from thesis_research.safety import ModelWait, SilentStream, FinalizeRequired
from zotero_research.browser_reader import BrowserPaperReader
from zotero_research import shortlist_reading as reading
from test_browser_bridge import FakeBinding, Tokenizer

QUESTION = "有哪些文献引用了这篇文献，列出前十篇，并讲解其中一篇的原文"
TITLE = "Rhetorical Structure Theory: looking back and moving ahead"
SLUG = "rhetorical-structure-theory-looking-back-and-moving-ahead-4ahloieho0"
LANDING = "https://scispace.com/papers/" + SLUG
PDF = "https://scispace.com/pdf/" + SLUG + ".pdf"
ROOT = "10.1177/1461445606061881"


def no_op(*args):
    pass


@pytest.mark.parametrize(
    "question,expected",
    [
        (QUESTION, True),
        ("查一下这篇文献的引用网络，从引用它的前五篇里找一篇，给我讲解全文。", True),
        ("Who cited this paper? List the top 5 and read one of these in full.", True),
        ("谁引用了这篇文献，列出前五篇", False),
        ("哪些文章引用了它，找一篇讲解引用原句并判断立场", False),
        ("仅用OpenAlex查引文，找一篇看全文", False),
        ("查引文列表并精读第三篇原文", False),
        ("谁引用了它？从知网找一篇看全文", False),
        ("请列出本文参考文献，从中找一篇讲解全文", False),
        ("查引用网络，挑一篇看全文，禁止联网", False),
    ],
)
def test_only_asks_for_a_single_incoming_article(question, expected):
    assert applies(SimpleNamespace(question=question, local=[1])) is expected
    assert not applies(SimpleNamespace(question=question, local=[1, 2]))


def paper(i):
    return indexes.item(
        "10.1234/test" + str(i),
        "Paper number " + str(i),
        2001 + i,
        100 - i,
        "https://arxiv.org/pdf/2101.000" + str(i),
    ) | {"openalex_id": "W" + str(i + 20)}


def anchor():
    return indexes.item(ROOT, TITLE, 2006) | {"openalex_id": "W12"}


def tools(q=QUESTION):
    class TestEncoding(Tokenizer):
        def decode_bytes(self, tokens):
            return self.decode(tokens).encode()

    reader = OnlinePaperReader(None, [], no_op, TestEncoding())
    reader.index_only = True
    rag = SimpleNamespace(
        citation_catalogue=lambda: [("doc", dict(title=TITLE, DOI=ROOT, year=2006))]
    )
    obj = CitationTools(reader, rag, SimpleNamespace(know=no_op), no_op, q)
    obj.graph.client.resolve = lambda seed: anchor()
    return obj, reader


@pytest.mark.parametrize("success", [1, 4, 10, None])
def test_every_verified_candidate_and_no_duplicate_search(monkeypatch, success):
    c, r = tools()
    seen = []

    def neighbors(wid, direction, limit):
        assert (wid, direction, limit) == ("W12", "citations", 10)
        return [paper(i) for i in range(1, 11)], 100

    c.graph.client.neighbors = neighbors

    def open_copy(p, url, check):
        seen.append(p["doi"])
        if len(seen) == success:
            p.update(
                sections=[
                    {"title": "Methods", "text": "Body text " * 200},
                    {"title": "Results", "text": "Findings " * 210},
                ],
                fetch_checked=True,
            )
        elif len(seen) % 2:
            raise ValueError("blocked")
        else:
            p.update(
                body_truncated=True,
                sections=[{"title": "Preview", "text": "preview " * 900}],
            )

    monkeypatch.setattr(reading, "open_copy", open_copy)
    trace = c.tools()[0]
    data = json.loads(
        trace.invoke({"seed": "10.1234/wrong", "direction": "references", "limit": 1})
    )
    assert len(data["edges"]) == 10
    assert seen == [paper(i)["doi"] for i in range(1, (success or 10) + 1)]
    assert "edges" not in json.loads(trace.invoke({}))
    assert len(seen) == (success or 10)
    assert r.coverage()["body_papers_read"] == 0
    if success:
        assert data["selected"] == data["edges"][success - 1]["citing"]
        assert data["selected"] != data["anchor"]
        assert data["available_pages"] >= 2
        assert not c.fit(data, 16).get("reading")
        one = c.fit(data, len(json.dumps(data, ensure_ascii=False)) - 800)
        assert 0 < len(one["reading"]) < len(data["reading"])
        c.accept(data)
        assert not c.shortlist.incomplete()
        assert "Paper number 10" in c.shortlist.incomplete(interrupted=True)
        assert r.coverage()["body_papers_read"] == 1
        assert set(r.task_reads) == {data["selected"]}
    else:
        assert not data.get("reading")
        assert "10 篇" in c.shortlist.incomplete()
        assert "Paper number 10" in c.shortlist.incomplete()


@pytest.mark.parametrize("where", ["anchor", "neighbors"])
def test_429_fallback_only_verified_incoming(monkeypatch, where):
    c, r = tools()

    def blocked(*args):
        raise IndexUnavailable("HTTP 429")

    setattr(c.graph.client, "resolve" if where == "anchor" else "neighbors", blocked)
    monkeypatch.setattr(
        indexes,
        "SOURCES",
        [
            (
                "independent",
                lambda d, g: [
                    anchor(),
                    paper(1),
                    paper(2),
                    paper(2),
                    paper(3) | {"title": TITLE},
                ],
            )
        ],
    )
    monkeypatch.setattr(reading, "open_copy", no_op)
    p = c.shortlist.run()
    assert len(p["edges"]) == 2
    assert p["edges"][0]["index"] == "independent"
    assert len(set(e["citing"] for e in p["edges"])) == 2
    assert all(e["cited"] == p["anchor"] for e in p["edges"])
    assert "排名" in p["status"]
    assert ROOT not in [r.papers[e["citing"]]["doi"] for e in p["edges"]]


def test_stop_only_after_three_empty_index_rounds(monkeypatch):
    counts = []
    responses = [[], [], [paper(1)], [paper(1)], [], [], [paper(2)]]
    monkeypatch.setattr(
        indexes,
        "SOURCES",
        [(str(i), lambda d, g, r=r: r) for i, r in enumerate(responses)],
    )
    got = indexes.fallback(
        anchor(),
        10,
        no_op,
        time.monotonic() + 60,
        lambda name, d: counts.append(d["without_new"]),
    )
    assert len(got) == 1 and counts == [1, 2, 0, 1, 2, 3]
    assert not indexes.fallback(anchor(), 10, no_op, time.monotonic() - 1, no_op)


def test_index_failure_never_promotes_anchor_or_general_results(monkeypatch):
    c, r = tools()
    c.graph.client.neighbors = lambda *args: (_ for _ in ()).throw(
        IndexUnavailable("429")
    )
    monkeypatch.setattr(
        indexes, "SOURCES", [(str(i), lambda d, g: []) for i in range(4)]
    )
    monkeypatch.setattr(reading, "read_one", lambda *args: pytest.fail("wrong stage"))
    data = c.shortlist.run()
    assert not data["edges"] and not data.get("selected")
    assert "不代表" in c.shortlist.incomplete()


def test_direction_and_crossref_match():
    def get(url, **params):
        if "opencitations" in url:
            return [
                {"citing": "doi:" + ROOT, "cited": "doi:10.1234/reversed"},
                {"citing": "doi:10.1234/valid", "cited": "doi:" + ROOT},
            ]
        assert params["filter"] == "doi:10.1234/valid"
        return dict(
            message={
                "items": [
                    dict(DOI=d, title=["A paper"])
                    for d in ("10.1234/other", "10.1234/valid")
                ]
            }
        )

    assert [p["doi"] for p in indexes.opencitations(ROOT, get)] == ["10.1234/valid"]


def test_metadata_timeout_does_not_discard_verified_edge():
    def get(url, **params):
        if "index/v2" in url:
            return [dict(citing="doi:10.1234/citing", cited="doi:" + ROOT)]
        if "crossref" in url:
            raise TimeoutError
        assert url.endswith("/metadata/doi:10.1234/citing")
        return [
            dict(id="doi:10.1234/citing", title="Matching original", pub_date="2010"),
            dict(id="doi:10.1234/other", title="Unrelated", pub_date="2012"),
        ]

    assert [p["doi"] for p in indexes.opencitations(ROOT, get)] == ["10.1234/citing"]


def test_cached_graph_no_seed_leak_on_english_failure(monkeypatch):
    c, r = tools("Who cited this paper? List the top 5 and read one of these in full.")
    c.graph.client.neighbors = lambda *args: ([], 0)
    c.shortlist.run()
    assert "does not mean" in c.shortlist.incomplete()


def test_browser_alternate_after_failed_primary():
    r = OnlinePaperReader(None, [], no_op, Tokenizer())
    r.papers["source"] = paper(1) | dict(
        url=LANDING,
        alternate_urls=["https://example.com/paper"],
        source="source",
        pdf_url="",
    )
    attempts = []

    def load(key):
        p = r.papers[key]
        attempts.append(p["url"])
        if p["url"] == LANDING:
            raise ValueError("not loaded")
        p["sections"] = [dict(title="Findings", text="Test paper text " * 210)]

    r._load = load
    assert reading.read_one(r, ["source"], no_op) == "source"
    assert attempts == [LANDING, "https://example.com/paper"]
    assert not r.exposed and r.papers["source"]["url"] == LANDING


def test_public_reader_does_not_request_untrusted_file_hosts():
    p = paper(2) | dict(
        pdf_url="https://unknown.invalid/paper.pdf",
        alternate_urls=[
            "http://127.0.0.1/book.pdf",
            "https://arxiv.org/pdf/1234.12345?token=a",
        ],
    )
    assert list(reading.public_links(p)) == []


@pytest.mark.parametrize("order", [(PDF, LANDING), (LANDING, PDF)])
@pytest.mark.parametrize("separate", [True, False])
def test_scispace_uses_pdf_first(order, separate, monkeypatch):
    r = BrowserPaperReader(FakeBinding([]), no_op, Tokenizer())
    entries = [dict(title=TITLE, url=u) for u in order]
    groups = [[a] for a in entries] if separate else [entries]
    for batch in groups:
        rows = r._ingest(dict(kind="results", candidates=batch))
        assert len(rows) == 1
        rows[0]["source_kind"] = "webpage"
    assert len(r.papers) == 1
    p = rows[0]
    assert p["url"] == LANDING and p["pdf_url"] == PDF and PDF in r.known_urls()
    assert r._catalogue_entries(rows)[0]["pdf_url"] == PDF
    r.accept_search({"candidates": rows})
    got = []

    def read_pdf(s, link):
        got.append(link["url"])
        p.update(
            sections=[dict(title="Introduction", text="The text " * 250)],
            fetch_checked=True,
        )

    monkeypatch.setattr(r, "_read_pdf", read_pdf)
    r.open_source(LANDING, p["source"])
    assert got == [PDF] and not r.binding.calls


def test_wrong_doi_does_not_share_pdf():
    r = BrowserPaperReader(FakeBinding([]), no_op, Tokenizer())
    a, b = r._ingest(
        dict(
            kind="results",
            candidates=[
                dict(title=TITLE, url=u, doi=d)
                for u, d in [(LANDING, ROOT), (PDF, "10.1234/other")]
            ],
        )
    )
    assert not a.get("pdf_url") and b["pdf_url"] == PDF


def test_challenge_preserves_shortlist_time_and_source(monkeypatch):
    now = [0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    monkeypatch.setattr(time, "sleep", lambda _: now.__setitem__(0, now[0] + 90))
    page = dict(kind="article", candidates=[dict(url=LANDING)])
    r = BrowserPaperReader(
        FakeBinding([dict(status="needs_user"), page]), no_op, Tokenizer()
    )
    with reading.attempt(r, reading.SearchClock()):
        assert r._request("open", url=LANDING) == page
        r.check()
    assert r._shortlist_clock is None and r.check is no_op
    assert [name for name, _ in r.binding.calls] == ["open", "snapshot"]


def test_silence_reasoning_and_published_output(monkeypatch):
    notices = []
    now = [0]
    monkeypatch.setattr("thesis_research.safety.time.monotonic", lambda: now[0])
    wait = ModelWait(0, notices.append)
    now[0] = 15
    wait.check(False, False)
    assert notices == [15]
    now[0] = 30
    with pytest.raises(SilentStream):
        wait.check(False, False)
    for n in range(30, 91, 10):
        now[0] = n
        wait.received(False)
    with pytest.raises(FinalizeRequired, match="model_wait"):
        wait.check(False, False)
    with pytest.raises(TimeoutError):
        wait.check(False, True)
    for n in range(90, 220, 10):
        now[0] = n
        wait.received(True)
        wait.check(True, False)
