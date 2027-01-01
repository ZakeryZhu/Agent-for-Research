"""Store-extension protocol replay with real PDF parsing and text receipts."""

from pathlib import Path

import pytest

from thesis_research import full_reading
from thesis_research.paper_hunt import PaperHunt
from zotero_research.browser_reader import BrowserPaperReader
from zotero_research.browser_bridge import BrowserBridge
from zotero_research.shortlist_reading import attempt, SearchClock
from test_browser_pdf import PDFBinding
from test_browser_bridge import candidate
from test_wos_refresh import TextTokenizer

TITLE = "Mac 研究流程测试"
SITE = "https://publisher.example"
ROOT = SITE + "/paper"
PDF = SITE + "/download.pdf"
ENTRY = SITE + "/download?id=1"
GATE = dict(status="needs_user", retry_action=True)
PAPER = candidate(url=ROOT, title=TITLE)
BODY = [dict(title="Findings", text="This is the article body. " * 100)]


def landing(*links, body=False, row=PAPER):
    return dict(
        kind="article",
        url=row["url"],
        candidates=[dict(row, sections=BODY) if body else row],
        links=[dict(url=u, text=t) for u, t in links],
    )


class Connection(PDFBinding):
    browser = "Chrome"
    tab = {"url": ROOT, "title": TITLE}

    def __init__(self, replies):
        super().__init__(
            (Path(__file__).parent / "mac_fixtures/native-table.pdf").read_bytes()
        )
        self.replies = list(replies)

    def request(self, action, check, **args):
        check()
        if self.replies:
            self.calls.append((action, args))
            return self.replies.pop(0)
        assert action in ("read_pdf", "pdf_chunk", "pdf_release"), (action, args)
        return super().request(action, check, **args)


@pytest.fixture
def clock(monkeypatch):
    now = [0]
    monkeypatch.setattr("time.monotonic", lambda: now[0])
    monkeypatch.setattr("time.sleep", lambda n: now.__setitem__(0, now[0] + n))
    return now


def make(*steps):
    conn = Connection(steps)
    r = BrowserPaperReader(conn, lambda: None, TextTokenizer())
    p = r._ingest(dict(kind="results", candidates=[PAPER]))[0]
    s = p["source"]
    r.exposed.add(s)
    logs = []
    r.audit_reading = lambda name, data: logs.append((name, data))
    return r, s, logs


@pytest.mark.parametrize("shortlist", [False, True])
@pytest.mark.parametrize(
    "case",
    [
        "delayed_pdf",
        "verified_html",
        "html_entry",
        "viewer",
        "refreshed_pdf",
        "pdf_to_html",
        "denied",
        "wrong_paper",
        "other_pdf",
        "preview",
        "bad_pdf_then_html",
    ],
)
def test_verified_routes(case, shortlist, clock):
    pdf = landing((ENTRY, "下载PDF"))
    html = landing(body=True)
    old = landing((PDF, "PDF"))
    steps = {
        "delayed_pdf": [GATE, {"kind": "navigation"}, landing(), pdf],
        "verified_html": [GATE, html],
        "html_entry": [GATE, landing((SITE + "/reader", "阅读全文")), html],
        "viewer": [GATE, dict(kind="navigation", url=PDF)],
        "refreshed_pdf": [old, GATE, pdf],
        "pdf_to_html": [old, GATE, html],
        "denied": [GATE, dict(pdf, status="access_denied")],
        "wrong_paper": [
            GATE,
            landing(
                (ENTRY, "PDF"),
                row=candidate(url=SITE + "/other", title="Other paper here"),
            ),
        ],
        "other_pdf": [GATE, pdf],
        "preview": [GATE, dict(html, status="preview_only")],
        "bad_pdf_then_html": [
            GATE,
            landing((ENTRY, "PDF"), (SITE + "/body", "Full Text")),
            dict(error="missing pdf"),
            html,
        ],
    }[case]
    r, s, logs = make(*steps)
    if case == "other_pdf":
        r.papers[s]["title"] = "A distinct research article about translation"
        r.binding.replies[-1] = landing(
            (ENTRY, "PDF"), row=dict(PAPER, title=r.papers[s]["title"])
        )
    if shortlist:
        with attempt(r, SearchClock()):
            result = r.read(s)
    else:
        h = PaperHunt(r, lambda *a: None)
        h.configure("specific", True)
        result = h.run("read", s, lambda: r.read(s))
    assert not r.binding.replies
    assert any(name == "验证后检查入口" for name, _ in logs)
    if case in {"denied", "wrong_paper", "other_pdf", "preview"}:
        assert not r.papers[s].get("sections") and not result.get("passage")
        if case != "other_pdf":
            assert all(a != "read_pdf" for a, _ in r.binding.calls)
        return
    assert r.pages[s] and not r.papers[s]["body_truncated"]
    assert full_reading.gaps(r, [s]), "Fetching is not delivery"
    output = full_reading.packet(r, s, result)
    assert output["remaining_parts"] == 0
    if case in ("delayed_pdf", "refreshed_pdf", "viewer"):
        assert "256" in str(output)
        assert r.binding.calls[-1][0] == "pdf_release"
        urls = [p["url"] for a, p in r.binding.calls if a == "read_pdf"]
        assert (
            urls
            == {"delayed_pdf": [ENTRY], "refreshed_pdf": [PDF, ENTRY], "viewer": [PDF]}[
                case
            ]
        )
    else:
        assert "article body" in str(output)


