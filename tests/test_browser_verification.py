"""Only the current, live browser challenge can offer a window switch."""

import json
import threading
from types import SimpleNamespace

import pytest

from test_browser_bridge import FakeBinding, Tokenizer, candidate
from zotero_research import browser_verification as bv
from zotero_research.browser_reader import BrowserPaperReader


@pytest.mark.parametrize("browser", ["Chrome", "Edge"])
def test_wait_is_transient_and_resumes_the_original_page(monkeypatch, browser):
    gate = bv.Verification(threading.Event())
    page = {"kind": "article", "candidates": [candidate(sections=[{"text": "Text."}])]}
    binding = FakeBinding(
        [
            {"status": "needs_user", "url": "https://kns.cnki.net/test?token=private"},
            {"status": "needs_user"},
            {"kind": "navigation", "loading": True},
            page,
        ]
    )
    binding.browser = browser
    states = []
    monkeypatch.setattr("time.sleep", lambda _: states.append(gate.current()))
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    reader.browser_verification = gate
    assert reader._request("open", url="https://kns.cnki.net/test") == page
    assert states[0]["browser"] == browser
    assert len({s["id"] for s in states if s}) == 1
    assert "private" not in json.dumps(states)
    assert states[-1] is None and gate.current() is None


def test_fallback_checks_live_prompt_before_focus(monkeypatch):
    clock = [12.0]
    monkeypatch.setattr(bv, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    called = []
    monkeypatch.setattr(bv, "_reveal", lambda *args: called.append(args) or "shown")
    event = threading.Event()
    gate = bv.Verification(event)
    binding = SimpleNamespace(browser="Chrome", tab={"url": "https://kns.cnki.net"})
    with gate.waiting(binding, {"status": "needs_user"}):
        ticket = gate.current()["id"]
        assert gate.reveal(ticket, True) == "skipped"
        clock[0] += 2.1
        assert gate.reveal(ticket, True) == "skipped"
        gate.observe({"status": "needs_user"})
        assert gate.reveal(ticket, True) == "shown"
        assert gate.reveal(ticket, True) == "skipped"
        assert called == [("Chrome", "kns.cnki.net", True)]
        assert gate.reveal(ticket, False) == "shown"
    assert gate.reveal(ticket, False) == "expired"
    with gate.waiting(binding, {"status": "needs_user"}):
        assert gate.reveal(ticket, False) == "expired"
        new = gate.current()["id"]
        event.set()
        assert gate.current() is None and gate.reveal(new, False) == "expired"
    assert len(called) == 2


@pytest.mark.parametrize(
    "status", ["permission_required", "loading", "access_denied", None]
)
def test_dont_treat_loading_or_denial_as_a_challenge(status):
    gate = bv.Verification(threading.Event())
    with gate.waiting(SimpleNamespace(browser="Edge"), {"status": status}):
        assert gate.current() is None


def test_failure_and_ambiguous_targets(monkeypatch):
    windows = [
        (1, "HTML阅读-论文 - Google Chrome"),
        (2, "Web of Science - Google Chrome"),
    ]
    assert bv._choose(windows, "kns.cnki.net") == 1
    assert bv._choose(windows, "www.webofscience.com") == 2
    assert bv._choose(windows, "fakecnki.net") is None
    assert bv._choose(windows + [(3, "中国知网")], "kns.cnki.net") is None
    assert bv._choose([], "cnki.net") is None
    assert bv._choose(windows[:1], "kns.cnki.net") == 1
    gate = bv.Verification(threading.Event())
    with pytest.raises(TimeoutError):
        with gate.waiting(SimpleNamespace(browser="Chrome"), {"status": "needs_user"}):
            assert gate.current()
            raise TimeoutError()
    assert gate.current() is None


def test_events_are_current_not_historical(monkeypatch):
    from zotero_research.runtime import PluginWorkspace, ChatWorkspace

    gate = bv.Verification(threading.Event())
    workspace = PluginWorkspace.__new__(PluginWorkspace)
    workspace.jobs = {"a": SimpleNamespace(browser_verification=gate)}
    workspace.lock = threading.Lock()
    workspace.client_requests = SimpleNamespace(current=lambda _: None)
    workspace.store = None
    monkeypatch.setattr(
        "zotero_research.token_usage.conversation_usage", lambda *_: None
    )

    def events(*args):
        yield ": heartbeat"
        with gate.waiting(SimpleNamespace(browser="Chrome"), {"status": "needs_user"}):
            yield ": heartbeat"
            yield ": heartbeat"
        yield ": heartbeat"

    monkeypatch.setattr(ChatWorkspace, "_events", events)
    output = [
        json.loads(s[6:])
        for s in workspace._events("cid", "a")
        if s.startswith("data: ")
    ]
    assert [s["type"] for s in output] == ["browser_verification"] * 2
    assert output[0]["request"]["browser"] == "Chrome"
    assert output[1]["request"] is None
