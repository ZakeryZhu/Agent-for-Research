"""Native client loading, delegated reads, duplicate connections and clean-up scope."""

import json
from pathlib import Path
from types import SimpleNamespace as NS
import threading

import pytest

from zotero_research import client_adapters, workbuddy_plugins as wp
from zotero_research.agy_reading import Reading, reading_permission
from zotero_research.client_native import Forward
from zotero_research.client_permissions import TurnPermissions
from zotero_research.workbuddy_research import request


def turn():
    asked = []
    return NS(
        permissions=TurnPermissions("full"),
        wb_browser=True,
        wb_browser_connected=True,
        mcp={"args": ["--task", "id", "mcp", "serve"]},
        ask=lambda prompt: asked.append(prompt) or {"option": "reject"},
        wb_tabs=set(),
        wb_pending={},
        asked=asked,
    )


def wb(t, name, args, **extra):
    payload = dict(toolName=wp.PREFIX + name, params=args)
    req = dict(
        subtype="can_use_tool",
        tool_name="DeferExecuteTool",
        input=payload,
        tool_use_id="current",
        **extra,
    )
    msg = dict(type="control_request", request=req, request_id="opaque")
    reply = request(msg, t, "session", Path("test"))
    wp.track_request(t, req, reply)
    return reply["response"]["response"]["allowed"]


def finish(t, uid="current", **changes):
    tab = dict(browser_id=1, tab_id=2, state="controlled", applied=True)
    tab.update(changes)
    text = json.dumps(dict(ok=True, result=tab))
    block = dict(type="tool_result", tool_use_id=uid, content=[dict(text=text)])
    wp.track_result(t, dict(message=dict(content=[block])))


def test_real_plugin_scope_and_index_only(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    root = tmp_path / ".workbuddy"
    plug = root / "plugins"
    loc = plug / "cache" / "workbuddy-browser-use" / "browser-use" / "1.2"
    (loc / ".codebuddy-plugin").mkdir(parents=True)
    (loc / ".codebuddy-plugin/plugin.json").write_text('{"name":"browser-use"}')
    (loc / "bin").mkdir()
    (loc / "bin/browser-mcp.exe").touch()
    cfg = {"command": "$" + "{CODEBUDDY_PLUGIN_ROOT}/bin/browser-mcp.exe", "args": []}
    (loc / ".mcp.json").write_text(json.dumps({"mcpServers": {"browser": cfg}}))
    entry = dict(scope="user", installPath=str(loc), version="1.2")
    settings = root / "settings.json"
    registry = plug / "installed_plugins.json"
    settings.write_text(json.dumps({"enabledPlugins": {wp.BROWSER: True}}))
    registry.write_text(json.dumps({"plugins": {wp.BROWSER: [entry]}}))
    t = turn()
    args = ["--strict-mcp-config"]
    t.permissions.metadata_only = True
    wp.configure(args, t)
    assert args == ["--strict-mcp-config"]
    t.permissions.metadata_only = False
    wp.configure(args, t)
    assert args == ["--plugin-dir", str(loc)]
    for field, val in [
        ("scope", "project"),
        ("installPath", str(tmp_path)),
        ("version", ".."),
    ]:
        registry.write_text(
            json.dumps({"plugins": {wp.BROWSER: [entry | {field: val}]}})
        )
        assert not wp.desktop_plugins(root)
    registry.write_text(json.dumps({"plugins": {wp.BROWSER: [entry]}}))
    settings.write_text(json.dumps({"enabledPlugins": {wp.BROWSER: False}}))
    assert not wp.desktop_plugins(root)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org/",
        "https://www.webofscience.com/wos/woscc/basic-search",
        "https://kns.cnki.net/kns8s/defaultresult/index",
        "https://academic.publisher.org/document/40",
    ],
)
def test_new_controlled_tab_has_read_grants_and_one_close(url):
    t = turn()
    tab = dict(browser_id=1, tab_id=2)
    assert wb(t, "tabs_new", {"browser_id": 1, "url": url})
    finish(t)
    for name in ("tab_focus", "tab_title", "tab_screenshot", "dom_cua_get_visible_dom"):
        assert wb(t, name, tab)
    assert wb(t, "cua_scroll", dict(tab, x=1, y=5, scroll_x=0, scroll_y=410))
    assert wb(t, "tabs_close", tab)
    assert not t.asked and not t.wb_tabs
    assert not wb(t, "tabs_close", tab)


@pytest.mark.parametrize(
    "url",
    [
        "https://host.org/delete/1",
        "https://localhost/private",
        "file:///private",
        "https://127.0.0.1/",
        "https://example.org/a?token=abc",
        "https://site.org/buy",
    ],
)
def test_sensitive_browser_actions_are_never_replayed(url):
    t = turn()
    assert not wb(t, "tabs_new", {"browser_id": 1, "url": url})
    finish(t)
    assert not t.wb_tabs


