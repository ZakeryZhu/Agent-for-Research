"""Lease the user's enabled AGY chrome_devtools MCP. No CDP port or browser extension."""

import atexit
import json
import math
import re
import secrets
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from .client_process import ClientError, JsonProcess


class Unavailable(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def configuration():
    # Never execute arbitrary commands discovered in a plugin, project or prompt.
    root = Path.home() / ".gemini"
    try:
        config = json.loads((root / "config/mcp_config.json").read_text("utf-8-sig"))
        item = config["mcpServers"]["chrome_devtools"]
        node = Path(item["command"])
        script = (
            root
            / "tools/chrome-devtools/node_modules/chrome-devtools-mcp/out/Default/gen/src/bin/chrome-devtools-mcp.js"
        )
        flags = item["args"][1:]
        protected = {
            "--no-javascript-evaluation",
            "--no-category-debugging",
            "--no-category-network",
            "--no-usage-statistics",
            "--no-performance-crux",
            "--autoConnect",
        }
        valid = (
            not item.get("disabled")
            and not item.get("env")
            and node.is_absolute()
            and node.name.lower() in {"node.exe", "node"}
            and node.is_file()
            and script.is_file()
            and Path(item["args"][0]).resolve() == script.resolve()
            and protected
            <= set(flags)
            <= protected
            | {
                "--no-category-performance",
                "--no-category-memory",
                "--no-category-emulation",
            }
            and len(set(flags)) == len(flags)
        )
        if valid:
            return (str(node), str(script), *flags)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
        pass
    raise Unavailable("agy_chrome_not_configured")


def start(config):
    p = JsonProcess(list(config), Path.home() / ".gemini", threading.Event())
    try:
        p.request(
            "initialize",
            dict(
                protocolVersion="2025-06-18",
                capabilities={},
                clientInfo=dict(name="Agent-for-Research-Antigravity", version="1"),
            ),
            timeout=8,
        )
        p.notify("notifications/initialized", {})
        return p
    except Exception:
        p.close()
        raise


def parse_pages(text):
    # Depending on load state the listing uses either URL or Title (URL).
    pages = {}
    for line in text.splitlines():
        row = re.fullmatch(r"(\d+): (.*)", line)
        if not row:
            continue
        value = row[2].removesuffix(" [selected]").strip()
        if value.endswith(")") and " (" in value:
            value = value.rsplit(" (", 1)[-1][:-1]
        # Account for Chrome starting with just an empty New Tab. It can
        # remain open while we create a separate background research tab.
        if re.fullmatch(
            r"(?:https?://|about:blank|chrome-error://|chrome://newtab/?$|chrome://new-tab-page/?$)\S*",
            value,
        ):
            pages[int(row[1])] = value
    return pages


def problem(url):
    parts = urlsplit(url)
    if parts.scheme == "chrome-error":
        return "site_load_error"
    if parts.hostname in {
        "access.clarivate.com",
        "login.proquest.com",
        "login.cnki.net",
    }:
        return "site_sign_in_required"
    if re.search(r"(?i)/(?:verify|captcha|challenge|auth-check)(?:/|$)", parts.path):
        return "site_verification"
    return ""


def same_article(before, after):
    """Some publisher pages append tracking data after the article renders."""
    if not before or not after or problem(after):
        return False
    a, b = urlsplit(before), urlsplit(after)
    if a.scheme != "https" or b.scheme != "https" or a.netloc != b.netloc:
        return False
    path = a.path.rstrip("/")
    if path != b.path.rstrip("/"):
        return False
    # Query-based records and search pages never qualify. Match only a
    # persistent record number or DOI in the path of an already owned page.
    if not re.fullmatch(
        r"/(?:wos/[\w-]+/full-record/WOS:\d+|(?:article|doi(?:/full)?)/10\.\d{4,9}/[\w.()-]+)",
        path,
        re.I,
    ):
        return False
    from urllib.parse import parse_qsl

    def identity(query):
        return [
            (k, v)
            for k, v in parse_qsl(query, keep_blank_values=True)
            if not k.lower().startswith("utm_") and k.lower() not in {"referrer", "ref"}
        ]

    return identity(a.query) == identity(b.query)


USER_GATES = {"site_verification", "site_sign_in_required"}
VERIFY_LOST = "site_verification_interrupted"


def wait_for_user(tabs, tab, current, allow, *, challenge=None, inspect_snapshot=None):
    """Wait on an owned tab. Never enter text, click, or accept permissions."""
    clock = getattr(tabs, "verification_clock", None)
    if not clock or tab not in tabs.owned:
        raise Unavailable(problem(current) or "site_verification")
    with clock.verification():
        # One focus attempt per real handoff. Reuse this lease, never attach
        # again or take focus back while the person is completing a challenge.
        tabs.reveal_verification(tab, current)
        tabs.event("AGY 等待用户验证", reason=problem(current) or "site_verification")
        try:
            while True:
                tabs.check()
                time.sleep(1)
                url = parse_pages(tabs.call("list_pages")).get(tab)
                if not url:
                    raise Unavailable(VERIFY_LOST)
                if problem(url) in USER_GATES:
                    continue
                if not allow(url):
                    raise Unavailable(VERIFY_LOST)
                if challenge is None:
                    return url
                # A challenge may replace the body without changing the URL.
                # AGY disables debugging. Use only its passive navigation tool.
                try:
                    snap = tabs.call(
                        "wait_for",
                        pageId=tab,
                        timeout=1800,
                        visible=True,
                        text=[
                            "检索",
                            "搜索",
                            "摘要",
                            "全文",
                            "参考文献",
                            "PDF",
                            "Abstract",
                            "Introduction",
                            "References",
                            "Search",
                            "Results",
                            "Documents",
                        ],
                    )
                except Unavailable as exc:
                    if exc.code in {
                        "chrome_action_unavailable",
                        "chrome_text_not_visible",
                    }:
                        continue
                    raise
                if parse_pages(tabs.call("list_pages")).get(tab) != url:
                    continue
                if "RootWebArea" in snap and inspect_snapshot is not None:
                    snap = inspect_snapshot(tabs, tab, url, snap)
                if "RootWebArea" in snap and not challenge.search(snap):
                    return snap
        except Unavailable as exc:
            raise Unavailable(VERIFY_LOST) from exc
        finally:
            tabs.event("AGY 结束等待验证")


class Connection:
    def __init__(self, config=configuration, launch=start, idle=600):
        self.config = config
        self.launch = launch
        self.idle = idle
        self.lock = threading.RLock()
        self.process = None
        self.signature = None
        self.cooldown = 0.0
        self.last_failure = None
        self.timer = None
        self.opens = 0

    def _drop(self):
        if self.timer:
            self.timer.cancel()
        self.timer = None
        p, self.process = self.process, None
        if p:
            p.close()

    def close(self):
        with self.lock:
            self._drop()

    def _expire(self, p, stamp):
        with self.lock:
            if self.process is p and self.timer is stamp:
                self._drop()

    def _call(self, name, rpc_timeout=9, **args):
        if self.process is None:
            raise Unavailable("chrome_transport_unavailable")
        try:
            data = self.process.request(
                "tools/call", {"name": name, "arguments": args}, timeout=rpc_timeout
            )
        except (ClientError, OSError) as e:
            raise Unavailable("chrome_transport_unavailable") from e
        text = "\n".join(
            x.get("text", "")
            for x in data.get("content", [])
            if x.get("type") == "text"
        )
        if data.get("isError"):
            if name == "list_pages":
                # Only classify explicit responses. Never log page lists or
                # native error text, which can include the user's other tabs.
                if re.search(
                    r"permission denied|user (?:denied|rejected)|access denied",
                    text,
                    re.I,
                ):
                    raise Unavailable("chrome_permission_unavailable")
                if re.search(r"timed?\s*out|timeout", text, re.I):
                    raise Unavailable("chrome_connection_timeout")
            # Only the native visible-text wait's own timeout is a negative
            # visibility result. A failed RPC or permission check is not.
            if (
                name == "wait_for"
                and args.get("visible") is True
                and "Text matching is case-sensitive" in text
                and re.search(r"timed?\s*out|timeout|exceeded", text, re.I)
            ):
                raise Unavailable("chrome_text_not_visible")
            raise Unavailable("chrome_action_unavailable")
        return text

    @contextmanager
    def lease(self, check, event):
        if not self.lock.acquire(timeout=2):
            raise Unavailable("chrome_busy")
        try:
            check()
            if self.timer:
                self.timer.cancel()
            self.timer = None
            try:
                config = self.config()
            except Unavailable:
                self._drop()
                raise
            if self.process and self.signature != config:
                self._drop()
            remaining = self.cooldown - time.monotonic()
            if remaining > 0:
                event(
                    "AGY Chrome 等待重连",
                    previous=self.last_failure,
                    seconds=math.ceil(remaining),
                )
                raise Unavailable("chrome_connection_cooldown")
            reused = bool(self.process)
            if not reused:
                event("AGY Chrome 正在连接")
            stage = "start"
            started = time.monotonic()
            # Chrome can ask for human approval on the very first connection.
            # Keep one outstanding call while the existing research job polls.
            wait = 17 if reused else 60
            try:
                if not self.process:
                    self.signature = config
                    self.process = self.launch(config)
                    self.opens += 1
                stage = "list_pages"
                listing = time.monotonic()
                original = parse_pages(self._call("list_pages", rpc_timeout=wait))
                if not original:
                    raise Unavailable("chrome_no_session")
            except (ClientError, OSError, Unavailable) as e:
                now = time.monotonic()
                reason = (
                    e.code
                    if isinstance(e, Unavailable)
                    else "chrome_transport_unavailable"
                )
                if reason == "chrome_transport_unavailable" and (
                    isinstance(e, TimeoutError)
                    or isinstance(e.__cause__, TimeoutError)
                    or (stage == "list_pages" and now - listing >= wait)
                ):
                    reason = "chrome_connection_timeout"
                if reason == "chrome_action_unavailable":
                    reason = "chrome_connection_failed"
                self.last_failure = reason
                self.cooldown = now + self.idle
                self._drop()
                event(
                    "AGY Chrome 连接失败",
                    reason=reason,
                    stage=stage,
                    elapsed_ms=round((now - started) * 1000),
                )
                raise Unavailable(reason) from e
            self.last_failure = None
            check()
            event("AGY Chrome 连接", reused=reused)
            yield Tabs(self, original, check, event)
        finally:
            if self.process:
                p = self.process
                alarm = threading.Timer(self.idle, lambda: self._expire(p, alarm))
                alarm.daemon = True
                self.timer = alarm
                alarm.start()
            self.lock.release()


class TaskPage:
    """One temporary page per reading task, across short connection leases."""

    def __init__(self, event):
        self.event = event
        self.parked = None
        self.started = False
        self.closed = False
        self.failure = None

    def bind(self, tabs):
        if self.closed:
            raise Unavailable("page_changed")
        if self.parked:
            conn, process, tab, expected = self.parked
            if (
                tabs.connection is not conn
                or conn.process is not process
                or tabs.original.get(tab) != expected
            ):
                self.parked = None
                self.event("AGY 临时页面", state="changed")
                raise Unavailable("page_changed")
            # Never include our own parked page among the user's open papers.
            del tabs.original[tab]
        elif self.started:
            raise Unavailable(self.failure or "page_changed")
        tabs.task_page = self

    def take(self, tabs):
        if self.closed or (self.started and not self.parked):
            raise Unavailable(self.failure or "page_changed")
        self.started = True
        if not self.parked:
            return None
        conn, process, tab, expected = self.parked
        if (
            conn is not tabs.connection
            or conn.process is not process
            or tab in tabs.original
            or parse_pages(tabs.call("list_pages")).get(tab) != expected
        ):
            self.parked = None
            self.event("AGY 临时页面", state="changed")
            raise Unavailable("page_changed")
        self.parked = None
        self.event("AGY 临时页面", state="reused")
        return tab, expected

    def park(self, tabs, tab):
        conn = tabs.connection
        self.parked = (conn, conn.process, tab, tabs.owned.pop(tab))
        if self.closed:
            self.close()

    def close(self):
        # Never start a new connection to clean up. If a navigation is still
        # in progress its finally block will see closed and release the page.
        self.closed = True
        parked = self.parked
        if not parked:
            return
        conn = parked[0]
        with conn.lock:
            if not self.parked:
                return
            _, process, tab, expected = self.parked
            self.parked = None
            if conn.process is not process:
                self.event("AGY 临时页面", state="unconfirmed")
                return
            tabs = Tabs(conn, {}, lambda: None, self.event)
            tabs.owned[tab] = expected
            tabs.release(tab, None, expected)


class Tabs:
    verification_clock: object

    def __init__(self, connection, original, check, event):
        self.connection = connection
        self.original = original
        self.check = check
        self.event = event
        self.owned = {}
        self.task_page = None

    def call(self, name, **args):
        self.check()
        return self.connection._call(name, **args)

    def reveal_verification(self, tab, current):
        if tab in self.original or self.owned.get(tab) != current:
            return
        try:
            if parse_pages(self.call("list_pages")).get(tab) != current:
                return
            selected = self.call("select_page", pageId=tab, bringToFront=True)
        except Unavailable:
            self.event("AGY 验证页前台请求", state="manual")
            return
        if parse_pages(selected).get(tab) != current:
            return
        # Some Windows sessions activate the tab but leave Chrome minimized.
        # Use the existing guarded restore only when a single window matches.
        from .browser_verification import _reveal

        try:
            state = _reveal("Chrome", urlsplit(current).hostname or "", True)
        except (OSError, ValueError, AttributeError):
            state = "manual"
        self.event("AGY 验证页前台请求", state=state)

    def read(self, tab, expected):
        # AGY's non-debugging profile supplies snapshots alongside input calls.
        # The modifier alone enters no text and requires no foreground switch.
        def confirm():
            current = parse_pages(self.call("list_pages")).get(tab)
            if current == expected and (
                tab not in self.owned or self.owned[tab] == expected
            ):
                return
            if (
                tab not in self.original
                and tab in self.owned
                and same_article(expected, current)
                and same_article(self.owned[tab], current)
            ):
                self.owned[tab] = current
                return
            raise Unavailable("page_changed")

        confirm()
        text = self.call("press_key", pageId=tab, key="Shift", includeSnapshot=True)
        if not text or "RootWebArea" not in text:
            raise Unavailable("empty_snapshot")
        confirm()
        return text

    @contextmanager
    def background(self, target, allow):
        if not allow(target):
            raise Unavailable("unsupported_paper_url")
        page = self.task_page
        previous = page.take(self) if page else None
        marker = None if previous else "about:blank#afr-" + secrets.token_hex(16)
        tab, expected = previous or (None, marker)
        navigating = False
        keep = False
        try:
            if tab is None:
                listing = parse_pages(
                    self.call("new_page", url=marker, background=True)
                )
                owned = [
                    n
                    for n, url in listing.items()
                    if n not in self.original and url == marker
                ]
                if len(owned) != 1:
                    raise Unavailable("unconfirmed_tab")
                tab = owned[0]
                self.event("AGY 临时页面", state="created")
            self.owned[tab] = expected
            navigating = True
            self.call(
                "navigate_page",
                pageId=tab,
                type="url",
                url=target,
                timeout=4500,
                rpc_timeout=14,
            )
            actual = parse_pages(self.connection._call("list_pages")).get(tab, "")
            if problem(actual) in USER_GATES and getattr(
                self, "verification_clock", None
            ):
                self.owned[tab] = actual
                actual = wait_for_user(self, tab, actual, allow)
            if problem(actual):
                self.owned[tab] = actual
                raise Unavailable(problem(actual))
            if not allow(actual):
                raise Unavailable("unexpected_redirect")
            expected = actual
            self.owned[tab] = expected
            navigating = False
            self.check()
            yield tab, expected
            keep = True
        except Unavailable as exc:
            # A failed article request is different from losing our tab.
            # Only park a page that is still at a URL we can account for.
            if page:
                if tab is not None and exc.code in {
                    "empty_snapshot",
                    "chrome_action_unavailable",
                    "site_load_error",
                    "unexpected_redirect",
                }:
                    try:
                        current = parse_pages(
                            self.connection._call("list_pages", rpc_timeout=4)
                        ).get(tab)
                    except Unavailable:
                        current = None
                    keep = bool(
                        current
                        and (
                            current == self.owned.get(tab)
                            or (navigating and current == target)
                        )
                        and problem(current) not in USER_GATES
                    )
                    if keep:
                        self.owned[tab] = current
                if not keep:
                    page.failure = exc.code
                self.event(
                    "AGY 临时页读取未完成",
                    reason=exc.code,
                    step="open"
                    if tab is None
                    else "navigate"
                    if navigating
                    else "read",
                    reusable=keep,
                )
            raise
        finally:
            if page and keep and tab in self.owned:
                page.park(self, tab)
            else:
                self.release(tab, marker, expected, target if navigating else None)

    def release(self, tab, marker, expected, target=None):
        # Cancellation must not prevent cleanup. A new URL at the same tab ID
        # is not enough evidence to close it, even on the same journal's site.
        try:
            try:
                latest = parse_pages(self.connection._call("list_pages", rpc_timeout=4))
            except Unavailable:
                latest = parse_pages(self.connection._call("list_pages", rpc_timeout=4))
            if tab is None and marker:
                matches = [
                    n
                    for n, u in latest.items()
                    if u == marker and n not in self.original
                ]
                tab = matches[0] if len(matches) == 1 else None
            if tab is None or tab in self.original:
                return
            current = latest.get(tab)
            if current is None:
                state = "gone"
            elif current == self.owned.get(tab, expected) or current == target:
                state = "retained"
                for _ in range(2):
                    try:
                        self.connection._call("close_page", pageId=tab, rpc_timeout=4)
                    except Unavailable:
                        pass
                    latest = parse_pages(
                        self.connection._call("list_pages", rpc_timeout=4)
                    )
                    if tab not in latest:
                        state = "closed"
                        break
                    if latest[tab] != current:
                        state = "changed"
                        break
            else:
                state = "changed"
            self.event("AGY 临时页面", state=state)
            self.owned.pop(tab, None)
        except Unavailable:
            self.event("AGY 临时页面", state="unconfirmed")


chrome = Connection()
atexit.register(chrome.close)
