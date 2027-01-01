"""Visibility checks for the dormant and the active CNKI puzzle on the same URL."""

import pytest

from thesis_research.paper_hunt import SearchClock
from zotero_research import agy_site as site
from zotero_research.agy_chrome import Connection, Unavailable

URL = "https://kns.cnki.net/kns8s/search"
SNAP = (
    'uid=1_1 RootWebArea "检索-中国知网"\nuid=1_2 textbox "请输入检索词"\n'
    'uid=1_3 StaticText "共找到 211 条结果"\n'
    'uid=1_4 StaticText "拖动下方拼图完成验证"\nuid=1_5 StaticText "安全验证"'
)


class View:
    def __init__(self, sequence):
        self.sequence = iter(sequence)
        self.events = []
        self.owned = {12: URL}
        self.verification_clock = SearchClock()
        self.url = URL
        self.probes = 0
        self.revealed = []

    def reveal_verification(self, tab, url):
        self.revealed.append((tab, url))

    def read(self, tab, url):
        assert (tab, url) == (12, URL)
        return SNAP

    def event(self, name, **kw):
        self.events.append(name)

    def check(self):
        pass

    def call(self, name, **kw):
        if name == "list_pages":
            return "12: " + self.url
        assert name == "wait_for" and kw["pageId"] == 12 and kw["visible"] is True
        if kw["text"] == ["拖动下方拼图"]:
            self.probes += 1
            if not next(self.sequence):
                raise Unavailable("chrome_text_not_visible")
        return SNAP


def test_dormant_widget_does_not_block_search():
    t = View([False])
    clean = site.verified_snapshot(t, 12, URL)
    assert "211 条结果" in clean and not site._GATE.search(clean)
    assert not t.events and t.probes == 1
    assert not t.revealed


