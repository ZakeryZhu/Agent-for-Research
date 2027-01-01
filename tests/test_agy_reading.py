"""Antigravity single-paper reads. No credentials, browser or model required."""

import json
import threading
import time
import uuid
from types import SimpleNamespace

import pytest
from test_client_workspace import client_runtime as client_runtime, finish
from test_research_tools import literature as literature
from zotero_research import agy_public as copies
from zotero_research import agy_site as site
from zotero_research.agy_chrome import Connection, TaskPage, Unavailable, parse_pages
from zotero_research.agy_reading import Reading, reading_permission, route
from zotero_research.client_permissions import TurnPermissions
from zotero_research.tool_contracts import AGY_PAPER, TOOLS, validate_arguments


@pytest.mark.parametrize(
    "q,answer",
    [
        ("查这篇的施引文献前五，从中选一篇概述全文", "citing"),
        ("列出前五篇施引文献", ""),
        ("查一下引用它的论文，选一篇讲解全文，不用浏览器", ""),
        ("Which papers cite it? Explain one in full text.", "citing"),
        ("从 Chrome 的 WoS 找一篇相关论文讲解全文", "wos"),
        ("用 Web of Science 检索并讲解全文", "wos"),
        ("请在线搜一篇知网文章，概述正文", "cnki"),
        ("Find a related article on CNKI and read the full text", "cnki"),
        ("只需列出 WoS 的研究题名", ""),
        ("从知网和WoS各查一篇，读全文", ""),
        ("从知网找两篇，讲解全文", ""),
        ("从知网找一篇，不要联网，读正文", ""),
        ("从前五篇找到原话，分析引用立场，选一篇讲解全文", ""),
    ],
)
def test_route(q, answer):
    assert route(q, True) == answer


@pytest.mark.parametrize(
    "message",
    [
        'Encountered error in tool validation: unknown tool: "call_mcp_tool"',
        "Permission denied",
        "Unknown tool: unrelated_command",
    ],
)
@pytest.mark.parametrize("client_raised", [False, True], ids=["reply", "client-error"])
def test_direct_agy_only_resumes_on_user_followup(
    client_runtime, monkeypatch, message, client_raised
):
    from thesis_research.openalex import OpenAlex
    from zotero_research import client_workspace
    from zotero_research.api import TaskInput
    from zotero_research.client_process import ClientError

    rt, _ = client_runtime
    cid = rt.store.create_conversation()
    turns, unexpected = [], []

    def blocked(*args, **kwargs):
        unexpected.append("legacy-citation")
        raise AssertionError("The plugin must not retry through its legacy index")

    monkeypatch.setattr(OpenAlex, "resolve", blocked)
    monkeypatch.setattr(OpenAlex, "neighbors", blocked)

    def run(turn):
        turns.append(turn)
        turn.on_session("first-thread")
        if len(turns) == 1:
            if client_raised:
                raise ClientError(message)
            turn.on_delta(message)
            return message
        return "Work number 11"

    def ask(question):
        task = rt.chat.start(
            cid,
            TaskInput(
                question=question,
                request_id=str(uuid.uuid4()),
                scope={"mode": "all"},
                agent_backend="antigravity",
            ),
        )
        return finish(rt, task["task_id"])

    monkeypatch.setitem(client_workspace.RUNNERS, "antigravity", run)
    first = ask("谁引用了 W10？")
    assert [t.session for t in turns] == [None]
    assert first["result"] == message
    assert first["status"] == ("failed" if client_raised else "completed")
    assert first["end_reason"] == ("client_failed" if client_raised else "completed")

    second = ask("继续")
    assert second["status"] == "completed" and second["result"] == "Work number 11"
    assert [t.session for t in turns] == [None, "first-thread"]
    assert [t.prompt for t in turns] == ["谁引用了 W10？", "继续"]
    assert not unexpected
    for turn in turns:
        env = turn.mcp["env"]
        assert env.get("ZRA_DIRECT") == "1" and env.get("ZRA_OPENALEX") == "1"
        assert "ZRA_CITATION_TASK" not in env


def ok():
    pass


def event(*args, **kw):
    pass