def test_no_claims_from_old_events_other_browsers_or_untrusted_hints():
    t = turn()
    assert wb(t, "tabs_new", {"browser_id": 1})
    finish(t, "old")
    finish(t, browser_id=2)
    assert not t.wb_tabs
    tab = dict(browser_id=1, tab_id=2)
    for op in ["tabs_close", "tabs_claim", "tab_screenshot", "user_open_tabs"]:
        assert not wb(t, op, tab)
    t.wb_tabs.add((1, 2))
    assert not wb(t, "tab_title", tab, requiresHumanApproval=True)
    assert not wb(t, "tab_title", dict(tab, command="bad"))
    assert not wb(t, "cua_click", dict(tab, x=2, y=3))
    assert not wb(t, "tab_title", dict(tab, browser_id=True))
    assert not wb(t, "tab_goto", dict(tab, url="https://site.org/checkout"))
    t.permissions.metadata_only = True
    assert not wb(t, "tab_title", tab)
    t.permissions = TurnPermissions("ask")
    assert not wb(t, "tab_title", tab)


@pytest.mark.parametrize("original", ["native", "managed"])
def test_one_browser_route_per_task(original):
    t = NS(cancelled=threading.Event())
    r = Reading(None, t, turn(), "wos", None, "查文献", lambda _: None)
    assert r.claim_browser(original) and r.claim_browser(original)
    assert not r.claim_browser("native" if original == "managed" else "managed")
    t.cancelled.set()
    assert not r.claim_browser(original)


def test_ordinary_command_uses_standard_review():
    params = {
        "toolCall": {
            "name": "run_command",
            "toolCallId": "abc",
            "rawInput": {"CommandLine": "arbitrary operation"},
        }
    }
    assert reading_permission(params, {}, turn()) is None


@pytest.mark.parametrize("native_mode", ["follow", "request-review", "turbo"])
def test_agy_research_keeps_default_customizations(monkeypatch, native_mode):
    t = turn()
    t.executable = "agy"
    t.cwd = Path(".")
    t.show_thread = True
    t.native_mode = native_mode
    t.permissions = Forward()
    t.mcp["env"] = {"ZRA_DIRECT": "1", "ZRA_OPENALEX": "1"}
    monkeypatch.setattr(client_adapters, "run_acp", lambda t, command: command)
    cmd = client_adapters.run_antigravity(t)
    expected = ["agy", "acp"]
    if native_mode == "turbo":
        expected.append("--dangerously-skip-permissions")
    assert cmd == expected


TAB = dict(browser_id=1, tab_id=2)
QUERY = dict(TAB, node_id="17", value="修辞结构理论")
ENTER = dict(TAB, keys=["Enter"])
CNKI_BOX = '<textarea node_id=17 name="txt_SearchText" placeholder="中文文献、外文文献" type="text" value="" disabled="false" readonly="false" required="false" />'


def scanned(markup=CNKI_BOX, **reply):
    t = turn()
    assert wb(t, "tabs_new", dict(browser_id=1, url="https://www.cnki.net/"))
    finish(t)
    assert wb(t, "dom_cua_get_visible_dom", TAB)
    finish(t, snapshot=markup, **reply)
    return t


@pytest.mark.parametrize(
    "markup",
    [
        CNKI_BOX,
        '<input node_id=17 role="searchbox" placeholder="Find an article" />',
        '<input node_id=17 name="q" type="search" />',
        '<input node_id=17 type="text" placeholder="Enter a query" />',
        '<input node_id=17 placeholder="检索词" />',
    ],
)
def test_browser_query_needs_visible_field_and_success_before_one_enter(markup):
    t = scanned(markup)
    assert wb(t, "dom_cua_set_form_value", QUERY)
    assert not wb(t, "dom_cua_keypress", ENTER)
    finish(t)
    assert wb(t, "dom_cua_keypress", ENTER)
    assert not wb(t, "dom_cua_keypress", ENTER)
    assert not wb(t, "dom_cua_set_form_value", QUERY)


@pytest.mark.parametrize(
    "attr",
    [
        'name="search" type="password"',
        'name="search" type="file"',
        'type="hidden" placeholder="Search"',
        'name="comment"',
        'type="email"',
        'placeholder="验证码" name="query"',
        'name="search" disabled="true"',
        'name="q" aria-hidden="true"',
        'role="textbox"',
        'name="search" oninput="submit()"',
        'type="search" autocomplete="current-password"',
        'name="search" name="password"',
    ],
)
def test_browser_reject_other_forms(attr):
    t = scanned(f"<input node_id=17 {attr} />")
    assert not wb(t, "dom_cua_set_form_value", QUERY)
    assert not wb(t, "dom_cua_keypress", ENTER)


@pytest.mark.parametrize(
    "change",
    [
        {"node_id": "15"},
        {"value": "one\ntwo"},
        {"value": "https://example.com/"},
        {"value": "test@example.org"},
        {"value": ""},
        {"value": "sk-0123456789abcdef"},
        {"value": "a" * 512},
        {"submit": True},
        {"tab_id": 9},
        {"browser_id": 5},
    ],
)
def test_mismatch_or_private_text_is_not_a_search(change):
    assert not wb(scanned(), "dom_cua_set_form_value", dict(QUERY, **change))


