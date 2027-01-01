"""Client acquisition limits must not discard verified text or change permissions."""

from contextlib import nullcontext
from types import SimpleNamespace
import threading

import pytest

from thesis_research import paper_hunt
from zotero_research import client_public
from zotero_research.agy_reading import Reading
from zotero_research.agy_chrome import Unavailable
from zotero_research.agy_site import Site
from zotero_research.tool_contracts import validate_arguments

TITLE = "Reading a connected academic paper"
URL = "https://arxiv.org/pdf/1706.03762"


def noop(*args, **kwargs):
    pass


@pytest.fixture
def now(monkeypatch):
    values = [0]
    monkeypatch.setattr(
        paper_hunt, "time", SimpleNamespace(monotonic=lambda: values[0])
    )
    return values


def task():
    return SimpleNamespace(
        store=SimpleNamespace(record_event=noop),
        task_id="test",
        cancelled=threading.Event(),
    )


def client():
    return SimpleNamespace(permissions=SimpleNamespace(mode="full"), check_policy=None)


@pytest.mark.parametrize("kind", ["codex", "antigravity", "dsh", "claude", "workbuddy"])
def test_public_tool_never_redownloads_or_abandons_a_known_copy(now, monkeypatch, kind):
    turn = task()
    tool = turn.public_reading = client_public.PublicReading(turn, client(), "", kind)
    calls = []

    def body(url, title, check):
        check()
        calls.append(url)
        return dict(title=title, text="x" * 110000, pages=33)

    monkeypatch.setattr(client_public.public_pdf, "text_copy", body)
    args = validate_arguments(
        "read_public_paper", dict(title=TITLE, url=URL, selection="choose_one")
    )
    reply = tool.call(**args)
    assert reply["next_offset"]
    assert client_public.gaps(turn, "Walk me through it.")
    now[0] = 250
    assert tool.call(TITLE + " two", URL, 0)["reason"] == "paper_already_selected"
    while reply["next_offset"]:
        reply = tool.call(TITLE, URL, reply["next_offset"])
    assert len(calls) == 1 and not client_public.gaps(turn, "Walk me through it.")
    turn.cancelled.set()
    with pytest.raises(ValueError, match="not_active"):
        tool.call(TITLE, URL, 0)


def test_public_tool_accepts_new_mirrors_for_fixed_target(now, monkeypatch):
    tool = client_public.PublicReading(task(), client(), "", "codex")
    monkeypatch.setattr(client_public.public_pdf, "text_copy", noop)
    assert tool.call(TITLE, URL, 0, "specific")["reason"] == "no_verified_public_text"
    assert (
        tool.call(TITLE + " unrelated", URL, 0, "choose_one")["reason"]
        == "fixed_paper_only"
    )
    now[0] = 61
    assert tool.call(TITLE, URL + "v1", 0)["reason"] == "no_verified_public_text"
    now[0] = 181
    assert tool.call(TITLE, URL + "v2", 0)["reason"] == "no_verified_public_text"


def test_agy_keeps_reading_new_candidates_but_never_retries_a_miss(now, monkeypatch):
    site = Site("wos", noop, noop)
    site.rows = [dict(title=TITLE + str(i)) for i in range(3)]

    def read(i):
        now[0] += 61 if i == 1 else 10
        site.alive()
        return dict(text="full paper")

    monkeypatch.setattr(site, "_read", read)
    assert site.read(1)["text"] == "full paper" and site.current_paper is None
    assert site.read(1) is None
    assert site.read(2)["text"] == "full paper"
    now[0] = 181
    assert site.read(3)["text"] == "full paper"


@pytest.mark.parametrize(
    "mode,expected", [("specific", "blocked"), ("choose_one", "choose_another_index")]
)
def test_agy_respects_selection_even_if_later_call_changes_it(
    mode, expected, monkeypatch
):
    turn = task()
    guided = Reading(turn, turn, client(), "wos", None, "请讲讲。", noop)
    monkeypatch.setattr(Site, "search", lambda *_: dict(status="choose_index"))
    monkeypatch.setattr(Site, "read", noop)

    def invoke(**kw):
        return guided.call(validate_arguments("agy_read_paper", kw))

    assert invoke(query="rhetoric")["status"] == "selection_required"
    assert invoke(query="rhetoric", selection=mode)["status"] == "choose_index"
    assert invoke(index=1, selection="choose_one")["status"] == expected
    if expected == "blocked":
        assert invoke(index=2)["status"] == "blocked"
    guided.close()


