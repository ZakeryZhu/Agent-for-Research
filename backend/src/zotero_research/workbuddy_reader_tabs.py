"""Track the identity of a newly requested HTML reader separately from tab ownership."""

import re
import time
import unicodedata
from urllib.parse import urlsplit

from .workbuddy_search import _Node, _PRIVATE, node_key


_ACTION = re.compile(
    r"下载|导出|付费|下单|保存|收藏|分享|笔记|设置|download|export|share|https?://|"
    r"确认|点击|立即|授权|同意|允许|开通|续费|充值|账户|购买|推荐|打印|复制|转发|"
    r"申请|评分|付款|订购|提交|更新|编辑|跳转|关注|"
    r"\b(?:order|confirm|print|agree|accept|allow|install|open|sign in|sign up|join|buy|pay|send|submit)\b",
    re.I,
)


_VIEWPORT = re.compile(
    r"(?:回到|返回|滚动到|跳到|转到|跳至|回)(?:页面|文章|本文)?(顶部|页首|文首|底部|页尾|文末)"
    r"|(?:back|go|scroll|jump) to (?:the )?(top|bottom)"
    r"|向[上下](?:翻页|滚动)|[上下]翻一页|(?:page|scroll) (?:up|down)"
)


def _viewport_button(node):
    """Match an explicit scroll destination, including repeated icon captions."""
    attrs = node.attrs
    names = {attrs.get(k, "").strip().casefold() for k in ("aria-label", "title")} - {
        ""
    }
    if attrs.get("role") != "button" or len(names) != 1:
        return False
    name = names.pop()
    movement = _VIEWPORT.fullmatch(name)
    if not movement:
        return False
    caption = node.label.strip().casefold()
    if not caption or caption == name:
        return True
    # The native tree sometimes concatenates an icon's short text and the
    # accessible name. Both must describe the very same viewport movement.
    word = movement[1] or movement[2]
    return bool(word and caption in (word, word + name, word + " " + name))


def _panel_nodes(lines, repeated):
    """Match an accessible display toggle to a tab in this same reader view."""
    tabs, toggles, movements = {}, {}, set()
    for line in lines:
        if "role=" not in line or len(line) > 1024:
            continue
        node = _Node()
        try:
            node.feed(line.strip())
            node.close()
        except (AssertionError, ValueError):
            continue
        attrs = node.attrs
        key = node_key(attrs.get("node_id"))
        if (
            not key
            or key in repeated
            or node.invalid
            or node.tag not in {"span", "div", "button"}
            or set(attrs) - {"node_id", "role", "aria-label", "title", "type"}
            or attrs.get("type", "button") != "button"
            or (node.tag == "button" and "type" not in attrs)
        ):
            continue
        if _viewport_button(node):
            movements.add(key)
            continue
        labels = {
            x.strip()
            for x in (node.label, attrs.get("aria-label", ""), attrs.get("title", ""))
            if x.strip()
        }
        if len(labels) != 1:
            continue
        label = labels.pop()
        if len(label) > 120 or _PRIVATE.search(label) or _ACTION.search(label):
            continue
        if attrs.get("role") == "tab" and node.label.strip():
            tabs[key] = label.casefold()
        elif attrs.get("role") == "button":
            toggle = re.fullmatch(
                r"(?:收起|展开|关闭|显示|隐藏|(?:close|hide|show|expand|collapse)\s+)(.+)",
                label.casefold(),
            )
            if toggle:
                toggles[key] = toggle[1].strip()
    visible = set(tabs.values())
    return (
        movements
        | set(tabs)
        | {key for key, name in toggles.items() if name in visible}
    )


