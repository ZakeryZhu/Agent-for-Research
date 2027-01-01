"""AGY's browser fallback must never adjust client permissions or take over a tab."""

from contextlib import contextmanager
import threading
from types import SimpleNamespace as NS

import pytest

from zotero_research import agy_citing as ac
from zotero_research.agy_reading import Reading
from zotero_research.agy_chrome import Unavailable


def paper(i=1):
    return dict(
        source=f"W{i}",
        title=f"Comparing translation across genres {i}",
        doi=f"10.1007/paper-{i}",
        url=f"https://link.springer.com/article/10.1007/paper-{i}",
    )


def snap(p):
    return (
        f'uid=1_0 RootWebArea "{p["title"]}"\nuid=1_1 heading "Introduction" level="1"\n'
        + 'uid=1_2 "'
        + "Evidence. " * 250
        + '"\nuid=1_3 "Methods"\n'
        + 'uid=1_4 "Discussion"\nuid=1_5 "References"'
    )


@pytest.fixture
def browser(monkeypatch):
    state = NS(
        opens=0, created=[], closed=[], shown=[], snapshot=lambda url: snap(paper(2))
    )

    @contextmanager
    def background(url, allowed):
        assert allowed(url)
        state.created.append(url)
        try:
            yield 100, url
        finally:
            state.closed.append(url)

    @contextmanager
    def lease(check, event):
        check()
        state.opens += 1

        def call(name, **args):
            if name == "list_pages":
                return "100: " + state.created[-1]
            assert name == "wait_for"
            return state.snapshot(state.created[-1])

        yield NS(
            background=background,
            read=lambda tab, url: state.snapshot(url),
            reveal_verification=lambda tab, url: state.shown.append((tab, url)),
            event=event,
            check=check,
            owned={100: True},
            call=call,
        )

    monkeypatch.setattr(ac, "chrome", NS(lease=lease))
    return state


def guided(hit=None):
    c = NS(check_policy=None, permissions=NS(mode="full"))
    task = NS(cancelled=threading.Event(), task_id="task")
    runtime = NS(
        store=NS(record_event=lambda *a: None),
        _agy_public_copies=NS(read=lambda papers, check: (hit, False)),
    )
    r = Reading(
        runtime,
        task,
        c,
        "citing",
        NS(check=lambda: None),
        "引用这篇的前五篇论文，挑一篇讲解全文",
        lambda _: None,
    )
    r.shortlist = lambda: [paper(), paper(2)]
    return r


def test_public_never_connects(browser):
    hit = guided(dict(paper(), text="read"))
    assert hit.call({"offset": 0})["rank"] == 1
    assert browser.opens == 0


def test_read_same_shortlist_no_duplicate_connection(browser):
    r = guided()
    first = r.call({"offset": 0})
    assert first["rank"] == 2 and first["source"] == "W2"
    assert first["via"] == "agy_chrome"
    assert r.call({"offset": 0}) == first
    assert browser.opens == 1 and browser.created == browser.closed
    assert browser.created == [paper()["url"], paper(2)["url"]]
    r.close()


def test_no_retry_after_denial(monkeypatch):
    attempts = []

    def deny(*args):
        attempts.append(1)
        raise Unavailable("chrome_permission_unavailable")

    monkeypatch.setattr(ac, "chrome", NS(lease=deny))
    r = guided()
    for _ in range(3):
        assert r.call({"offset": 0})["reason"] == "chrome_permission_unavailable"
    assert attempts == [1]


def test_policy_change_before_browser(browser):
    r = guided()
    r.client.permissions.mode = "ask"
    with pytest.raises(ValueError, match="policy_changed"):
        r.call({"offset": 0})
    assert not browser.opens