@pytest.mark.parametrize(
    "kind,enabled,question,lookup",
    [
        ("wos", True, "通过 WoS 检索，讲一下全文", True),
        ("wos", False, "通过 WoS 检索，讲一下全文", False),
        ("wos", True, "只在 Web of Science 检索和阅读", False),
        ("cnki", True, "通过知网查一篇文章", False),
    ],
)
def test_agy_public_copy_is_optional(monkeypatch, kind, enabled, question, lookup):
    turn = task()
    runtime = SimpleNamespace(
        settings=SimpleNamespace(openalex_enabled=lambda: enabled, openalex_key=noop),
        store=turn.store,
    )
    guided = Reading(runtime, turn, client(), kind, None, question, noop)
    monkeypatch.setattr(Site, "search", lambda *_: dict(status="choose_index"))
    try:
        args = validate_arguments(
            "agy_read_paper", dict(query="rhetoric", selection="choose_one")
        )
        assert guided.call(args)["status"] == "choose_index"
        assert (guided.site.wos_key is noop) is lookup
    finally:
        guided.close()


def test_agy_verification_resumes_original_index_after_mcp_timeout(monkeypatch):
    import concurrent.futures

    turn = task()
    guided = Reading(turn, turn, client(), "cnki", None, "介绍原文", noop)
    original = concurrent.futures.Future.result
    calls = []

    def read(site, index):
        calls.append(index)
        return dict(title=TITLE, text="confirmed full text", rank=index, site=site.kind)

    def poll(future, timeout=None):
        if not getattr(future, "polled", False):
            future.polled = True
            raise concurrent.futures.TimeoutError
        return original(future, timeout)

    monkeypatch.setattr(Site, "read", read)
    monkeypatch.setattr(concurrent.futures.Future, "result", poll)
    query = {"offset": 0, "selection": "choose_one", "index": 1}
    assert guided.call(query)["status"] == "reading_in_progress"
    assert guided.call(dict(query, index=2))["rank"] == 1
    assert calls == [1]
    guided.close()


@pytest.mark.parametrize("match", [True, False])
def test_site_two_committed_zero_titles_are_required(monkeypatch, match):
    from zotero_research import agy_site

    monkeypatch.setattr(agy_site, "time", SimpleNamespace(sleep=noop))
    page = "https://www.webofscience.com/wos/woscc/summary/token/list/1"
    query = "genre analysis"
    displayed = query if match else "a different topic"
    tabs = SimpleNamespace(
        original={},
        owned={},
        background=lambda url, allow: nullcontext((4, url)),
        read=lambda tab, url: (
            f'RootWebArea "{displayed} – 0 – Web of Science"'
            if url == page
            else 'uid=1_4 textbox "Search"'
        ),
        call=lambda *args, **kwargs: "4: " + page,
    )
    monkeypatch.setattr(
        agy_site, "chrome", SimpleNamespace(lease=lambda *a: nullcontext(tabs))
    )
    site = Site("wos", noop, noop)
    if match:
        assert site.search(query)["status"] == "change_query"
        assert site.search(query.upper())["reason"] == "zero_results"
        assert not site.query and len(site.empty_queries) == 1
    else:
        with pytest.raises(Unavailable, match="no_readable_site_results"):
            site.search(query)
        assert not site.empty_queries


def test_agy_citation_discovery_still_requires_verified_sources_after_three_minutes(
    now,
):
    turn = task()
    guided = Reading(
        turn, turn, client(), "citing", SimpleNamespace(check=noop), "查引用", noop
    )
    guided.shortlist = lambda: []
    assert guided.call({"offset": 0})["status"] == "trace_citations_first"
    now[0] = 181
    assert guided.call({"offset": 0})["status"] == "trace_citations_first"
    guided.close()