def offer():
    data = {
        "ServerName": "agent_for_research",
        "ToolName": "agy_read_paper",
        "Arguments": {},
    }
    return {
        "toolCall": {
            "toolCallId": "abc",
            "name": "call_mcp_tool",
            "title": "MCP Tool agy_read_paper",
            "kind": "execute",
            "rawInput": data,
        },
        "options": [
            {"optionId": "yes", "kind": "allow_once"},
            {"optionId": "no", "kind": "reject_once"},
        ],
    }


def client():
    return SimpleNamespace(
        ensure_active=ok, permissions=TurnPermissions("full"), check_policy=None
    )


def test_scope():
    assert AGY_PAPER.name not in TOOLS
    assert validate_arguments(AGY_PAPER.name, {}) == dict(index=0, query="", offset=0)
    result = reading_permission(offer(), {}, client())
    assert result["result"]["outcome"] == dict(outcome="selected", optionId="yes")
    c = client()
    c.permissions.refused = lambda r: bool(r["_operation"])
    assert (
        reading_permission(offer(), {}, c)["result"]["outcome"]["outcome"]
        == "cancelled"
    )


@pytest.mark.parametrize(
    "change",
    [
        "disabled",
        "review",
        "server",
        "method",
        "arguments",
        "policy",
        "extra",
        "changed",
        "expired",
        "always",
        "session",
        "twice",
        "tool_id",
        "scope",
    ],
)
def test_tampering(change):
    c = client()
    p = offer()
    call = p["toolCall"]
    data = call["rawInput"]
    prior = {}
    if change == "disabled":
        c.permissions = TurnPermissions("ask")
    if change == "review":
        p["requiresHumanApproval"] = True
    if change == "server":
        data["ServerName"] = "other"
    if change == "method":
        call["name"] = "other"
    if change == "arguments":
        data["Arguments"] = {"url": "https://example.org"}
    if change == "policy":
        c.permissions = TurnPermissions("full", metadata_only=True)
    if change == "extra":
        p["args"] = {}
    if change == "changed":
        prior["abc"] = {"title": "Other"}
    if change == "expired":
        prior["abc"] = {"status": "completed"}
    if change == "always":
        p["options"][0]["kind"] = "allow_always"
    if change == "session":
        call["sessionId"] = "other"
    if change == "twice":
        p["options"].append({"kind": "allow_once", "optionId": "x"})
    if change == "tool_id":
        p["toolCallId"] = "xxx"
    if change == "scope":
        p["serverName"] = "other"
    assert reading_permission(p, prior, c) is None


@pytest.mark.parametrize(
    "args",
    [
        {"index": 21},
        {"offset": -1},
        {"index": -1},
        {"query": "x" * 101},
        {"url": "x"},
        {"script": "x"},
        {"offset": 500001},
    ],
)
def test_args(args):
    with pytest.raises(ValueError):
        validate_arguments(AGY_PAPER.name, args)


@pytest.mark.parametrize("tool", ["run_command", "chrome_devtools"])
def test_no_second_chrome_or_shell(tool):
    p = offer()
    if tool == "run_command":
        p["toolCall"]["name"] = tool
    else:
        p["toolCall"]["rawInput"]["ServerName"] = tool
    assert reading_permission(p, {}, client())["result"]["outcome"] == {
        "outcome": "cancelled"
    }


@pytest.mark.parametrize("closed", [True, False])
def test_cnki_verification_only_resumes_allowed_page(monkeypatch, closed):
    from types import SimpleNamespace
    from thesis_research.paper_hunt import SearchClock
    from zotero_research.agy_chrome import wait_for_user, Unavailable, VERIFY_LOST

    now = [0]
    monkeypatch.setattr("time.monotonic", lambda: now[0])
    monkeypatch.setattr("time.sleep", lambda _: now.__setitem__(0, now[0] + 110))
    target = "https://kns.cnki.net/kns8s/search"
    gate = "https://kns.cnki.net/verify/page"
    urls = iter([gate, "" if closed else target])
    clock = SearchClock()

    def call(name):
        assert name == "list_pages"
        return "12: " + next(urls)

    tabs = SimpleNamespace(
        check=lambda: None,
        verification_clock=clock,
        owned={12: gate},
        call=call,
        event=lambda *a, **k: None,
        reveal_verification=lambda *args: None,
    )
    if closed:
        with pytest.raises(Unavailable, match=VERIFY_LOST):
            wait_for_user(tabs, 12, gate, lambda u: u == target)
    else:
        assert wait_for_user(tabs, 12, gate, lambda u: u == target) == target
    assert clock.waited == 220 and not clock.waiting


