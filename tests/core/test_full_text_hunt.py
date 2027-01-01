"""Replay selection, expiry, and receipt checks with the real research loop."""

from types import SimpleNamespace

import json

import pytest

from thesis_research import full_reading, paper_hunt
from thesis_research.paper_hunt import PaperHunt
from zotero_research.browser_bridge import BrowserBridge
from zotero_research.online_routing import AutoOnlinePaperReader, BrowserRoutes
from test_online_search_continuation import (
    Binding,
    CapturedModel,
    call,
    final,
    paper,
    prepare,
)


@pytest.mark.parametrize(
    "question",
    [
        "在 Chrome 的 Web of Science 上帮我找一篇同方向的论文，读完全文给我讲讲。",
        "帮我在 Chrome 的 Web of Science 上找一篇跟我正在读的这篇研究方向相近的论文，读完全文给我讲讲。",
        "Find a paper on a related topic in Web of Science. Walk me through it from start to finish.",
    ],
)
@pytest.mark.parametrize("entry", ["read", "open", "open_no_source"])
def test_verified_wos_read_then_repair_early_answer(
    tmp_path, question, entry, monkeypatch
):
    monkeypatch.setattr("time.sleep", lambda _: None)
    # Script only the model decisions. Actual tool binding, receipts and
    # finalization run unmodified. The model omits the mode on its first try.
    label = "〔网1〕"
    sections = [
        {"title": f"Part {i}", "text": f"Section {i} discusses evidence. " * 90}
        for i in range(1, 34)
    ]
    home = "https://www.webofscience.com/wos/woscc/"
    first, second = [
        paper(n, url=home + "full-record/WOS:000000" + str(n)) for n in (1, 2)
    ]
    binding = Binding(
        [
            {"kind": "results", "candidates": [first, second]},
            {"status": "needs_user", "message": "Please sign in."},
            {"kind": "article", "candidates": [dict(first, sections=sections)]},
            {"minimized": 0},
        ]
    )
    bridge = BrowserBridge()
    sid = bridge.register(
        dict(
            browser="Chrome",
            tabs=[
                dict(id=12, url=home + "basic-search", title="Web of Science"),
                dict(id=13, url="https://publisher.example/personal", title="Personal"),
            ],
        )
    )["session_id"]

    def respond(session, command, check, **kwargs):
        assert session == sid
        if command["action"] != "finish_research":
            assert command["tab_id"] == 12
        return binding.request(command["action"], check, command=command)

    bridge.request = respond

    def script(step, messages):
        if step == 1:
            return call("search_online_papers", {"query": "rhetoric"}, "missing-mode")
        if step == 2:
            assert "selection_required" in messages[-1].content
            assert not binding.calls
            return call(
                "search_online_papers",
                {"query": "rhetoric", "selection": "choose_one"},
                "find",
            )
        if step == 3:
            if entry == "read":
                return call("read_online_paper", {"source": label}, "first")
            args = {"url": first["url"]}
            if entry == "open":
                args["source"] = label
            return call("open_online_source", args, "first")
        if step == 4:
            assert len(reader.pages[label]) == 33
            incoming = json.loads(
                next(
                    m.content
                    for m in reversed(messages)
                    if getattr(m, "name", None)
                    in {"read_online_paper", "open_online_source"}
                )
            )
            assert 0 < len(incoming["full_reading"]) < 33
            return final("I am done already.〔网1〕")
        assert step <= 14
        if step == 5:
            assert any("交付记录" in m.content for m in messages)
            assert 0 < len(reader.delivered) < 33
        supplied = [
            json.loads(m.content)
            for m in messages
            if getattr(m, "name", None) in {"read_online_paper", "open_online_source"}
        ]
        if not any(p.get("remaining_parts") == 0 for p in supplied):
            args = {"source": label}
            if entry == "open":
                args["cursor"] = supplied[-1]["next_cursor"]
            return call("read_online_paper", args, f"continue-{step}")
        return final("The evidence in section 33 supports the conclusion.〔网1〕")

    model = CapturedModel(script)
    _, _, tid, agent = prepare(tmp_path, model, question=question)
    routes = BrowserRoutes(bridge, question)
    reader = AutoOnlinePaperReader(None, routes, lambda: None, agent._tokenizer)
    try:
        outcome = agent.run(tid, question, online_reader=reader)
    finally:
        routes.close(return_to_app=True)
    assert outcome["status"] == "completed"
    assert "section 33" in outcome["result"]
    assert reader.delivered == {(label, i) for i in range(33)}
    assert [a for a, _ in binding.calls] == [
        "search",
        "open",
        "snapshot",
        "finish_research",
    ]
    assert len({data["command"]["lease_id"] for _, data in binding.calls}) == 1
    assert not bridge.leases


def test_multiple_counts_distinct_verified_papers_across_long_reads(monkeypatch):
    now = [0]
    monkeypatch.setattr(paper_hunt, "time", SimpleNamespace(monotonic=lambda: now[0]))

    def check():
        pass

    reader = SimpleNamespace(
        check=check,
        exposed={"a", "b", "c"},
        searches={},
        pages={},
        delivered=set(),
        papers={"a": {"doi": "10.1/item"}, "b": {"doi": "10.1/ITEM"}, "c": {}},
    )
    hunt = PaperHunt(reader, lambda *args: None)
    hunt.configure("multiple", True, 2)
    batch = {"candidates": [{"source": s} for s in "abc"]}
    hunt.run("search", "", lambda: batch, request_key=("topic", 1))
    assert (
        "未新增"
        in hunt.run("search", "", pytest.fail, request_key=("topic", 1))["status"]
    )

    for source in "abc":

        def read():
            now[0] += 210
            reader.check()
            reader.papers[source].update(
                fetch_checked=True, sections=[{"text": "body"}]
            )
            reader.pages[source] = ["part"]
            return {"ok": True}

        assert hunt.run("read", source, read)["ok"]
        assert reader.check is check and reader.hunt is None
    assert hunt.run("search", "", pytest.fail)["sources"] == ["a", "c"]
    assert hunt.delivered_sources() == []
    reader.delivered.update({("a", 0), ("c", 0)})
    assert hunt.delivered_sources() == ["a", "c"]
    assert hunt.run("read", "c", dict) == {}


def test_no_timeout_after_paper_obtained(monkeypatch):
    now = [0]
    monkeypatch.setattr(paper_hunt, "time", SimpleNamespace(monotonic=lambda: now[0]))
    reader = SimpleNamespace(check=lambda: None, exposed={"a"}, papers={"a": {}})
    hunt = PaperHunt(reader, lambda *args: None)
    hunt.configure("choose_one", False)
    hunt.run("search", "", dict)
    reader.papers["a"].update(sections=[{"text": "verified text"}], fetch_checked=True)
    hunt.run("read", "a", dict)
    now[0] = 600
    assert hunt.run("read", "a", lambda: {"ok": True}) == {"ok": True}
    assert hunt.run("search", "", pytest.fail)["fulltext_status"] == "selected"
    assert not hunt.stopped


def test_multiple_never_becomes_one_from_words_in_the_question():
    assert full_reading.targets(None, "a", None, ["a"], ["a", "b"]) == ["a", "b"]
