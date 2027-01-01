"""Run the real agent loop over simultaneous model choices and one session."""

import threading

import pytest
from thesis_research.openalex import OpenAlex
from zotero_research import public_pdf
from zotero_research.browser_bridge import BrowserBridge
from zotero_research.online_routing import AutoOnlinePaperReader, BrowserRoutes
from test_online_search_continuation import CapturedModel, call, final, paper, prepare


@pytest.mark.parametrize("mode", ["choose_one", "specific"])
def test_two_batched_reads_respect_mode_and_keep_receipts(tmp_path, monkeypatch, mode):
    question = (
        "在 Chrome 的 Web of Science 找一篇同方向论文讲解全文。"
        if mode == "choose_one"
        else "在 Chrome 的 Web of Science 里只读第一篇的全文，不换篇。"
    )
    home = "https://www.webofscience.com/wos/woscc/"
    records = [
        paper(i, url=home + f"full-record/WOS:000000{i}", doi=f"10.1234/paper.{i}")
        for i in [1, 2]
    ]
    bridge = BrowserBridge()
    sid = bridge.register(
        dict(
            browser="Chrome",
            tabs=[
                dict(id=3, url=home + "basic-search", title="Web of Science"),
                dict(id=9, url="https://example.org/library", title="Personal"),
            ],
        )
    )["session_id"]
    started, release, finished = (threading.Event() for _ in range(3))
    actions = []
    caller = threading.current_thread()

    def request(session, command, check, **kw):
        assert session == sid
        action = command["action"]
        actions.append(action)
        if action == "finish_research":
            return {"minimized": 0}
        assert command["tab_id"] == 3
        if action == "search":
            return dict(kind="results", candidates=records)
        assert action == "open"
        i = int(command["url"][-1])
        if i == 2:
            assert mode == "choose_one"
            assert started.wait(3) and not finished.is_set()
        return dict(kind="article", candidates=[records[i - 1]])

    def resolve(index, doi):
        i = int(doi[-1])
        if mode == "choose_one" and i == 1:
            started.set()
            try:
                assert release.wait(5)
                index.check()
            finally:
                finished.set()
        if mode == "specific":
            assert i == 1
        return dict(records[i - 1], pdf_url=f"https://arxiv.org/pdf/2101.000{i}")

    def fetch(url, title, check, **kw):
        if mode == "choose_one":
            assert threading.current_thread() is not caller
        return url, [
            dict(title=f"Part {i}", text=f"Evidence from {title}. " * 65)
            for i in (1, 2, 3)
        ]

    bridge.request = request
    monkeypatch.setattr(OpenAlex, "resolve", resolve)
    monkeypatch.setattr(public_pdf, "read", fetch)
    chosen = "〔网2〕" if mode == "choose_one" else "〔网1〕"

    def script(step, messages):
        if step == 1:
            return call(
                "search_online_papers", dict(query="rhetoric", selection=mode), "search"
            )
        if step == 2:
            msg = call("read_online_paper", dict(source="〔网1〕"), "read-1")
            msg.tool_calls.extend(
                call("read_online_paper", dict(source="〔网2〕"), "read-2").tool_calls
            )
            return msg
        if not any(
            '"full_reading"' in str(m.content) for m in messages if m.type == "tool"
        ):
            assert step == 3 and reader.papers[chosen].get("sections")
            return call("read_online_paper", dict(source=chosen), "read-verified")
        return final("The full paper describes rhetorical evidence." + chosen)

    _, _, tid, agent = prepare(tmp_path, CapturedModel(script), question=question)
    routes = BrowserRoutes(bridge, question)
    routes.wos_copy_enabled = True
    reader = AutoOnlinePaperReader(None, routes, lambda: None, agent._tokenizer)
    try:
        outcome = agent.run(tid, question, online_reader=reader)
    finally:
        release.set()
        routes.close()
    assert outcome["status"] == "completed"
    assert chosen in outcome["result"]
    assert actions.count("open") == (2 if mode == "choose_one" else 1)
    assert reader.delivered == {(chosen, n) for n in range(3)}
    assert not bridge.leases