class Process:
    def __init__(self):
        self.tabs = {
            7: "https://www.webofscience.com/wos/abc",
            9: "https://example.org",
        }
        self.original = dict(self.tabs)
        self.n = 9
        self.closed = []
        self.failed = False
        self.operations = []
        self.fail_once = False
        self.redirect = ""
        self.active = True

    def close(self):
        self.active = False

    def request(self, _, request, timeout):
        action = request["name"]
        args = request["arguments"]
        self.operations.append(action)
        if self.failed:
            return {"isError": True}
        if action == "new_page":
            assert args["background"] is True
            self.n += 1
            self.tabs[self.n] = args["url"]
        if action == "navigate_page":
            self.tabs[args["pageId"]] = self.redirect or args["url"]
        if action == "close_page":
            if self.fail_once:
                self.fail_once = False
                return {"isError": True}
            n = args["pageId"]
            assert n not in self.original
            del self.tabs[n]
            self.closed.append(n)
        return {
            "content": [
                {
                    "type": "text",
                    "text": "\n".join(
                        f"{i}: Title ({u})" for i, u in self.tabs.items()
                    ),
                }
            ]
        }


@pytest.fixture
def session():
    p = Process()
    c = Connection(lambda: "agy", lambda config: p)
    try:
        yield c, p
    finally:
        c.close()


def allow(u):
    return site.entry("wos", u)


@pytest.mark.parametrize(
    "failure",
    [
        "normal",
        "redirect",
        "verify",
        "cancel",
        "timeout",
        "already_closed",
        "user_navigation",
        "retry_close",
        "concurrent",
    ],
)
def test_own_pages_only(session, failure):
    c, p = session
    if failure == "retry_close":
        p.fail_once = True
    if failure == "redirect":
        p.redirect = "https://access.clarivate.com/login"
    if failure == "verify":
        p.redirect = "https://kns.cnki.net/verify/page"
    target = "https://www.webofscience.com/wos/woscc/basic-search"
    with c.lease(ok, event) as t:
        try:
            with t.background(target, allow) as (n, _):
                if failure == "concurrent":
                    p.tabs[42] = "https://example.net"
                if failure == "already_closed":
                    del p.tabs[n]
                if failure == "user_navigation":
                    p.tabs[n] = "https://example.net/other"
                if failure == "timeout":
                    raise TimeoutError()
                if failure == "cancel":
                    raise ValueError("cancelled")
        except (TimeoutError, ValueError):
            assert failure in ("redirect", "verify", "cancel", "timeout")
    assert all(p.tabs[i] == u for i, u in p.original.items())
    if failure == "concurrent":
        assert p.tabs[42] == "https://example.net"
    if failure == "user_navigation":
        assert p.tabs[n].endswith("/other")
    else:
        assert p.n not in p.tabs
    with c.lease(ok, event):
        pass
    assert c.opens == 1


@pytest.mark.parametrize("kind", ["wos", "cnki"])
def test_site_23_records_share_one_page_across_leases(monkeypatch, session, kind):
    c, p = session
    log = []

    def track(action, **kw):
        if action == "AGY 临时页面":
            log.append(kw["state"])

    root = (
        "https://www.webofscience.com/wos/woscc/full-record/WOS:"
        if kind == "wos"
        else "https://kns.cnki.net/kcms2/article/abstract?v="
    )
    monkeypatch.setattr(site, "chrome", c)
    monkeypatch.setattr(
        site, "verified_snapshot", lambda *args: 'RootWebArea "Abstract only"'
    )
    r = site.Site(kind, ok, track)
    r.rows = [
        dict(title=f"Example paper {i}", url=root + str(i), links=[]) for i in range(23)
    ]
    for index in range(1, 24):
        assert r.read(index) is None
        if index < 23:
            assert p.tabs == {**p.original, 10: root + str(index - 1)}
            assert not p.closed
    r.close()
    assert p.tabs == p.original and p.closed == [10]
    assert c.opens == 1 and p.operations.count("navigate_page") == 23
    assert log == ["created"] + ["reused"] * 22 + ["closed"]
    assert p.operations.count("new_page") == p.operations.count("close_page") == 1
    assert "select_page" not in p.operations