def test_search_proof_cannot_transfer_between_tabs_or_survive_expiration():
    assert not wb(scanned(tab_id=5), "dom_cua_set_form_value", QUERY)
    t = scanned()
    t.wb_controls[1, 2].observed -= 150
    assert not wb(t, "dom_cua_set_form_value", QUERY)
    assert not wb(scanned(CNKI_BOX + "\n" + CNKI_BOX), "dom_cua_set_form_value", QUERY)
    for mode in ("ask", "readonly"):
        t = scanned()
        t.permissions = TurnPermissions(mode)
        assert not wb(t, "dom_cua_set_form_value", QUERY)
    t = scanned()
    t.permissions.metadata_only = True
    assert not wb(t, "dom_cua_set_form_value", QUERY)


def test_search_button_and_article_link_not_coordinates_or_login():
    t = scanned(
        CNKI_BOX
        + "\n<button node_id=18>搜索</button>\n<button node_id=19>登录</button>"
    )
    assert wb(t, "dom_cua_set_form_value", QUERY)
    finish(t)
    assert not wb(t, "dom_cua_click", dict(TAB, node_id="19"))
    assert not wb(t, "dom_cua_keypress", dict(TAB, keys=["CTRL", "Enter"]))
    assert not wb(t, "cua_click", dict(TAB, x=28, y=10))
    assert wb(t, "dom_cua_click", dict(TAB, node_id="18"))
    assert not wb(t, "dom_cua_click", dict(TAB, node_id="18"))
    t = scanned(
        '<a node_id=17 href="/paper/42">A paper</a>\n<a node_id=18 href="/delete/1">PDF</a>'
    )
    assert not wb(t, "dom_cua_click", dict(TAB, node_id="18"))
    assert wb(t, "dom_cua_click", dict(TAB, node_id="17"))


@pytest.mark.parametrize("applied", [True, False, None])
def test_text_only_after_real_successful_search_box_click(applied):
    t = scanned()
    fill = dict(TAB, text="修辞结构理论")
    assert not wb(t, "dom_cua_type", fill)
    assert wb(t, "dom_cua_click", dict(TAB, node_id="17"))
    finish(t, applied=applied)
    assert not wb(t, "dom_cua_type", dict(fill, tab_id=33))
    assert not wb(t, "dom_cua_type", dict(fill, text="one\ntwo"))
    assert wb(t, "dom_cua_type", fill) is (applied is True)
    finish(t, applied=applied)
    assert not wb(t, "dom_cua_type", fill)
    assert wb(t, "dom_cua_keypress", ENTER) is (applied is True)
    assert not wb(t, "dom_cua_keypress", ENTER)


@pytest.mark.parametrize("host", ["kns.cnki.net", "journals.example.org"])
def test_follow_record_only_from_current_dom_of_owned_tab(host):
    url = "https://" + host + "/kcms2/article/abstract?v=" + "a" * 182 + "=="
    go = dict(TAB, url=url)
    assert not wb(scanned(), "tab_goto", go)
    html = f'<a node_id=21 href="{url}">Article title</a>'
    t = scanned(html)
    assert not wb(t, "tab_goto", dict(go, url=url.replace("aa", "bb")))
    assert not wb(t, "tab_goto", dict(go, tab_id=8))
    assert wb(t, "tab_goto", go)
    assert not wb(t, "tab_goto", go)
    assert wb(scanned(html), "dom_cua_click", dict(TAB, node_id="21"))


@pytest.mark.parametrize(
    "link",
    [
        "https://site.org/article?token=abc",
        "https://site.org/article?id=https%3A%2F%2Ftarget.org",
        "https://localhost/article?id=abc",
        "https://site.org/order?id=abc",
        "https://site.org/article?id=abc&action=pay",
        "https://site.org/article?v=abc&v=def",
        "javascript:void(0)",
    ],
)
def test_not_all_observed_links_are_safe(link):
    t = scanned(f'<a node_id=3 href="{link}">Full text</a>')
    assert not wb(t, "dom_cua_click", dict(TAB, node_id="3"))
    assert not wb(t, "tab_goto", dict(TAB, url=link))


@pytest.mark.parametrize(
    "label,ok",
    [
        ("HTML阅读", True),
        ("在线阅读", True),
        ("PDF下载", False),
        ("CAJ下载", False),
        ("购买", False),
        ("下载", False),
    ],
)
def test_same_browser_reader_requires_actual_article_and_exact_label(label, ok):
    parent = "https://kns.cnki.net/kcms2/article/abstract?v=" + "a" * 182 + "=="
    url = "https://bar.cnki.net/bar/download/order?id=" + "a" * 342 + "=="
    link = f'<a node_id=21 href="{url}">{label}</a>'
    t = scanned(f'<a node_id=3 href="{parent}">Paper</a>')
    assert not wb(scanned(link), "tab_goto", dict(TAB, url=url))
    assert wb(t, "tab_goto", dict(TAB, url=parent))
    finish(t, url=parent)
    assert wb(t, "dom_cua_get_visible_dom", TAB)
    finish(t, snapshot=link)
    assert not wb(t, "tab_goto", dict(TAB, url=url + "&pay=1"))
    assert not wb(t, "tab_goto", dict(TAB, url=url.replace("aa", "ab")))
    assert not wb(
        t, "tab_goto", dict(TAB, url=url.replace("bar.cnki.net", "fake.site"))
    )
    assert not wb(t, "tab_goto", dict(TAB, url=url))
    assert wb(t, "dom_cua_click", dict(TAB, node_id=21)) is ok