def test_actual_puzzle_waits_until_hidden_even_if_template_survives(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    t = View([True, True, False])
    clean = site.verified_snapshot(t, 12, URL)
    assert "211 条结果" in clean and not site._GATE.search(clean)
    assert t.probes == 3 and not t.verification_clock.waiting
    assert t.revealed == [(12, URL)]
    assert t.events == ["AGY 等待用户验证", "AGY 结束等待验证"]


def test_existing_tab_never_interacts_with_challenge():
    t = View([True])
    t.owned.clear()
    with pytest.raises(Unavailable, match="site_verification"):
        site.verified_snapshot(t, 12, URL)
    assert not t.events


def test_keep_other_challenges_and_verification_routes():
    t = View([False])
    other = SNAP + '\nuid=1_6 "请完成人机验证"'
    assert site._GATE.search(site._visible_snapshot(t, 12, URL, other))
    for url in ("https://kns.cnki.net/verify/page", "https://www.webofscience.com/wos"):
        assert site._visible_snapshot(t, 12, url, SNAP) == SNAP
    assert t.probes == 1


def test_change_of_tab_or_unavailable_checker_does_not_clear_prompt():
    t = View([False])
    t.url = "https://example.org"
    with pytest.raises(Unavailable, match="page_changed"):
        site.verified_snapshot(t, 12, URL)
    t.call = lambda *args, **kw: (_ for _ in ()).throw(
        Unavailable("chrome_transport_unavailable")
    )
    with pytest.raises(Unavailable, match="chrome_transport_unavailable"):
        site.verified_snapshot(t, 12, URL)


@pytest.mark.parametrize(
    "error,code",
    [
        (
            "Timed out after waiting 650ms. Text matching is case-sensitive. DOM text ...",
            "chrome_text_not_visible",
        ),
        ("Permission denied", "chrome_action_unavailable"),
        ("Timeout waiting for browser", "chrome_action_unavailable"),
    ],
)
def test_only_native_visible_timeout_is_negative(error, code):
    class Process:
        def request(self, *args, **kw):
            return {"isError": True, "content": [{"type": "text", "text": error}]}

    c = Connection()
    c.process = Process()
    with pytest.raises(Unavailable, match=code):
        c._call("wait_for", visible=True)
    with pytest.raises(Unavailable, match="chrome_action_unavailable"):
        c._call("wait_for", visible=False)


# Shape observed on an idle search screen with the grid already populated.
# Chrome's own visible=True wait still matches this empty footer.
EMPTY = (
    'uid=1_0 RootWebArea "检索-中国知网"\n'
    'uid=1_13 textbox "若检索词含特殊符号" value="修辞结构理论"\n'
    'uid=1_14 "共找到 211 条结果"\n'
    'uid=1_193 "拖动下方拼图完成验证"\n'
    'uid=1_194 image "close" url="https://kns.cnki.net/assets/close.png"\n'
    'uid=1_195 "安全验证"\n'
    'uid=1_196 image "refresh" url="https://kns.cnki.net/assets/refresh.png"'
)


def test_idle_cnki_template_even_when_chrome_reports_visible():
    t = View([])
    t.read = lambda *args: EMPTY
    result = site.verified_snapshot(t, 12, URL)
    assert "211 条结果" in result and "拼图" not in result
    assert not t.probes and not t.events
    assert not t.revealed


@pytest.mark.parametrize(
    "other",
    [
        'uid=1_218 image "拼图" url="data:image/png;..."',
        'uid=1_219 slider "拖动滑块"',
        'uid=1_220 Iframe "安全验证"',
        'uid=1_221 dialog "点此验证"',
        'uid=1_222 "验证失败"',
    ],
)
def test_evidence_of_challenge_precedes_idle_template(other):
    t = View([True])
    data = EMPTY + "\n" + other
    assert site._GATE.search(site._visible_snapshot(t, 12, URL, data))
    assert t.probes == 1


def test_puzzle_image_between_controls_preserves_real_challenge():
    t = View([True])
    data = EMPTY.replace(
        "uid=1_195", 'uid=1_201 image "" url="data:image/png;..."\nuid=1_195'
    )
    assert site._GATE.search(site._visible_snapshot(t, 12, URL, data))


def test_without_working_search_controls_template_alone_is_inconclusive():
    assert not site._idle_search_widget(
        URL, EMPTY.replace("textbox", "textbox disabled")
    )
    assert not site._idle_search_widget("https://kns.cnki.net/verify/page", EMPTY)
    assert not site._idle_search_widget("https://example.org/kns8s/search", EMPTY)


def test_real_verification_returns_to_idle_footer(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    t = View([True])
    t.read = lambda *a: EMPTY + '\nuid=1_222 slider "验证"'
    base = t.call

    def call(name, **kw):
        if name == "wait_for" and "检索" in kw["text"]:
            return EMPTY
        return base(name, **kw)

    t.call = call
    assert "211 条结果" in site.verified_snapshot(t, 12, URL)
    assert t.events == ["AGY 等待用户验证", "AGY 结束等待验证"]


@pytest.mark.parametrize(
    "condition", ["live", "changed", "other", "original", "failed"]
)
def test_select_only_own_current_challenge_once(condition, monkeypatch):
    from zotero_research.agy_chrome import Tabs

    calls, shown = [], []

    class Service:
        def _call(self, method, **options):
            calls.append((method, options))
            if method == "select_page":
                assert options == {"pageId": 12, "bringToFront": True}
                if condition == "failed":
                    raise Unavailable("chrome_action_unavailable")
            else:
                assert method == "list_pages"
            return "12: " + (URL if condition != "changed" else "https://example.org")

    monkeypatch.setattr(
        "zotero_research.browser_verification._reveal",
        lambda *a: shown.append(a) or "shown",
    )
    t = Tabs(
        Service(),
        {12: URL} if condition == "original" else {},
        lambda: None,
        lambda *args, **kwargs: None,
    )
    t.owned[12] = URL if condition != "other" else "https://example.org"
    t.reveal_verification(12, URL)
    assert sum(k == "select_page" for k, _ in calls) == int(
        condition in ("live", "failed")
    )
    assert shown == ([("Chrome", "kns.cnki.net", True)] if condition == "live" else [])