@pytest.mark.parametrize("failure", ["cancel", "invalid", "ok"])
def test_ownership_exists_before_first_page_request(failure):
    browser = BrowserBridge()
    sid = browser.register({"browser": "Chrome", "tabs": []})["session_id"]
    calls = []

    def request(sid, cmd, check, **kw):
        calls.append(cmd)
        if cmd["action"] == "finish_research":
            return {"closed": 1}
        if failure == "cancel":
            raise RuntimeError("cancel")
        return dict(tab=dict(id=411, url=ROOT if failure == "ok" else SITE))

    browser.request = request
    if failure == "ok":
        binding = browser.open_tab(sid, ROOT, lambda: None)
        binding.close(return_to_app=True)
        assert binding.cleanup["closed"] == 1
    else:
        with pytest.raises((ValueError, RuntimeError)):
            browser.open_tab(sid, ROOT, lambda: None)
    assert [c["action"] for c in calls] == ["create_tab", "finish_research"]
    assert calls[0]["lease_id"] == calls[1]["lease_id"]
    assert not browser.leases


def test_finish_survives_slow_native_host():
    browser = BrowserBridge()
    sid = browser.register(
        {"browser": "Chrome", "tabs": [dict(id=66, url=ROOT, title=TITLE)]}
    )["session_id"]
    binding = browser.bind(sid, 66)
    binding.close(return_to_app=True)
    command = browser.poll(sid)["command"]
    assert (
        command["action"] == "finish_research" and command["lease_id"] == binding.lease
    )
    assert not browser.poll(sid)["command"]
    assert not browser.leases


def test_multi_read_after_premature_answer(tmp_path):
    from test_online_search_continuation import (
        Binding,
        CapturedModel,
        call,
        final,
        paper,
        prepare,
    )

    question = "找两篇修辞结构的论文，分别讲解全文。"
    binding = Binding(
        [
            {"kind": "results", "candidates": [paper(1), paper(2)]},
            *[
                {"kind": "article", "candidates": [paper(i, sections=BODY)]}
                for i in (1, 2)
            ],
        ]
    )

    def script(step, messages):
        if step == 1:
            return call(
                "search_online_papers",
                dict(query="rhetoric", selection="multiple", target_count=2),
                "s1",
            )
        if step in (2, 4):
            return call(
                "read_online_paper",
                dict(source=f"〔网{step // 2}〕", purpose="获取论文的实际研究证据"),
                f"r{step}",
            )
        if step == 3:
            return final("第一篇的结果。〔网1〕")
        assert step == 5
        return final("两篇研究各自的发现。〔网1〕〔网2〕")

    _, _, tid, agent = prepare(tmp_path, CapturedModel(script), question=question)
    reader = BrowserPaperReader(binding, lambda: None, agent._tokenizer)
    result = agent.run(tid, question, online_reader=reader)
    assert result["status"] == "completed"
    assert {s for s, _ in reader.delivered} == {"〔网1〕", "〔网2〕"}
    assert not full_reading.gaps(reader, ["〔网1〕", "〔网2〕"])