def test_back_to_verified_record_in_one_controlled_tab_only():
    url = "https://library.example.org/article/abstract?v=" + "a" * 182 + "=="
    t = scanned(f'<a node_id=52 href="{url}">A study</a>')
    assert wb(t, "tab_goto", dict(TAB, url=url))
    finish(t, url=url, title="A study")
    assert wb(t, "tab_goto", dict(TAB, url="https://library.example.org/error"))
    finish(t, url="https://library.example.org/error")
    assert not wb(t, "tab_goto", dict(TAB, url=url, tab_id=3))
    assert not wb(t, "tab_goto", dict(TAB, url=url + "a"))
    assert wb(t, "tab_goto", dict(TAB, url=url))
    finish(t, url=url)
    assert wb(t, "tabs_close", TAB)
    assert wb(t, "tabs_new", {"browser_id": 1, "url": "https://library.example.org/"})
    finish(t)
    assert not wb(t, "tab_goto", dict(TAB, url=url))


@pytest.mark.parametrize(
    "node,allowed",
    [
        (17, True),
        ("17", True),
        (True, False),
        (17.0, False),
        ("017", False),
        (["17"], False),
    ],
)
def test_only_real_decimal_node_ids_match(node, allowed):
    t = scanned()
    assert wb(t, "dom_cua_click", dict(TAB, node_id=node)) is allowed
    finish(t)
    assert wb(t, "dom_cua_type", dict(TAB, text="修辞结构理论")) is allowed


def viewer():
    parent = "https://kns.cnki.net/kcms2/article/abstract?v=" + "d" * 184
    t = scanned(f'<a node_id=4 href="{parent}">Article</a>')
    assert wb(t, "tab_goto", dict(TAB, url=parent))
    finish(t, url=parent, title="一篇论文在中文翻译中的应用 - 中国知网")
    assert wb(t, "dom_cua_get_visible_dom", TAB)
    url = "https://bar.cnki.net/bar/download/order?id=" + "x" * 344
    finish(t, snapshot=f'<a node_id=88 href="{url}">HTML阅读</a>')
    assert not wb(t, "tab_goto", dict(TAB, url=url))
    assert not t.asked
    assert wb(t, "dom_cua_click", dict(TAB, node_id=88))
    finish(t)
    assert wb(t, "user_open_tabs", dict(browser_id=1))
    assert not t.asked
    return t


PAGE = dict(
    browser_id=1,
    tab_id=91,
    url="https://kns.cnki.net",
    title="HTML阅读-一篇论文在中文翻译中的应用",
    state="observed",
    claimed=False,
)


@pytest.mark.parametrize(
    "changes",
    [
        {"browser_id": 4},
        {"title": "HTML阅读-另一篇论文在中文翻译中的应用"},
        {"url": "https://fake.site/"},
        {"url": "https://kns.cnki.net@fake.site/"},
        {"claimed": True},
        {"title": "一篇论文在中文翻译中的应用"},
    ],
)
def test_reader_rejects_unrelated_tabs(changes):
    t = viewer()
    t.wb_readers.listed_rows(1, [PAGE | changes], t.wb_tabs)
    assert not wb(t, "tabs_claim", dict(browser_id=1, tab_id=91))


def test_reader_requires_one_match_and_never_inherits_close_or_write():
    t = viewer()
    child = dict(browser_id=1, tab_id=91)
    t.wb_readers.listed_rows(1, [PAGE, dict(PAGE, tab_id=90)], t.wb_tabs)
    assert not wb(t, "tabs_claim", child)
    t.wb_readers.listed_rows(1, [PAGE], t.wb_tabs)
    assert wb(t, "tabs_claim", child)
    finish(t, **dict(PAGE, state="controlled", claimed=True))
    assert wb(t, "dom_cua_get_visible_dom", child)
    assert wb(t, "dom_cua_scroll", dict(child, x=0, y=120))
    assert not wb(t, "tabs_close", child)
    assert not wb(t, "tab_goto", dict(child, url="https://example.org/"))
    assert not wb(t, "dom_cua_click", dict(child, node_id=4))
    assert not wb(t, "tabs_claim", child)