@pytest.mark.parametrize(
    "change",
    [
        "takeover",
        "during_lease",
        "gone",
        "disconnected",
        "new_session",
        "cancel",
        "during_read",
        "new_user_tab",
        "lost_before_close",
    ],
)
def test_task_page_does_not_follow_user_or_reconnect(session, change):
    c, p = session
    page = TaskPage(event)
    home = "https://www.webofscience.com/wos/woscc/basic-search"
    result = "https://www.webofscience.com/wos/woscc/summary/abc"
    user = "https://www.webofscience.com/wos/woscc/full-record/WOS:999"
    with c.lease(ok, event) as t:
        page.bind(t)
        with t.background(home, allow) as (n, _):
            p.tabs[n] = t.owned[n] = result
            if change == "during_read":
                page.close()
    if change in {"takeover", "lost_before_close"}:
        p.tabs[n] = user
    if change == "gone":
        del p.tabs[n]
    if change == "new_user_tab":
        p.tabs[27] = user
    if change in {"disconnected", "new_session"}:
        c.close()
    if change == "new_session":
        other = Process()
        other.tabs[n] = result
        c.process = other
    if change in {"takeover", "gone", "new_session", "during_lease"}:
        with pytest.raises(Unavailable, match="page_changed"):
            with c.lease(ok, event) as t:
                page.bind(t)
                if change == "during_lease":
                    p.tabs[n] = user
                with t.background(home, allow):
                    pytest.fail("must not overwrite the user's tab")
    page.close()
    page.close()
    if change in {"takeover", "during_lease", "lost_before_close"}:
        assert p.tabs[n] == user
    elif change == "new_session":
        assert other.tabs[n] == result and not other.closed
    elif change == "disconnected":
        assert not p.closed
    else:
        assert n not in p.tabs
    if change == "new_user_tab":
        assert p.tabs[27] == user
    assert all(p.tabs[k] == v for k, v in p.original.items())
    assert c.opens == 1 and p.operations.count("new_page") == 1
    assert p.operations.count("navigate_page") == 1


def test_search_then_mixed_links_keep_one_tab_and_stop_on_first_full_text(
    session, monkeypatch
):
    c, p = session
    monkeypatch.setattr(site, "chrome", c)
    monkeypatch.setattr(site.time, "sleep", lambda _: None)
    root = "https://www.webofscience.com/wos/woscc/"
    detail = root + "full-record/WOS:567"
    paper = "https://www.nature.com/articles/123"
    title = "A recent study of discourse"

    def snap(tabs, n, url):
        assert n == 10 and n not in tabs.original
        if url == detail:
            return f'heading "{title}" level="1"\nlink "Full Text" url="{paper}"'
        if url == paper:
            return "Full article"
        if "fill" not in p.operations:
            return 'uid=1_2 textbox "Search"'
        return f'link "{title}" url="{detail}"\nlink "Other study of discourse" url="{detail}7"'

    monkeypatch.setattr(site, "verified_snapshot", snap)
    monkeypatch.setattr(
        site,
        "paper_text",
        lambda t, data: data if t == title and data == "Full article" else "",
    )
    monkeypatch.setattr(site, "_read_snapshot", lambda *args: "old tab")
    r = site.Site("wos", ok, event)
    assert len(r.search("discourse")["records"]) == 2
    assert r.read(1)["text"] == "Full article"
    assert (
        p.operations.count("new_page") == 1 and p.operations.count("navigate_page") == 3
    )
    assert p.closed == [10] and p.tabs == p.original
    r.close()
    assert p.closed == [10]


