"""API title recovery stays confined to verified citing works."""

from types import SimpleNamespace

import pytest

from test_api_citation_shortlist import no_op, paper, tools
from zotero_research import shortlist_reading as reading

TITLE = "How prose signals structural relations"
FILE = "https://eprints.whiterose.ac.uk/321/article.pdf"


def connected(monkeypatch, *, limits=(), hits=True):
    c, r = tools()
    r.index_only = False
    r.read_limits = limits
    r.source_bindings = {}
    r.notify = r.on_route = no_op
    r.routes = SimpleNamespace(
        sessions=["Chrome"],
        public_search=lambda check: SimpleNamespace(
            describe=lambda: {"tab_id": 67, "browser": "Chrome"}
        ),
    )
    events = []
    r._load = lambda s: events.append(("doi", s))
    r._request = lambda action, **args: (
        events.append((action, args["query"]))
        or dict(candidates=[{"url": FILE, "title": TITLE}] if hits else [])
    )
    r._read_pdf = lambda *a: None
    c.graph.client.neighbors = lambda *args: (
        [
            paper(i)
            | dict(
                pdf_url="",
                alternate_urls=[],
                url="https://doi.org/10.1234/work" + str(i),
                title=TITLE if i == 1 else "Another paper about structural relations",
            )
            for i in (1, 2)
        ],
        2,
    )

    def fetch(p, url, check):
        assert url == FILE and p["title"] == TITLE
        p.update(
            read_url=url,
            transport="open_pdf",
            sections=[{"title": "Methods", "text": "Experimental findings. " * 160}],
            body_truncated=False,
            fetch_checked=True,
        )

    monkeypatch.setattr(reading, "open_copy", fetch)
    return c.shortlist, r, events


def test_failed_index_is_not_a_final_answer(monkeypatch):
    short, r, events = connected(monkeypatch)
    data = short.run()
    first, second = data["pending"]
    assert not events
    before = set(r.papers)
    with pytest.raises(ValueError):
        short.choose(data["anchor"])
    with pytest.raises(ValueError):
        short.choose("unknown")
    assert not short.choose(second)
    with pytest.raises(ValueError):
        short.choose(second)
    assert short.choose(first)
    assert not short.pending and data["selected"] == first
    assert len(r.papers) == len(before) and first in r.exposed
    assert events[-1] == ("search", '"' + TITLE + '" filetype:pdf')
    assert ("doi", first) not in events
    assert r.papers[first]["url"].endswith("work1")
    with pytest.raises(ValueError):
        short.choose(first)


def test_different_titles_have_independent_attempts(monkeypatch):
    short, r, events = connected(monkeypatch, hits=False)
    data = short.run()
    for source in data["pending"]:
        assert not short.choose(source)
    assert not short.pending and not data.get("selected") and not short.accepted
    assert [e[0] for e in events] == ["search", "doi"] * 2
    assert len(set(x[1] for x in events if x[0] == "search")) == 2


def test_no_search_when_site_restricted(monkeypatch):
    short, r, events = connected(monkeypatch, limits=("doi.org",))
    short.run()
    assert not short.pending and not any(a == "search" for a, _ in events)


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/file.pdf",
        "https://localhost/something.pdf",
        "https://127.0.0.1/file.pdf",
        "javascript:void(0)",
        "https://site.org/preview",
        "https://user:password@example.com/file.pdf",
        None,
    ],
)
def test_non_file_and_invalid_targets_are_skipped(url):
    rows = [{"title": TITLE, "url": url}, {"title": "A different title", "url": FILE}]
    assert not list(reading._file_results({"candidates": rows}, TITLE))


def test_confirmation_is_not_treated_like_a_search_miss(monkeypatch):
    short, r, events = connected(monkeypatch)
    source = short.run()["pending"][0]

    def stopped(*a, **k):
        raise reading.HaltAcquisition("permission")

    r._request = stopped
    with pytest.raises(reading.HaltAcquisition):
        short.choose(source)
    assert not short.pending
    assert not events


@pytest.mark.parametrize(
    "args,allowed",
    [
        ({"source": "paper", "cursor": "next"}, True),
        ({"source": "other", "cursor": "next"}, False),
        ({"source": "paper", "cursor": "old"}, False),
        ({"source": "paper", "cursor": "skipped"}, False),
        ({"source": "paper", "cursor": "invented"}, False),
        ({"source": "paper", "cursor": "next", "query": "evidence"}, False),
        ({"source": "paper", "cursor": "next", "section": 2}, False),
        ({"source": "paper", "cursor": "next", "outline": True}, False),
    ],
)
def test_only_issued_next_page_is_a_continuation(args, allowed):
    from thesis_research.full_reading import issued_continuation

    reader = SimpleNamespace(
        pages={"paper": [None] * 32},
        delivered={("paper", i) for i in range(18)},
        issued={"old": ("paper", 17), "next": ("paper", 18), "skipped": ("paper", 19)},
    )
    assert issued_continuation(reader, "paper", args) is allowed
    assert not issued_continuation(reader, None, args)
    reader.delivered.update(("paper", i) for i in range(18, 32))
    assert not issued_continuation(reader, "paper", args)