def test_redirect_rechecks_after_open_and_never_claims_another_title():
    t = viewer()
    r = t.wb_readers
    interim = dict(PAGE, title="正在跳转", url="https://login.cnki.net/")
    r.listed_rows(1, [interim], t.wb_tabs)
    assert r.may_refresh(1, t.wb_tabs)
    r.listed.add(1)
    assert r.may_refresh(1, t.wb_tabs)
    assert not r.may_refresh(2, t.wb_tabs)
    asked = len(t.asked)
    assert not wb(t, "tabs_claim", dict(browser_id=1, tab_id=9))
    assert not wb(t, "dom_cua_click", dict(TAB, node_id=23))
    assert len(t.asked) == asked
    assert "user_open_tabs" in r.recovery(1, t.wb_tabs)
    assert wb(t, "user_open_tabs", dict(browser_id=1))
    r.listed_rows(1, [PAGE], t.wb_tabs)
    assert "tab_id=91" in r.recovery(1, t.wb_tabs)
    assert not r.may_refresh(1, t.wb_tabs)
    assert wb(t, "tabs_claim", dict(browser_id=1, tab_id=91))
    finish(t, **dict(PAGE, state="controlled", claimed=True))
    assert not r.recovery(1, t.wb_tabs)
    assert len(t.asked) == asked


def test_reader_redirect_limit_expires_and_parent_can_close():
    t = viewer()
    r = t.wb_readers
    r.listed.add(1)
    for _ in range(3):
        assert r.may_refresh(1, t.wb_tabs)
        r.listed_rows(1, [], t.wb_tabs)
    assert not r.may_refresh(1, t.wb_tabs)
    assert not r.recovery(1, t.wb_tabs)
    r.lookups[1] = 0
    parent, title, when = r.opening[1]
    r.opening[1] = (parent, title, when - 181)
    assert not r.may_refresh(1, t.wb_tabs)
    assert wb(t, "tabs_close", TAB)
    assert not r.opening


def test_native_scroll_does_not_require_a_failed_attempt_first():
    t = scanned()
    guidance = wp.browser_prompt(t)
    assert "PageDown" in guidance and "section title" in guidance
    args = dict(TAB, x=10, y=10, scroll_x=0, scroll_y=650)
    assert wb(t, "cua_scroll", args)
    assert not t.asked
    assert wb(t, "dom_cua_scroll", dict(TAB, x=0, y=650))
    assert wb(t, "cua_scroll", args)
    assert not wb(t, "cua_scroll", dict(args, tab_id=97))


def test_exhausted_first_record_can_use_second_record_but_not_an_invented_link():
    prefix = "https://library.example.org/article/abstract?v="
    first, second, not_seen = [prefix + c * 180 + "==" for c in "abc"]
    t = scanned(
        f'<a node_id=3 href="{first}">One</a>\n<a node_id=4 href="{second}">Two</a>'
    )
    assert wb(t, "tab_goto", dict(TAB, url=first))
    finish(t, url=first, title="First paper")
    assert not wb(t, "dom_cua_click", dict(TAB, node_id=4))
    assert not wb(t, "tab_goto", dict(TAB, url=not_seen))
    assert not wb(t, "tab_goto", dict(TAB, url=second, tab_id=8))
    assert wb(t, "tab_goto", dict(TAB, url=second))
    finish(t, url=second, title="Second paper")
    assert t.wb_records[(1, 2)][second] == "Second paper"
    assert wb(t, "tabs_close", TAB)
    assert not t.wb_records


def reading_tab():
    t = viewer()
    child = dict(browser_id=1, tab_id=91)
    t.wb_readers.listed_rows(1, [PAGE], t.wb_tabs)
    assert wb(t, "tabs_claim", child)
    finish(t, **dict(PAGE, state="controlled", claimed=True))
    return t, child


@pytest.mark.parametrize("node", ["21", 22])
def test_reader_contents_navigates_only_within_confirmed_article(node):
    t, child = reading_tab()
    body = '<div node_id=21 role="treeitem">四、研究结果四、研究结果</div>\n<p node_id=22>四、研究结果</p>'
    assert wb(t, "dom_cua_get_visible_dom", child)
    finish(t, **child, snapshot=body)
    count = len(t.asked)
    assert wb(t, "dom_cua_click", dict(child, node_id=node))
    finish(t, **child)
    assert not t.wb_readers.sections
    assert wb(t, "tab_screenshot", child)
    assert wb(t, "dom_cua_get_visible_dom", child)
    finish(t, **child, snapshot=body)
    assert len(t.asked) == count
    assert not wb(t, "tabs_close", child)
    assert not wb(t, "dom_cua_click", dict(child, node_id=28))
    assert not wb(t, "dom_cua_click", dict(child, node_id=node, action="click"))
    assert wb(t, "dom_cua_scroll", dict(child, x=0, y=700))
    assert not wb(t, "dom_cua_click", dict(child, node_id=node))