@pytest.mark.parametrize("mode", ["load_error", "render", "unchanged", "external"])
def test_recover_owned_page_after_first_publisher_miss(session, mode, monkeypatch):
    c, p = session
    target = "https://www.webofscience.com/wos/woscc/full-record/WOS:1"
    next_url = target + "2"
    page = TaskPage(event)
    if mode == "load_error":
        p.redirect = "chrome-error://chromewebdata/"
    if mode == "external":
        p.redirect = "https://example.org/unrelated"
    original = c._call

    def request(method, **kwargs):
        if (
            method == "navigate_page"
            and mode == "unchanged"
            and kwargs["url"] == target
        ):
            raise Unavailable("chrome_action_unavailable")
        return original(method, **kwargs)

    monkeypatch.setattr(c, "_call", request)
    with c.lease(ok, event) as t:
        page.bind(t)
        with pytest.raises(Unavailable):
            with t.background(target, allow):
                assert mode == "render"
                raise Unavailable("chrome_action_unavailable")
    p.redirect = ""
    with c.lease(ok, event) as t:
        if mode == "external":
            with pytest.raises(Unavailable, match="unexpected_redirect"):
                page.bind(t)
        else:
            page.bind(t)
            with t.background(next_url, allow) as (n, u):
                assert n == 10 and u == next_url
    page.close()
    assert p.operations.count("new_page") == 1
    if mode == "external":
        assert not p.closed and p.tabs[10] == "https://example.org/unrelated"
    else:
        assert p.closed == [10] and p.tabs == p.original


@pytest.mark.parametrize(
    "case",
    [
        "verified",
        "unknown",
        "site_only",
        "off",
        "retracted",
        "ambiguous",
        "wrong_work",
        "no_doi",
        "no_pdf",
        "user_data",
        "incomplete",
        "wrong_domain",
    ],
)
def test_public_copy_only_for_an_exact_selected_wos_title(case, monkeypatch, session):
    from zotero_research import public_pdf
    from thesis_research.openalex import OpenAlex, IndexUnavailable

    c, p = session
    title = "A multilingual discourse corpus and analysis"
    if case == "user_data":
        title += " example@invalid.test"
    record = "https://www.webofscience.com/wos/woscc/full-record/WOS:333"
    pub = "https://www.nature.com/articles/sample"
    pdf = "https://www.cambridge.org/core/publications/sample.pdf"
    queries, downloads = [], []

    def old(*args):
        return f'link "{title}" url="{record}"\nlink "Full Text" url="{pub}"'

    def lookup(index, value):
        assert value == title and index.remaining == 1
        queries.append(value)
        if case == "ambiguous":
            raise IndexUnavailable("no unique match")
        return dict(
            doi="" if case == "no_doi" else "10.1234/discourse",
            title=title if case != "wrong_work" else title + " part two",
            is_retracted=case == "retracted",
            pdf_url=""
            if case == "no_pdf"
            else ("https://example.org/test.pdf" if case == "wrong_domain" else pdf),
        )

    def download(url, name, check, *, indexed=False):
        if not indexed:
            assert url == pub
            return None
        assert indexed and url == pdf and name == title
        downloads.append(name)
        if case != "incomplete":
            return url, [
                dict(title="Introduction", text="A"),
                dict(title="Conclusion", text="B"),
            ]

    monkeypatch.setattr(site, "chrome", c)
    monkeypatch.setattr(site, "_read_snapshot", old)
    monkeypatch.setattr(
        site, "verified_snapshot", lambda *args: 'RootWebArea "Abstract"'
    )
    monkeypatch.setattr(site.time, "sleep", lambda t: None)
    monkeypatch.setattr(OpenAlex, "resolve", lookup)
    monkeypatch.setattr(public_pdf, "read", download)
    r = site.Site("wos", ok, event)
    if case != "off":
        r.wos_key = lambda: None
    r.site_only = case == "site_only"
    assert r.search("discourse")["records"][0]["title"] == title
    if case == "unknown":
        r.rows[0]["title"] = "A different paper with a similar title"
    result = r.read(1)
    assert bool(result) == (case == "verified")
    if result:
        assert (
            result["rank"] == 1 and result["site"] == "wos" and result["title"] == title
        )
        assert result["pages"] == 2 and result["text"].endswith("Conclusion\nB")
    assert bool(queries) == (case not in {"off", "site_only", "unknown", "user_data"})
    assert bool(downloads) == (case in {"verified", "incomplete"})
    assert p.tabs == p.original
    r.close()


