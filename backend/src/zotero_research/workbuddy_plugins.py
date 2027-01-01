"""Use the desktop user's enabled plugin packages without importing credentials."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
import re

from .workbuddy_reads import public_page
from .workbuddy_search import Controls, node_key, observed_article
from .workbuddy_reader_tabs import Readers

BROWSER = "browser-use@workbuddy-browser-use"
PREFIX = "mcp__plugin_browser_use_browser__"
NAME = re.compile(r"[\w.-]{1,120}", re.ASCII)


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def desktop_plugins(home: Path) -> dict[str, Path]:
    """Never load a marketplace entry, project override or disabled package by discovery."""
    enabled = _read(home / "settings.json").get("enabledPlugins")
    plugins = home / "plugins"
    installed = _read(plugins / "installed_plugins.json").get("plugins")
    if not isinstance(enabled, dict) or not isinstance(installed, dict):
        return {}
    found = {}
    for key, active in enabled.items():
        name, _, market = key.partition("@")
        entries = installed.get(key)
        if active is not True or not isinstance(entries, list):
            continue
        if not all(NAME.fullmatch(x) and x not in (".", "..") for x in (name, market)):
            continue
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("scope") != "user":
                continue
            version = entry.get("version")
            if (
                not isinstance(version, str)
                or not NAME.fullmatch(version)
                or version in (".", "..")
            ):
                continue
            path = plugins / "cache" / market / name / version
            if str(path) != entry.get("installPath"):
                continue
            try:
                if path.resolve(strict=True) != home.resolve() / path.relative_to(home):
                    continue
                manifest = path / ".codebuddy-plugin" / "plugin.json"
                if manifest.resolve() != manifest:
                    continue
                if _read(manifest).get("name") != name:
                    continue
                if key == BROWSER and not _official_browser(path):
                    continue
            except (OSError, RuntimeError, ValueError):
                continue
            found[key] = path
            break
    return found


def _official_browser(path):
    config = _read(path / ".mcp.json").get("mcpServers")
    if not isinstance(config, dict) or set(config) != {"browser"}:
        return None
    entry = config["browser"]
    for binary in ("browser-mcp.exe", "browser-mcp"):
        exe = path / "bin" / binary
        if (
            entry
            == {"command": "$" + "{CODEBUDDY_PLUGIN_ROOT}/bin/" + binary, "args": []}
            and exe.is_file()
            and exe.resolve() == exe
            and (path / ".mcp.json").resolve() == path / ".mcp.json"
        ):
            return exe
    return None


def native_browser(packages, env):
    """Use the enabled package's own browser process and unmodified skill.

    Loading this package via --plugin-dir also registers its .mcp.json under
    plugin:browser-use:browser. The bundled skill calls the plain browser
    server. Register it once, leaving other plugins in the original list.
    """
    root = packages.get(BROWSER)
    if root is None or env.get("CODEBUDDY_BUILTIN_SKILLS_DIR"):
        return {}
    try:
        exe = _official_browser(root)
        skills = root / "skills"
        guide = skills / "workbuddy-browser-use" / "SKILL.md"
        if not exe or not guide.is_file() or guide.resolve() != guide:
            return {}
    except (OSError, RuntimeError):
        return {}
    env["CODEBUDDY_BUILTIN_SKILLS_DIR"] = str(skills)
    packages.pop(BROWSER)
    return {"browser": {"command": str(exe), "args": []}}


def configure(args, turn):
    # An index-only turn must never open a browser or activate user plugins.
    if turn.permissions.metadata_only:
        return
    if "--strict-mcp-config" in args:
        args.remove("--strict-mcp-config")
    packages = desktop_plugins(Path.home() / ".workbuddy")
    if packages:
        args.extend(["--plugin-dir", *(str(p) for p in packages.values())])
    if BROWSER in packages:
        turn.wb_browser = True


def browser_prompt(turn):
    if not getattr(turn, "wb_browser", False):
        return ""
    return (
        "For a requested signed-in site or external browser, use the official WorkBuddy "
        "browser extension via "
        + PREFIX
        + "* (ToolSearch if deferred). First call browsers_list, "
        "choose type extension matching the requested browser, then browser_info. Browser IDs "
        "are per session. Reuse this connection. Prefer a new controlled tab on the requested site. "
        "Only when an existing tab is requested or necessary, use user_open_tabs, claim only "
        "the matching tab. Inspect visible DOM first, then a screenshot if DOM is empty. "
        "Use the site's search results URL if known, keeping that same Chrome session. "
        "For CNKI subject searches use https://kns.cnki.net/kns8s/defaultresult/index?kw=<encoded-query>. "
        "On ordinary text pages try dom_cua_scroll(x=0,y=650) then dom_cua_get_visible_dom. "
        "On the article detail page scroll to HTML阅读, inspect the visible DOM, and CLICK that "
        "exact node with dom_cua_click. Never navigate directly to a reader gateway URL, as it "
        "requires a click from the article. Check tabs_list, then user_open_tabs only if needed. "
        "A new tab can briefly show a sign-in redirect before the title loads. If needed, "
        "refresh user_open_tabs after the redirect before switching papers. "
        "Claim only an HTML reader whose full title exactly matches the chosen article. "
        "Do not claim other tabs even if their subject is similar. If the reader did not open, "
        "try another entry on this record, or a different eligible paper when permitted. "
        "Do not close a borrowed tab. "
        "Do not purchase or order documents. "
        "For Web of Science start at the requested "
        "database search page, not its marketing site. "
        "For a form, inspect dom_cua_get_visible_dom on the controlled tab and use "
        "dom_cua_click on the visible search box node_id, dom_cua_type with just the "
        "search keywords on the same tab, then immediately "
        'dom_cua_keypress with keys ["Enter"] or the visible Search button. '
        "If a form fails, check the results or new tabs once and switch to the site's search URL. "
        "Do not retry the same screenshot or permission. Do not use arbitrary scripts, "
        "shortcut keys or coordinates to fill a search field. "
        "For ordinary article detail links prefer tab_goto within the same tab. "
        "After finding relevant records, open a promising full text before another search. "
        "Read each section through the conclusion. In an article reader with a table of "
        "contents, start with dom_cua_click on the first visible section title and "
        "tab_screenshot for the body. Use dom_cua_keypress with keys ['PageDown'] for "
        "long sections. Compare the text before and after paging. If the body stays still, "
        "refresh the DOM and use the next section title, or focus the plain article text "
        "block beginning with the exact paper title using dom_cua_click on its node_id, "
        "then page within the reader. Prefer this over clicking an opaque screen coordinate. "
        "Coordinate cua_scroll can stall for two minutes on a background "
        "reader. Prefer the outline and paging, with coordinate scrolling as a fallback. "
        "Check the body of each section, not just the list of headings. "
        "Prefer text to repeated screenshots. "
        "If the same control fails, change route instead of retrying the control. "
        "A hidden challenge string alone is not a CAPTCHA. Focus a visible challenge once and "
        "wait for the human. Never automate verification or logins. Keep original tabs intact. "
        "Before finishing close only the temporary tabs you created unless asked to keep them. "
        "Do not fall back to another browser connection, shell, or Zotero's browser bridge.\n"
    )


def _target(name, args):
    if name == "DeferExecuteTool" and set(args) == {"toolName", "params"}:
        name, args = args["toolName"], args["params"]
    if isinstance(name, str) and name.startswith(PREFIX) and isinstance(args, dict):
        return name[len(PREFIX) :], args
    return "", {}


def track_request(turn, req, reply):
    """Only a successful, authorized tabs_new can make a tab ours."""
    if not getattr(turn, "wb_browser_connected", False):
        return
    uid, args = req.get("tool_use_id"), req.get("input")
    if not isinstance(uid, str) or not isinstance(args, dict):
        return
    if reply.get("response", {}).get("response", {}).get("allowed") is not True:
        return
    op, data = _target(req.get("tool_name"), args)
    controls = vars(turn).setdefault("wb_controls", {})
    history = vars(turn).setdefault("wb_records", {})
    readers = vars(turn).setdefault("wb_readers", Readers())
    if op in {"browsers_list", "browser_info"}:
        turn.wb_pending[uid] = (op, data.get("browser_id"), readers)
    elif op == "tabs_new":
        turn.wb_pending[uid] = (op, data.get("browser_id"), data.get("url"))
    elif op == "user_open_tabs" and _positive(data.get("browser_id")):
        turn.wb_pending[uid] = (op, data["browser_id"], readers)
    elif op == "tabs_claim" and _ids(data):
        pair = (data["browser_id"], data["tab_id"])
        if readers.can_claim(pair, turn.wb_tabs):
            turn.wb_pending[uid] = (op, pair, readers)
    elif op == "tabs_finalize":
        turn.wb_tabs.clear()
        turn.wb_readers = Readers()
        history.clear()
        controls.clear()
        turn.wb_pending.clear()
    elif _ids(data):
        tab = (data["browser_id"], data["tab_id"])
        if tab in readers.readonly:
            if op == "dom_cua_get_visible_dom":
                turn.wb_pending[uid] = ("reader_dom", tab, readers.begin_view(tab))
            elif (
                op not in _VIEW_ONLY
                and op not in {"dom_cua_click", "cua_click"}
                and not _page_key(op, data)
            ):
                readers.forget(tab)
            else:
                # An approved click or page turn consumes the current nodes.
                # Only a change of document/ownership ends the reading grant.
                if op in {
                    "dom_cua_click",
                    "cua_click",
                    "dom_cua_keypress",
                    "dom_cua_scroll",
                    "cua_scroll",
                    "cua_move",
                }:
                    readers.invalidate_view(tab)
                turn.wb_pending[uid] = ("reader_view", tab, readers.readonly[tab])
            return
        if tab not in turn.wb_tabs:
            return
        state = controls.get(tab)
        if op == "tabs_close":
            turn.wb_tabs.discard(tab)
            readers.forget(tab)
            history.pop(tab, None)
            controls.pop(tab, None)
        elif op == "dom_cua_click" and (
            title := readers.requested(tab, state, history, data)
        ):
            controls[tab] = Controls(state.url)
            turn.wb_pending[uid] = ("reader_click", tab, title)
        elif (
            op == "dom_cua_click"
            and state
            and node_key(data.get("node_id")) in state.article_urls
        ):
            controls[tab] = Controls(state.url)
            turn.wb_pending[uid] = ("article_click", tab, readers)
        elif op == "dom_cua_get_visible_dom" and state:
            current = controls[tab] = Controls(state.url)
            turn.wb_pending[uid] = (op, tab, current)
        elif state and (
            op in {"dom_cua_set_form_value", "dom_cua_type"}
            or (op == "dom_cua_click" and node_key(data.get("node_id")) in state.fields)
        ):
            opts = {k: v for k, v in data.items() if k not in {"browser_id", "tab_id"}}
            if state.allows(op, opts):
                current = controls[tab] = replace(state, filled=False, focused=False)
                turn.wb_pending[uid] = (op, tab, current)
            else:
                controls.pop(tab, None)
        elif op == "tab_goto":
            controls.pop(tab, None)
            readers.details.discard(tab)
            link = data.get("url")
            # Consume a candidate only once until navigation is acknowledged.
            seen = (
                isinstance(link, str)
                and history.get(tab, {}).pop(link, None) is not None
            )
            if (
                seen
                or public_page(link, allow_root=True)
                or observed_article(link)
                or (state and state.allows(op, {"url": link}))
            ):
                turn.wb_pending[uid] = (op, tab, link)
        elif state and op not in {"tab_title", "tab_url", "tabs_get", "tab_screenshot"}:
            # Enter, search clicks and other input consume the previous DOM.
            controls[tab] = Controls(state.url)


def track_result(turn, message):
    if not turn.wb_pending or message.get("parent_tool_use_id"):
        return
    blocks = (message.get("message") or {}).get("content")
    if not isinstance(blocks, list):
        return
    for block in blocks:
        if not isinstance(block, dict) or block.get("type") != "tool_result":
            continue
        uid = block.get("tool_use_id")
        if not isinstance(uid, str) or uid not in turn.wb_pending:
            continue
        op, expected, evidence = turn.wb_pending.pop(uid)
        if block.get("is_error"):
            continue
        try:
            result = json.loads(block["content"][0]["text"])
            tab = result["result"]
            if result.get("ok") is not True:
                continue
            if op in {"browsers_list", "browser_info"}:
                evidence.browser_result(op, expected, tab)
                continue
            if op == "user_open_tabs" and isinstance(tab, list):
                evidence.listed.add(expected)
                evidence.listed_rows(expected, tab, turn.wb_tabs)
                continue
            if not isinstance(tab, dict):
                continue
            if op == "tabs_claim":
                evidence.claimed(expected, tab, turn.wb_tabs)
                continue
            if op in {"reader_dom", "reader_view"}:
                if _ids(tab) and (tab["browser_id"], tab["tab_id"]) == expected:
                    readers = turn.wb_readers
                    if (
                        op == "reader_view"
                        and readers.readonly.get(expected) != evidence
                    ):
                        continue
                    readers.check_identity(expected, tab)
                    if op == "reader_dom":
                        readers.observed(expected, evidence, tab.get("snapshot"))
                continue
            controls = vars(turn).setdefault("wb_controls", {})
            if op != "tabs_new":
                if (
                    expected not in turn.wb_tabs
                    or not _ids(tab)
                    or (tab["browser_id"], tab["tab_id"]) != expected
                ):
                    continue
                if op == "reader_click" and tab.get("applied") is True:
                    turn.wb_readers.clicked(expected, evidence)
                elif op == "article_click" and tab.get("applied") is True:
                    evidence.details.add(expected)
                elif op == "tab_goto":
                    url = tab.get("url", evidence)
                    if url == evidence or public_page(url, allow_root=True):
                        controls[expected] = Controls(url)
                        if (
                            url == evidence
                            and observed_article(url)
                            and tab.get("state") == "controlled"
                        ):
                            records = turn.wb_records.setdefault(expected, {})
                            records[url] = str(tab.get("title", ""))[:350]
                            if len(records) > 128:
                                records.pop(next(iter(records)))
                elif controls.get(expected) is evidence:
                    if op == "dom_cua_get_visible_dom":
                        evidence.observe(tab.get("snapshot"))
                        # Keep only exact, validated article URLs from this tab, never
                        # node IDs or form grants. Titles require a successful visit.
                        records = turn.wb_records.setdefault(expected, {})
                        for link in evidence.article_urls.values():
                            records.setdefault(link, "")
                            if len(records) > 128:
                                records.pop(next(iter(records)))
                    elif tab.get("applied", tab.get("success")) is True:
                        evidence.focused = op == "dom_cua_click"
                        evidence.filled = op in {
                            "dom_cua_type",
                            "dom_cua_set_form_value",
                        }
                continue
            if (
                _positive(expected)
                and _ids(tab)
                and tab["browser_id"] == expected
                and tab["state"] == "controlled"
            ):
                pair = (expected, tab["tab_id"])
                turn.wb_readers.forget(pair)
                turn.wb_tabs.add(pair)
                url = tab.get("url", evidence)
                if public_page(url, allow_root=True):
                    controls[pair] = Controls(url)
        except (TypeError, KeyError, ValueError, IndexError, RecursionError):
            continue


def _positive(value):
    return type(value) is int and 1 <= value < 2**53


def _ids(args):
    return _positive(args.get("browser_id")) and _positive(args.get("tab_id"))


def _screenshot(options):
    if not set(options) <= {"format", "clip", "quality"}:
        return False
    if options.get("format", "png") not in ("png", "jpeg", "webp"):
        return False
    if "quality" in options and not (
        _positive(options["quality"]) and options["quality"] <= 100
    ):
        return False
    if "clip" not in options:
        return True
    clip = options["clip"]
    return (
        isinstance(clip, dict)
        and set(clip) == {"x", "y", "width", "height"}
        and all(type(v) is int and 0 <= v <= 16384 for v in clip.values())
        and min(clip["width"], clip["height"]) > 0
    )


def reading_hint(turn, name, args):
    """An invalid reader navigation or mismatched tab cannot be fixed by granting more access."""
    op, data = _target(name, args)
    readers = getattr(turn, "wb_readers", None)
    owned = getattr(turn, "wb_tabs", ())
    if op == "user_open_tabs" and readers and _positive(data.get("browser_id")):
        browser = data["browser_id"]
        if browser not in readers.opening:
            for tab in readers.details & set(owned):
                if tab[0] == browser:
                    readers.details.discard(tab)
                    return (
                        "This is a search-result article link. First inspect the existing controlled "
                        "tab. If still on the results, call tab_goto on that same tab with the exact "
                        "article href already shown. No need to inspect or claim personal tabs."
                    )
        if (
            browser in readers.opening
            and browser in readers.listed
            and not readers.may_refresh(browser, owned)
        ):
            return readers.recovery(browser, owned) or (
                "No unique matching reader after checking the redirect. Stop listing personal tabs. "
                "On the current article check for an actual visible login or verification request. "
                "Otherwise use a different available article if permitted."
            )
    if not _ids(data):
        return ""
    pair = (data["browser_id"], data["tab_id"])
    current = getattr(turn, "wb_controls", {}).get(pair)
    if (
        op == "tab_goto"
        and current
        and set(data) == {"browser_id", "tab_id", "url"}
        and data["url"] in current.readers.values()
    ):
        return "The reader requires a click from the article. Use dom_cua_click on the visible HTML reading node on this page."
    if readers and pair[0] in readers.opening and pair[0] in readers.listed:
        parent, _, _ = readers.opening[pair[0]]
        if (op == "tabs_claim" and not readers.can_claim(pair, owned)) or (
            pair == parent
            and op in {"tab_goto", "dom_cua_click", "cua_click"}
            and readers.lookups.get(pair[0], 0) > 0
        ):
            hint = readers.recovery(pair[0], owned)
            if hint:
                return hint
    if (
        op == "tabs_claim"
        and readers
        and pair[0] in readers.opening
        and pair[0] in readers.listed
        and not readers.can_claim(pair, turn.wb_tabs)
    ):
        return (
            "The requested tab was not uniquely identified as the same article's reader. "
            "Do not claim other tabs. Check for a new matching reader, or try another eligible article."
        )
    return ""


_VIEW_ONLY = {
    "tabs_get",
    "tab_title",
    "tab_url",
    "dom_cua_get_visible_dom",
    "tab_screenshot",
    "dom_cua_scroll",
    "cua_scroll",
    "cua_move",
    "tab_focus",
}


def _page_key(op, data):
    keys = data.get("keys")
    if isinstance(keys, list) and len(keys) == 1:
        keys = keys[0]
    return (
        op == "dom_cua_keypress"
        and set(data) == {"browser_id", "tab_id", "keys"}
        and keys in ("PageDown", "PageUp", "Home", "End")
    )


def browser_read(name, args, owned=(), controls=None, history=None, readers=None):
    """Only structured inspection of tabs the official extension already controls."""
    op, args = _target(name, args)
    if op == "browsers_list":
        return not args
    if not _positive(args.get("browser_id")):
        return False
    if op in {"browser_info", "tabs_list", "tabs_selected"}:
        return set(args) == {"browser_id"}
    if op == "user_open_tabs" and readers and set(args) == {"browser_id"}:
        # Native WorkBuddy may look for an existing browser session first, or
        # look for a newly opened paper later. Listing never confers tab access.
        return args["browser_id"] in readers.chrome or readers.may_refresh(
            args["browser_id"], owned
        )
    if op == "tabs_new":
        if set(args) == {"browser_id"}:
            return True
        url = args.get("url")
        return (
            set(args) == {"browser_id", "url"}
            and isinstance(url, str)
            and public_page(url, allow_root=True)
            and len(url) <= 4096
        )
    if not _ids(args):
        return False
    pair = (args["browser_id"], args["tab_id"])
    if op == "tabs_claim" and readers and set(args) == {"browser_id", "tab_id"}:
        return readers.can_claim(pair, owned)
    if op == "dom_cua_click" and readers and readers.is_reading_node(pair, args):
        return True
    if readers and pair in readers.readonly and _page_key(op, args):
        return True
    if pair not in owned and not (
        readers and pair in readers.readonly and op in _VIEW_ONLY
    ):
        return False
    options = {k: v for k, v in args.items() if k not in {"browser_id", "tab_id"}}
    if op in {"dom_cua_scroll", "cua_scroll"}:
        # The native client validates the exact schema for each scroll tool.
        # Mixing coordinates and deltas is a tool error, not a new permission.
        axes = set(options) - {"node_id"}
        return (
            {"x", "y"} <= axes <= {"x", "y", "scroll_x", "scroll_y"}
            and all(type(options[k]) is int and abs(options[k]) <= 16384 for k in axes)
            and ("node_id" not in options or bool(node_key(options["node_id"])))
        )
    state = (controls or {}).get((args["browser_id"], args["tab_id"]))
    if state and state.allows(op, options):
        return True
    if op == "tab_screenshot":
        return _screenshot(options)
    if op == "tab_goto":
        previous = (history or {}).get((args["browser_id"], args["tab_id"]), {})
        return (
            set(options) == {"url"}
            and isinstance(options["url"], str)
            and (
                public_page(options["url"], allow_root=True)
                or options["url"] in previous
            )
        )
    if op == "cua_move":
        return set(options) == {"x", "y"} and all(
            type(v) is int and 0 <= v <= 16384 for v in options.values()
        )
    return not options and op in {
        "tabs_get",
        "tab_title",
        "tab_url",
        "dom_cua_get_visible_dom",
        "tab_focus",
        "tabs_close",
    }