@pytest.mark.parametrize(
    "label",
    [
        "0引言",
        "1数据与篇章结构标注",
        "1.2句子对齐与篇章单元划分",
        "(1) 独立标注阶段：",
        "4. Discussion",
        "Results and limitations",
        "結論",
    ],
)
def test_reader_uses_visible_toc_structure_not_heading_language(label):
    t, child = reading_tab()
    body = (
        f'<div node_id=1 role="treeitem">{label}{label}</div>\n<p node_id=2>{label}</p>'
    )
    assert wb(t, "dom_cua_get_visible_dom", child)
    finish(t, **child, snapshot=body)
    count = len(t.asked)
    assert wb(t, "dom_cua_click", dict(child, node_id="2"))
    finish(t, **child)
    assert wb(t, "dom_cua_keypress", dict(child, keys=["PageDown"]))
    assert wb(t, "tab_screenshot", child)
    assert len(t.asked) == count
    assert not wb(t, "tabs_close", child)
    assert not wb(t, "tab_goto", dict(child, url="https://example.org/"))


@pytest.mark.parametrize(
    "label",
    [
        "1. 下载",
        "购买全文",
        "1. 在线支付",
        "1. export",
        "1. 复制到笔记",
        "二、登录",
        "结论 <a>",
    ],
)
def test_reader_rejects_non_section_requests(label):
    t, child = reading_tab()
    body = f'<div node_id=1 role="treeitem">{label}</div>\n<p node_id=2>{label}</p>'
    assert wb(t, "dom_cua_get_visible_dom", child)
    finish(t, **child, snapshot=body)
    assert not wb(t, "dom_cua_click", dict(child, node_id=2))
    assert not wb(t, "dom_cua_click", dict(child, node_id=1))


def test_reader_only_accepts_unmodified_paging_and_cannot_relist_after_redirect_limit():
    t, child = reading_tab()
    assert wb(t, "dom_cua_keypress", dict(child, keys=["PageDown"]))
    assert wb(t, "dom_cua_keypress", dict(child, keys="PageUp"))
    assert wb(t, "dom_cua_keypress", dict(child, keys=["Home"]))
    assert wb(t, "dom_cua_keypress", dict(child, keys="End"))
    assert not wb(t, "dom_cua_keypress", dict(child, keys=["Control", "Home"]))
    assert not wb(t, "dom_cua_keypress", dict(child, keys="End", modifiers="Alt"))
    assert not wb(t, "dom_cua_keypress", dict(child, keys=["Control", "PageDown"]))
    assert not wb(t, "dom_cua_keypress", dict(child, keys="Enter"))
    assert not wb(t, "dom_cua_keypress", dict(TAB, keys="PageDown"))
    assert not wb(
        t, "dom_cua_keypress", dict(child, keys=["PageDown"], modifiers="Alt")
    )
    assert not wb(t, "tabs_close", child)
    t = viewer()
    r = t.wb_readers
    r.listed.add(1)
    for _ in range(3):
        r.listed_rows(1, [], t.wb_tabs)
    count = len(t.asked)
    assert not wb(t, "user_open_tabs", {"browser_id": 1})
    assert len(t.asked) == count


def test_article_focus_and_page_turns_do_not_lose_the_paper_grant():
    t, child = reading_tab()
    count = len(t.asked)
    toc = '<div node_id=1 role="treeitem">0引言</div>\n<p node_id=2>0引言</p>'
    body = "一篇论文在中文翻译中的应用" + "研究方法及语料来源。" * 8
    for markup, node in [(toc, "2"), (f"<div node_id=56>{body}</div>", "56")]:
        assert wb(t, "dom_cua_get_visible_dom", child)
        finish(t, **child, snapshot=markup)
        assert wb(t, "dom_cua_click", dict(child, node_id=node))
        finish(t, **child)
        assert not t.wb_readers.sections
        for op, detail in [
            ("cua_move", dict(x=700, y=400)),
            ("dom_cua_scroll", dict(x=0, y=650)),
            ("cua_scroll", dict(x=700, y=400, scroll_x=0, scroll_y=500)),
        ]:
            assert wb(t, op, dict(child, **detail))
            finish(t, **child)
        for _ in range(5):
            assert wb(t, "dom_cua_keypress", dict(child, keys=["PageDown"]))
            finish(t, **child)
            assert wb(t, "tab_screenshot", dict(child, format="png"))
            finish(t, **child)
    assert len(t.asked) == count


@pytest.mark.parametrize(
    "op, details",
    [
        ("dom_cua_click", dict(node_id=999)),
        ("cua_click", dict(x=700, y=400)),
    ],
)
def test_one_authorized_click_does_not_require_confirming_every_subsequent_read(
    op, details
):
    t, child = reading_tab()
    asked = []
    t.ask = lambda p: asked.append(p) or {"option": "allow"}
    assert wb(t, op, dict(child, **details))
    finish(t, **child)
    assert wb(t, "tab_screenshot", child)
    assert wb(t, "dom_cua_get_visible_dom", child)
    assert wb(t, "dom_cua_keypress", dict(child, keys=["PageDown"]))
    assert len(asked) == 1
    assert wb(t, op, dict(child, **details))
    assert len(asked) == 2
    finish(t, **child, url="https://kns.cnki.net/other-article")
    t.ask = lambda p: {"option": "reject"}
    assert not wb(t, "tab_screenshot", child)