@pytest.mark.parametrize(
    "path,after,allowed",
    [
        ("/article/10.1234/abc", "/article/10.1234/abc?utm_source=wos", True),
        ("/article/10.1234/abc", "/article/10.1234/other", False),
        ("/article/10.1234/abc", "/article/10.1234/abc?other=work", False),
        (
            "/wos/woscc/full-record/WOS:123",
            "/wos/woscc/full-record/WOS:123#abstract",
            True,
        ),
        ("/wos/woscc/full-record/WOS:123", "/wos/woscc/full-record/WOS:456", False),
        ("/article?id=123", "/article?id=456", False),
    ],
)
def test_same_persistent_path_only_on_owned_page(path, after, allowed):
    from zotero_research.agy_chrome import same_article

    host = "https://www.webofscience.com"
    assert same_article(host + path, host + after) is allowed
    assert not same_article(host + path, "https://example.net" + after)


def test_no_approval_loop(session):
    c, p = session
    p.failed = True
    for n in range(8):
        reason = "chrome_connection_cooldown" if n else "chrome_connection_failed"
        with (
            pytest.raises(Unavailable, match=reason),
            c.lease(ok, event),
        ):
            pass
    assert c.opens == 1 and p.operations == ["list_pages"] and not p.active


@pytest.mark.parametrize(
    "case, reason",
    [
        ("timeout", "chrome_connection_timeout"),
        ("no_tabs", "chrome_no_session"),
        ("denied", "chrome_permission_unavailable"),
        ("transport", "chrome_transport_unavailable"),
        ("unknown", "chrome_connection_failed"),
    ],
)
def test_chrome_first_failure_and_suppressed_retry_are_distinct(session, case, reason):
    c, p = session
    records = []
    calls = []

    def response(method, request, timeout):
        calls.append((request["name"], timeout))
        if case == "timeout":
            raise TimeoutError("private")
        if case == "transport":
            raise OSError("private")
        return dict(
            isError=case != "no_tabs",
            content=[
                dict(
                    type="text",
                    text="Permission denied: private"
                    if case == "denied"
                    else "private",
                )
            ],
        )

    def record(action, **details):
        records.append((action, details))

    p.request = response
    with pytest.raises(Unavailable, match=reason), c.lease(ok, record):
        pass
    with (
        pytest.raises(Unavailable, match="chrome_connection_cooldown"),
        c.lease(ok, record),
    ):
        pass
    assert calls == [("list_pages", 60)]
    assert records[0][0] == "AGY Chrome 正在连接"
    assert records[1][1]["reason"] == records[2][1]["previous"] == reason
    assert records[2][1]["seconds"] > 0
    assert "private" not in str(records)


def test_chrome_reuse_no_new_permission_notice(session):
    c, p = session
    events = []

    def record(action, **details):
        events.append(action)

    for _ in range(2):
        with c.lease(ok, record):
            pass
    assert c.opens == events.count("AGY Chrome 正在连接") == 1
    assert events.count("AGY Chrome 连接") == 2


def test_tab_list():
    assert parse_pages("1: New Tab (chrome://newtab/) [selected]") == {
        1: "chrome://newtab/"
    }
    assert parse_pages(
        "7: My tab (https://example.net/q(x)) [selected]\n8: about:blank#123\n9: chrome://settings"
    ) == {7: "https://example.net/q(x)", 8: "about:blank#123"}