@pytest.mark.parametrize("has_pdf", [False, True])
def test_sage_access_message_is_not_an_article(clock, has_pdf):
    page = landing((ENTRY, "PDF")) if has_pdf else landing()
    page["candidates"] = [
        dict(
            PAPER,
            sections=[
                {
                    "title": "Get full access to this article",
                    "text": "View all access and purchase options for this article.",
                }
            ],
        )
    ]
    r, s, _ = make(GATE, *([page] if has_pdf else [page] * 7))
    result = r.read(s)
    assert bool(r.pages.get(s)) == has_pdf
    if has_pdf:
        assert "256" in str(full_reading.packet(r, s, result))
    assert "purchase options" not in str(r.papers[s].get("sections"))
    assert ("pdf_release" in [act for act, _ in r.binding.calls]) == has_pdf


@pytest.mark.parametrize(
    "case", ["grows", "stalls", "no_alternative", "returns_to_gate"]
)
def test_cnki_post_verification_progress(clock, case):
    page = dict(kind="article", url="https://kns.cnki.net/reader/xml?article=1")
    start = [
        {"title": title, "text": "语料分析" * 100}
        for title in ["正文", "理论基础", "研究语料与问题"]
    ]
    end = start + [
        {"title": f"研究发现{i}", "text": "方法和结果" * 80} for i in range(7)
    ]
    end += [{"title": "结论", "text": "全文结尾"}]
    early = page | {"candidates": [dict(PAPER, url=page["url"], sections=start)]}
    complete = page | {"candidates": [dict(PAPER, url=page["url"], sections=end)]}
    detail = landing((page["url"], "HTML阅读"))
    if case != "no_alternative":
        detail["links"].append(dict(url=PDF, text="PDF下载"))
    extras = [early] * 4 if case in ("stalls", "no_alternative") else [early, complete]
    if case == "returns_to_gate":
        extras = [GATE, complete]
    r, s, logs = make(detail, GATE, early, *extras)
    result = r.read(s)
    p = r.papers[s]
    assert not r.binding.replies
    if case == "stalls":
        assert "256" in str(p["sections"]) and not p["body_truncated"]
        assert "pdf_release" in [act for act, _ in r.binding.calls]
    elif case == "no_alternative":
        assert p["body_truncated"] and result["body_truncated"]
    else:
        assert len(p["sections"]) == 11 and not p["body_truncated"]
        assert "全文结尾" in str(full_reading.packet(r, s, result))
        assert "read_pdf" not in [act for act, _ in r.binding.calls]


@pytest.mark.parametrize("problem", ["broken", "challenge", "still_broken"])
def test_wos_error_page_recovery_stays_in_session(problem):
    from zotero_research.online_routing import (
        AutoOnlinePaperReader,
        BrowserRoutes,
        ENTRIES,
    )

    bridge = BrowserBridge()
    entry = ENTRIES["webofscience.com"]
    sid = bridge.register(
        {"browser": "Chrome", "tabs": [dict(id=1, url=entry, title="WoS")]}
    )["session_id"]
    commands = []

    def request(session, cmd, check, **kwargs):
        assert session == sid
        commands.append(cmd)
        if cmd["action"] == "create_tab":
            assert cmd["url"] == entry
            return {"tab": dict(id=2, url=entry)}
        if cmd["action"] == "finish_research":
            return {"closed": 0}
        if problem == "challenge":
            return {"status": "permission_required"}
        if cmd["tab_id"] == 1 or problem == "still_broken":
            return {"error": "Frame with ID 0 is showing error page"}
        return dict(kind="results", candidates=[PAPER])

    bridge.request = request
    routes = BrowserRoutes(bridge, "Chrome WoS")
    r = AutoOnlinePaperReader(None, routes, lambda: None, TextTokenizer())
    h = PaperHunt(r, lambda *a: None)
    h.configure("choose_one", True)

    def run():
        return h.run("search", "", lambda: r.search("rhetoric", ["webofscience.com"]))

    if problem == "broken":
        assert run()["candidates"][0]["title"] == TITLE
    elif problem == "challenge":
        assert run()["fulltext_status"] == "permission"
    else:
        with pytest.raises(ValueError, match="showing error page"):
            run()
    routes.close(return_to_app=True)
    actions = [c["action"] for c in commands]
    assert actions.count("create_tab") == int(problem != "challenge")
    assert actions.count("finish_research") == (1 if problem == "challenge" else 2)
    assert not bridge.leases