@pytest.mark.parametrize(
    "change",
    [
        dict(title="另一篇论文"),
        dict(url="https://kns.cnki.net/other-article"),
        dict(claimed=False),
        dict(state="observed"),
    ],
)
def test_read_permission_ends_with_the_document_or_claim(change):
    t, child = reading_tab()
    assert wb(t, "tabs_get", child)
    finish(t, **child, url=PAGE["url"] + "#section-2")
    assert wb(t, "tabs_get", child)
    finish(t, **child, **change)
    assert not wb(t, "tab_screenshot", child)


def test_stale_dom_cannot_restore_clicks_after_page_turn():
    t, child = reading_tab()
    assert wb(t, "dom_cua_get_visible_dom", child)
    t.wb_pending["older"] = t.wb_pending.pop("current")
    assert wb(t, "dom_cua_keypress", dict(child, keys=["PageDown"]))
    finish(t, **child)
    finish(
        t,
        "older",
        **child,
        snapshot=(
            '<div node_id=1 role="treeitem">引言引言</div>\n<p node_id=2>引言</p>'
        ),
    )
    assert not wb(t, "dom_cua_click", dict(child, node_id=2))
    assert wb(t, "tab_screenshot", child)


@pytest.mark.parametrize(
    "markup",
    [
        '<div node_id=56 role="button">{text}</div>',
        '<a node_id=56 href="/buy">{text}</a>',
        "<div node_id=56>{text}立即购买</div>",
        "<div node_id=56>其他论文{text}</div>",
        "<div node_id=56>{text}</div>\n<button node_id=56>确认</button>",
    ],
)
def test_body_focus_never_transfers_to_other_controls(markup):
    t, child = reading_tab()
    assert wb(t, "dom_cua_get_visible_dom", child)
    text = "一篇论文在中文翻译中的应用" + "研究方法及语料来源。" * 8
    finish(t, **child, snapshot=markup.format(text=text))
    assert not wb(t, "dom_cua_click", dict(child, node_id=56))
    assert wb(t, "tab_screenshot", child)


@pytest.mark.parametrize(
    "tab,toggle",
    [
        ("目录", "关闭目录"),
        ("图表", "收起图表"),
        ("References", "Hide References"),
        ("Outline", "Expand Outline"),
        ("附录", "展开附录"),
    ],
)
def test_visible_panel_and_its_toggle_remain_in_the_reading_session(tab, toggle):
    t, child = reading_tab()
    markup = (
        f'<span node_id=47 role="tab">{tab}</span>\n'
        f'<span node_id=49 aria-label="{toggle}" role="button" />'
    )
    for node in (47, "49"):
        assert wb(t, "dom_cua_get_visible_dom", child)
        finish(t, **child, snapshot=markup)
        assert wb(t, "dom_cua_click", dict(child, node_id=node))
        finish(t, **child)
        assert wb(t, "tab_screenshot", child)
        assert wb(t, "dom_cua_keypress", dict(child, keys=["PageDown"]))
    assert not t.asked


@pytest.mark.parametrize(
    "node",
    [
        '<span node_id=49 aria-label="关闭其他标签" role="button" />',
        '<span node_id=49 aria-label="关闭目录" role="button" hidden="true" />',
        '<button node_id=49 role="button">关闭目录</button>',
        '<span node_id=49 aria-label="关闭目录" role="button">确认购买</span>',
        '<a node_id=49 role="tab" href="/account">目录</a>',
        '<span node_id=49 role="tab">下载</span>',
        '<span node_id=49 role="tab">删除</span>',
        '<span node_id=49 role="button">收藏</span>',
        '<span node_id=49 role="button">打印</span>',
    ],
)
def test_reader_toggle_is_not_a_blanket_click_grant(node):
    t, child = reading_tab()
    assert wb(t, "dom_cua_get_visible_dom", child)
    finish(t, **child, snapshot='<span node_id=47 role="tab">目录</span>\n' + node)
    assert not wb(t, "dom_cua_click", dict(child, node_id=49))
    assert wb(t, "tab_screenshot", child)


def test_list_requires_full_live_reader_open_and_cannot_cross_browser_or_policy():
    t = scanned()
    assert not wb(t, "user_open_tabs", dict(browser_id=1))
    t = viewer()
    assert not wb(t, "user_open_tabs", dict(browser_id=2))
    assert not wb(t, "user_open_tabs", dict(browser_id=1, all=True))
    for mode in ("ask", "native", "auto"):
        t.permissions = TurnPermissions(mode)
        assert not wb(t, "user_open_tabs", dict(browser_id=1))
    t.permissions = TurnPermissions("full")
    t.permissions.refused = lambda prompt: True
    assert not wb(t, "user_open_tabs", dict(browser_id=1))
    t.permissions = TurnPermissions("full")
    t.permissions.metadata_only = True
    assert not wb(t, "user_open_tabs", dict(browser_id=1))