def _reading_nodes(snapshot, title):
    """Use the current accessibility tree, independent of heading text or numbering."""
    if not isinstance(snapshot, str) or len(snapshot) > 600000:
        return set()
    lines = snapshot.splitlines()
    ids = re.findall(r"\bnode_id=(\d+)\b", snapshot)
    unique, repeated = set(), set()
    for key in ids:
        if key in unique:
            repeated.add(key)
        unique.add(key)
    found = _panel_nodes(lines, repeated)
    for i, row in enumerate(lines):
        # The reader can expose the article as a single, plain block. Focusing
        # it before paging is distinct from clicking a link or a form control.
        body = re.fullmatch(
            r"<(div|p|article) node_id=(\d+)>([^<>]+)</\1>", row.strip()
        )
        if body and title and node_key(body[2]) and body[2] not in repeated:
            text = body[3].strip()
            if (
                len(text) > len(title) + 40
                and _title(text[:500]).startswith(title)
                and not _PRIVATE.search(text)
                and not _ACTION.search(text)
            ):
                found.add(body[2])
        if not i:
            continue
        parent = lines[i - 1]
        group = re.fullmatch(
            r'<div node_id=(\d+) role="treeitem">([^<>]{1,1200})</div>', parent.strip()
        )
        item = re.fullmatch(r"<p node_id=(\d+)>([^<>]{1,120})</p>", row.strip())
        if not group or not item or not group[2].startswith(item[2]):
            continue
        label = item[2].strip()
        if (
            not any(ch.isalpha() for ch in label)
            or _PRIVATE.search(label)
            or _ACTION.search(label)
        ):
            continue
        for key in (item[1], group[1]):
            if node_key(key) and key not in repeated:
                found.add(key)
    return found


def _title(text):
    if not isinstance(text, str) or len(text) > 500:
        return ""
    text = re.sub(
        r"^(?:HTML\s*(?:全文)?阅读|在线阅读)\s*[-‐–—:：]\s*", "", text, flags=re.I
    )
    text = re.sub(r"\s*-\s*中国知网\s*$", "", text)
    return "".join(
        c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum()
    )


def _readable(row, browser, title):
    if (
        not isinstance(row, dict)
        or row.get("browser_id") != browser
        or not isinstance(row.get("url"), str)
    ):
        return False
    if (
        type(row["browser_id"]) is not int
        or type(row.get("tab_id")) is not int
        or row["tab_id"] <= 0
    ):
        return False
    try:
        u = urlsplit(row["url"])
    except ValueError:
        return False
    label = row.get("title", "")
    return (
        u.scheme == "https"
        and u.netloc
        in {"kns.cnki.net", "kns8.cnki.net", "reader.cnki.net", "x.cnki.net"}
        and isinstance(label, str)
        and re.match(r"^(?:HTML\s*(?:全文)?阅读|在线阅读)\s*[-‐–—:：]", label, re.I)
        and len(title) >= 8
        and _title(label) == title
    )