def test_challenge_keeps_same_lease_and_first_article(browser, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    pages = iter(
        ["verify you are human", "RootWebArea verify you are human", snap(paper())]
    )
    browser.snapshot = lambda u: next(pages)
    p3 = dict(paper(3), url="https://www.nature.com/articles/sxxxx")
    hit = ac.read_shortlist([paper(), paper(2), p3], lambda: None, lambda *a, **k: None)
    assert hit["rank"] == 1 and browser.opens == 1
    assert browser.created == browser.closed == [paper()["url"]]
    assert browser.shown == [(100, paper()["url"])]


def test_abstract_only_or_unrelated_is_not_a_hit(browser):
    browser.snapshot = lambda u: snap(paper()).replace("Introduction", "Abstract")
    r = guided()
    assert r.call({"offset": 0})["status"] == "blocked"
    assert browser.opens == 1 and len(browser.closed) == 2


def test_scope_budget_and_retraction(browser):
    with pytest.raises(Unavailable, match="site_time_budget"):
        ac.read_shortlist([paper()], lambda: None, lambda *a, **k: None, budget=0)
    assert not ac.read_shortlist(
        [dict(paper(), is_retracted=True)], lambda: None, lambda *a, **k: None
    )
    assert not browser.created


@pytest.mark.parametrize(
    "url",
    [
        "http://link.springer.com/article/10.1007/test",
        "https://link.springer.com@localhost/article/10.1007/test",
        "https://www.etasr.com/index.php/J/article/view/123?session=abc",
        "https://www.etasr.com/index.php/J/article/download/123/2",
        "https://www.nature.com/articles/../admin",
        "https://user:pass@www.nature.com/articles/abc",
        "https://www.nature.com/articles/a#b",
        "https://www.nature.com/articles/a?token=x",
        "https://www.nature.com/articles/a%2fb",
        "https://www.nature.com.other.invalid/articles/s123",
        "file:///tmp/test",
        "data:text/html,ok",
        None,
    ],
)
def test_untrusted_addresses(url):
    assert not ac.article(url)


def test_journal_record_and_index_must_agree():
    url = "https://www.etasr.com/index.php/J/article/view/123"
    pdf = url.replace("/view/", "/download/") + "/445"
    p = dict(pdf_url=pdf)
    assert ac.journal_file(url, url + "/445", p) == pdf
    assert not ac.journal_file(url, url + "/446", p)
    assert not ac.journal_file(url, url + "/445?token=abc", p)
    assert not ac.journal_file(url, url + "/445", {})
    assert not ac.journal_file(url, url.replace("123", "321") + "/445", p)


def test_repository_document_panel_preserves_order_and_ownership(monkeypatch):
    page = "https://doras.dcu.ie/1234/"
    url = page + "1/study.pdf"
    doc = dict(paper(7), url=url, pdf_url=url)
    assert next(ac.landing(doc)) == page
    assert ac.article(page)
    log = []
    tab = NS(owned={11: page})
    initial = (
        snap(doc).replace("Introduction", "Abstract")
        + '\nuid=1_36 tab "Documents" selectable'
    )

    def call(name, **kw):
        log.append((name, kw))
        if name == "list_pages":
            return f"11: {page}"
        assert kw == {"pageId": 11, "uid": "1_36"}

    def read(n, u):
        assert n == 11 and u == page
        return initial if not log else initial + f'\nuid=3_4 link "PDF" url="{url}"'

    @contextmanager
    def background(target, allowed):
        assert target == page and allowed(target)
        yield 11, page

    def copy(link, title, check):
        assert link == url and title == doc["title"]
        return dict(text="verified", pages=4)

    tab.call, tab.read, tab.background = call, read, background
    monkeypatch.setattr(ac, "text_copy", copy)
    assert ac.read_page(tab, page, doc, lambda: None)["pages"] == 4
    assert [c for c, _ in log] == ["list_pages", "click"]
    log.clear()
    tab.owned.clear()
    assert ac.document_panel(tab, 11, page, initial, lambda: None) == initial
    assert not log


def test_slow_response_reuses_single_browser_job(monkeypatch, browser):
    original = ac.read_shortlist
    opens = []

    def fetch(*args, **kwargs):
        opens.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(ac, "read_shortlist", fetch)
    r = guided()
    import concurrent.futures

    previous = concurrent.futures.Future.result

    def poll(future, timeout=None):
        if not getattr(future, "polled", False):
            future.polled = True
            raise concurrent.futures.TimeoutError
        return previous(future, timeout)

    monkeypatch.setattr(concurrent.futures.Future, "result", poll)
    assert r.call({"offset": 0}) == {"status": "reading_in_progress", "next_offset": 0}
    assert r.call({"offset": 0})["rank"] == 2
    assert opens == [1] and browser.opens == 1
    r.close()


def test_user_cancels_while_open(browser):
    r = guided()

    def cancel(url):
        r.turn.cancelled.set()
        return snap(paper())

    browser.snapshot = cancel
    with pytest.raises(ValueError, match="client_task_not_active"):
        r.call({"offset": 0})
    assert browser.created == browser.closed == [paper()["url"]]
    r.close()


def test_alt_record_after_abstract_in_same_browser(browser):
    url = "https://www.nature.com/articles/alternate"
    candidate = dict(paper(2), alternate_urls=[url, url])
    browser.snapshot = lambda u: (
        snap(candidate)
        if u == url
        else snap(candidate).replace("Introduction", "Abstract")
    )
    hit = ac.read_shortlist([candidate], lambda: None, lambda *a, **k: None)
    assert hit["rank"] == 1 and hit["source"] == "W2"
    assert browser.created == browser.closed == [candidate["url"], url]
    assert browser.opens == 1


def test_explicit_domain_only(browser):
    assert (
        ac.read_shortlist([paper()], lambda: None, lambda *a, **k: None, ("arxiv.org",))
        is None
    )
    assert browser.opens == 0