@pytest.mark.parametrize(
    "markup, found",
    [
        ('StaticText "DOI"\nStaticText "10.1234/Test.2"', True),
        ('link "Publisher" url="https://doi.org/10.1234/Test.2"', True),
        ('StaticText "DOI: 10.1234/Test.2"', True),
        ('StaticText "DOI：10.1234/Test.2"', True),
        (
            'StaticText "DOI"\nStaticText "10.1234/Test.2"\nheading "References" level="2"\n'
            'StaticText "DOI: 10.2345/other"',
            True,
        ),
        ('StaticText "DOI: 10.1234/Test.2"\nStaticText "DOI: 10.2345/other"', False),
        ('StaticText "DOI: 10.1234/Test.2?tracking=private"', False),
        ('link "Publisher" url="https://example.org/10.1234/Test.2"', False),
        (
            'heading "Cited References" level="2"\nStaticText "DOI: 10.1234/Test.2"',
            False,
        ),
    ],
)
def test_record_doi_belongs_to_selected_work_only(markup, found):
    title = "An example scholarly article"
    data = f'heading "{title}" level="1"\n' + markup
    assert site._record_doi(data, title) == (
        "https://doi.org/10.1234/test.2" if found else ""
    )
    assert site._record_doi(data, "Another paper entirely") == ""


@pytest.mark.parametrize(
    "mode",
    [
        "verified",
        "missing",
        "disabled",
        "site_only",
        "wrong_title",
        "wrong_doi",
        "retracted",
        "incomplete",
        "late",
        "blocked_host",
    ],
)
def test_woS_copy_after_detail_only(monkeypatch, mode):
    from contextlib import contextmanager
    from zotero_research import public_pdf
    from thesis_research.openalex import OpenAlex

    title = "An example scholarly article"
    doi = "10.1234/Test.2"
    pdf = "https://www.cambridge.org/core/publications/sample.pdf"
    record = "https://www.webofscience.com/wos/woscc/full-record/WOS:000001"
    active, queries, downloads, snaps = [], [], [], []
    r = site.Site("wos", ok, event)
    r.site_only = mode == "site_only"
    if mode != "disabled":
        r.wos_key = lambda: None
    r.rows = [dict(title=title, url=record, links=[])]

    @contextmanager
    def background(url, allowed):
        assert allowed(record) and url == record
        active.append(True)
        yield 3, record
        active.pop()

    @contextmanager
    def lease(check, event):
        yield SimpleNamespace(original={}, background=background)

    def snapshot(tabs, n, url):
        assert url == record and n == 3
        snaps.append(n)
        if mode == "late" and len(snaps) == 1:
            return 'RootWebArea "Web of Science"'
        data = f'heading "{title}" level="1"\n'
        return data if mode == "missing" else data + f'StaticText "DOI: {doi}"'

    def resolve(index, value):
        assert (
            not active
            and index.remaining == 1
            and value == "https://doi.org/" + doi.lower()
        )
        queries.append(value)
        return dict(
            title=title if mode != "wrong_title" else "Other study",
            doi="10.1234/Other" if mode == "wrong_doi" else doi,
            is_retracted=mode == "retracted",
            pdf_url="https://example.org/file.pdf" if mode == "blocked_host" else pdf,
        )

    def read(url, name, check, *, indexed):
        assert indexed and url == pdf and name == title
        downloads.append(url)
        if mode != "incomplete":
            return url, [
                dict(title="Methods", text="sample"),
                dict(title="Conclusions", text="done"),
            ]

    monkeypatch.setattr(site.chrome, "lease", lease)
    monkeypatch.setattr(site, "verified_snapshot", snapshot)
    monkeypatch.setattr(site.time, "sleep", lambda _: None)
    monkeypatch.setattr(OpenAlex, "resolve", resolve)
    monkeypatch.setattr(public_pdf, "read", read)
    body = r.read(1)
    if mode in {"verified", "late"}:
        assert body["title"] == title and body["site"] == "wos" and body["rank"] == 1
        assert body["pages"] == 2 and "Conclusions\ndone" in body["text"]
    else:
        assert body is None
    assert r.read(1) is None
    assert len(queries) == int(mode not in {"missing", "site_only", "disabled"})
    assert len(downloads) == int(mode in {"verified", "late", "incomplete"})
    assert not active


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/a",
        "https://127.0.0.1/abc",
        "https://arxiv.org@localhost/a",
        "https://arxiv.org:8000/a",
        "https://arxiv.org/abc?token=secret",
        "file:///C:/users/foo",
        "https://evil.invalid/x",
        "https://[xx/",
        "https://arxiv.org\\@example.org/x",
    ],
)
def test_no_arbitrary_downloads(url):
    assert not copies.repository(url)
    assert not site.body_url("wos", url)
    assert not site.body_url("cnki", url)