@pytest.mark.parametrize("order", ["browser_info", "browsers_list"])
def test_lookup_on_native_chrome_before_search_does_not_grant_tab_access(order):
    t = turn()
    chrome = dict(browser_id=1, family="chrome", type="extension")
    if order == "browser_info":
        assert wb(t, order, dict(browser_id=1))
        finish(t, **chrome)
    else:
        assert wb(t, order, {})
        data = [chrome, dict(chrome, browser_id=2, family="edge")]
        block = dict(
            type="tool_result",
            tool_use_id="current",
            content=[dict(text=json.dumps(dict(ok=True, result=data)))],
        )
        wp.track_result(t, dict(message=dict(content=[block])))
    assert wb(t, "user_open_tabs", dict(browser_id=1))
    assert not t.asked
    assert not wb(t, "user_open_tabs", dict(browser_id=2))
    assert not wb(t, "tabs_claim", TAB)
    assert not wb(t, "tab_screenshot", TAB)
    assert not wb(t, "tabs_close", TAB)
    assert not wb(t, "user_open_tabs", dict(browser_id=1), requiresHumanApproval=True)
    t.permissions = TurnPermissions("ask")
    assert not wb(t, "user_open_tabs", dict(browser_id=1))


def test_lookup_cannot_reuse_another_connection_or_failed_discovery():
    t = turn()
    assert wb(t, "browser_info", dict(browser_id=3))
    finish(t, browser_id=1, family="chrome", type="extension")
    assert not wb(t, "user_open_tabs", dict(browser_id=1))
    assert wb(t, "browser_info", dict(browser_id=1))
    finish(t, browser_id=1, family="chrome", type="extension")
    assert wb(t, "user_open_tabs", dict(browser_id=1))
    assert wb(t, "browser_info", dict(browser_id=1))
    finish(t, browser_id=1, family="edge", type="extension")
    assert not wb(t, "user_open_tabs", dict(browser_id=1))


@pytest.mark.parametrize(
    "name,caption",
    [
        ("返回顶部", "顶部返回顶部"),
        ("回到文章底部", "底部"),
        ("向上翻页", ""),
        ("向下滚动", "向下滚动"),
        ("Back to top", "Top Back to top"),
        ("Scroll to the bottom", "Bottom"),
        ("Page up", "Page up"),
    ],
)
def test_viewport_controls_only_move_the_existing_reader(name, caption):
    t, child = reading_tab()
    assert wb(t, "dom_cua_get_visible_dom", child)
    finish(
        t,
        **child,
        snapshot=(
            f'<div node_id=67 aria-label="{name}" role="button" title="{name}">{caption}</div>'
        ),
    )
    assert wb(t, "dom_cua_click", dict(child, node_id=67))
    finish(t, **child, applied=True)
    assert wb(t, "tab_screenshot", child)
    assert wb(t, "dom_cua_keypress", dict(child, keys=["PageDown"]))
    assert not t.asked
    assert not wb(t, "dom_cua_click", dict(child, node_id=67))


@pytest.mark.parametrize(
    "markup",
    [
        '<a node_id=67 aria-label="返回顶部" role="button" href="/next" />',
        '<div node_id=67 aria-label="返回顶部" role="button" title="返回底部" />',
        '<div node_id=67 aria-label="返回顶部" role="button">购买返回顶部</div>',
        '<div node_id=67 aria-label="返回顶部" role="button" hidden="true" />',
        '<div node_id=67 aria-label="回到主页" role="button" />',
        '<div node_id=67 aria-label="Back to top" role="button">Submit</div>',
        '<div node_id=67 aria-label="Page down" role="button" />\n<input node_id=67 />',
        '<button node_id=67 type="submit" role="button" aria-label="返回顶部" />',
    ],
)
def test_ambiguous_reader_controls_are_not_scroll_permissions(markup):
    t, child = reading_tab()
    assert wb(t, "dom_cua_get_visible_dom", child)
    finish(t, **child, snapshot=markup)
    assert not wb(t, "dom_cua_click", dict(child, node_id=67))


@pytest.mark.parametrize("op", ["cua_scroll", "dom_cua_scroll"])
def test_client_validates_scroll_coordinates_without_another_permission(op):
    t, child = reading_tab()
    data = dict(child, x=700, y=400, scroll_x=0, scroll_y=600)
    assert wb(t, op, data)
    wp.track_result(
        t,
        dict(
            message=dict(
                content=[dict(type="tool_result", tool_use_id="current", is_error=True)]
            )
        ),
    )
    assert wb(t, "dom_cua_scroll", dict(child, x=0, y=-650))
    assert wb(t, "tab_screenshot", child)
    assert not t.asked
    for change in [
        dict(command="no"),
        dict(tab_id=92),
        dict(x=True),
        dict(scroll_y="text"),
    ]:
        assert not wb(t, op, dict(data, **change))
    t.permissions = TurnPermissions("ask")
    assert not wb(t, op, data)