class Readers:
    """Forget list metadata other than the one exact requested work."""

    def __init__(self):
        self.chrome = set()
        self.opening = {}
        self.offered = {}
        self.readonly = {}
        self.locations = {}
        self.listed = set()
        self.lookups = {}
        self.sections = {}
        self.snapshots = {}
        self.details = set()

    def browser_result(self, op, expected, result):
        """Remember only native Chrome connection IDs for this turn."""
        if op == "browsers_list":
            self.chrome.clear()
            rows = result if isinstance(result, list) else []
        else:
            if type(expected) is not int:
                return
            self.chrome.discard(expected)
            rows = [result]
        for row in rows:
            if not isinstance(row, dict):
                continue
            browser = row.get("browser_id")
            if (
                type(browser) is int
                and 0 < browser < 2**53
                and (op == "browsers_list" or browser == expected)
                and row.get("type") == "extension"
                and row.get("family") == "chrome"
            ):
                self.chrome.add(browser)

    def invalidate_view(self, pair):
        """A new viewport invalidates node IDs, not the grant for the paper."""
        self.sections.pop(pair, None)
        self.snapshots.pop(pair, None)

    def begin_view(self, pair):
        self.invalidate_view(pair)
        self.snapshots[pair] = token = object()
        return token

    def observed(self, pair, token, snapshot):
        if pair in self.readonly and self.snapshots.get(pair) is token:
            self.snapshots.pop(pair)
            nodes = _reading_nodes(snapshot, self.readonly[pair])
            self.sections[pair] = time.monotonic(), nodes

    def check_identity(self, pair, result):
        """Honor an in-document jump, but never reuse a grant for another paper."""
        if pair not in self.readonly:
            return
        url = result.get("url", self.locations[pair])
        if (
            result.get("claimed", True) is not True
            or result.get("state", "controlled") != "controlled"
            or not isinstance(url, str)
            or url.partition("#")[0] != self.locations[pair]
            or ("title" in result and _title(result["title"]) != self.readonly[pair])
        ):
            self.forget(pair)

    def is_reading_node(self, pair, args):
        entry = self.sections.get(pair)
        return bool(
            pair in self.readonly
            and entry
            and time.monotonic() - entry[0] <= 120
            and set(args) == {"browser_id", "tab_id", "node_id"}
            and node_key(args["node_id"]) in entry[1]
        )

    def requested(self, tab, state, history, data):
        key = node_key(data.get("node_id"))
        if (
            not state
            or key not in state.readers
            or not state.allows("dom_cua_click", {"node_id": key})
        ):
            return ""
        return _title(history.get(tab, {}).get(state.url, ""))

    def clicked(self, tab, title):
        self.details.discard(tab)
        self.opening[tab[0]] = (tab, title, time.monotonic())
        self.lookups[tab[0]] = 0
        self.offered.clear()

    def may_refresh(self, browser, owned):
        """Find the requested paper after an actual open, including login redirects."""
        current = self.opening.get(browser)
        return bool(
            current
            and current[0] in owned
            and len(current[1]) >= 8
            and time.monotonic() - current[2] <= 180
            and self.lookups.get(browser, 0) < 3
            and not any(key[0] == browser for key in self.offered)
        )

    def recovery(self, browser, owned):
        for pair in self.offered:
            if pair[0] == browser and self.can_claim(pair, owned):
                return (
                    f"The exact article reader is ready. Use tabs_claim with browser_id={browser}, "
                    f"tab_id={pair[1]}. Read this tab only."
                )
        if self.may_refresh(browser, owned):
            return (
                "The article may still be redirecting to the reader. Keep the detail tab open. "
                "Refresh user_open_tabs for this browser and match the complete HTML reader title. "
                "Never claim a login, search or unrelated tab."
            )
        return ""

    def listed_rows(self, browser, rows, owned):
        self.offered.clear()
        if browser not in self.opening or not isinstance(rows, list):
            return
        parent, title, when = self.opening[browser]
        if parent not in owned or time.monotonic() - when > 180:
            return
        self.lookups[browser] = self.lookups.get(browser, 0) + 1
        matches = [
            row
            for row in rows
            if _readable(row, browser, title)
            and row.get("state") == "observed"
            and row.get("claimed") is False
        ]
        if len(matches) == 1:
            child = (browser, matches[0]["tab_id"])
            if child not in owned:
                self.offered[child] = (parent, title, when)

    def can_claim(self, pair, owned):
        item = self.offered.get(pair)
        return bool(item and item[0] in owned and time.monotonic() - item[2] <= 180)

    def claimed(self, pair, result, owned):
        if not self.can_claim(pair, owned):
            return
        _, title, _ = self.offered.pop(pair)
        if (
            _readable(result, pair[0], title)
            and result["tab_id"] == pair[1]
            and result.get("state") == "controlled"
            and result.get("claimed") is True
        ):
            self.readonly[pair] = title
            self.locations[pair] = result["url"].partition("#")[0]
            self.opening.pop(pair[0], None)

    def forget(self, pair):
        self.details.discard(pair)
        self.invalidate_view(pair)
        self.readonly.pop(pair, None)
        self.locations.pop(pair, None)
        self.offered.pop(pair, None)
        event = self.opening.get(pair[0])
        if event and event[0] == pair:
            self.opening.pop(pair[0], None)
            self.lookups.pop(pair[0], None)
            self.offered.clear()