def test_failover_and_profile_copies(monkeypatch):
    def paper(n):
        return dict(
            title=f"Article title paper {n}",
            source=f"W{n}",
            doi=f"10.1234/study{n}",
            pdf_url=f"https://arxiv.org/pdf/{n}",
        )

    def fetch(url, paper, check):
        check()
        if paper["source"] == "W3":
            return dict(paper, text="good")
        return None

    monkeypatch.setattr(copies, "extract", fetch)
    monkeypatch.setattr(copies, "indexed_copy", lambda *a: "")
    obs = copies.PublicCopies()
    papers = [paper(i) for i in range(1, 6)]
    a, reused = obs.read(papers, ok)
    assert not reused and a["source"] == "W3"
    a["rank"] = 1
    b, reused = obs.read(papers[::-1], ok)
    assert reused and "rank" not in b
    assert obs.read(papers[:2], ok) == (None, False)
    assert obs.read([dict(papers[2], is_retracted=True)], ok) == (None, False)
    assert not copies.PublicCopies().read(papers, ok)[1]

    def deny():
        raise ValueError("revoked")

    with pytest.raises(ValueError, match="revoked"):
        obs.read(papers, deny)


def test_slow_index(monkeypatch):
    url = "https://example.edu/author/paper.pdf"

    def retrieve(path, *args):
        if "/cdx/" in path:
            raise ValueError("index_timeout")
        return json.dumps(
            {
                "url": url,
                "archived_snapshots": {
                    "closest": {
                        "status": "200",
                        "available": True,
                        "timestamp": "20190101012345",
                    }
                },
            }
        )

    monkeypatch.setattr(copies, "get", retrieve)
    monkeypatch.setattr(copies, "extract", lambda path, *args: path)
    assert (
        copies.archived(url, {"year": 2019}, ok)
        == "https://web.archive.org/web/20190101012345id_/" + url
    )


def test_timeout(monkeypatch):
    def slow(*args):
        time.sleep(0.24)

    monkeypatch.setattr(copies, "indexed_copy", slow)
    start = time.monotonic()
    assert (
        copies.find_one([dict(title="Test article", source="W1")], ok, budget=0.03)
        is None
    )
    assert time.monotonic() - start < 0.6


def test_permission_change_and_paging():
    c = client()
    task = SimpleNamespace(cancelled=threading.Event(), task_id="test")
    runtime = SimpleNamespace(store=SimpleNamespace(record_event=event))
    guided = Reading(runtime, task, c, "cnki", None, "读一篇", ok)
    guided.body = {"title": "A title", "text": "a" * 120001}
    one = guided.call({"offset": 0})
    two = guided.call({"offset": one["next_offset"]})
    assert (
        one["text"] + two["text"] == guided.body["text"] and two["next_offset"] is None
    )
    c.permissions = TurnPermissions("ask")
    with pytest.raises(ValueError, match="policy_changed"):
        guided.call({"offset": 0})
    guided.close()
    assert not guided.body
    with pytest.raises(ValueError, match="task_not_active"):
        guided.call({"offset": 0})


def test_verify_site_paper():
    title = "Research article title"
    sample = (
        f'uid=3_1 RootWebArea "{title}"\nuid=3_2 "Introduction"\nuid=3_3 "'
        + "word " * 420
        + '"\nuid=3_4 "Methods"\nuid=3_5 "Conclusion"'
    )
    assert site.paper_text(title, sample)
    assert not site.paper_text("Other title", sample)
    assert not site.paper_text(title, sample[:300])
    assert not site.paper_text(title, sample + " 安全验证 captcha challenge")
    assert not site.paper_text(title, sample.split("uid=3_4")[0])
