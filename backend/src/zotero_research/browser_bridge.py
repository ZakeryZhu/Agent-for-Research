"""Authorized browsers, connected through an authenticated native host.

No cookies, passwords, arbitrary scripts or arbitrary filesystem paths cross this
protocol. A task leases one tab; changing the UI selection cannot retarget it.
"""

import copy
import json
import threading
import time
from uuid import uuid4
from urllib.parse import urlsplit, urlunsplit


COMMAND_TIMEOUT_SECONDS = 90
# Longer than the native host's 30-second request budget. Explicit disconnect
# still revokes the session immediately; no task can adopt a replacement ID.
SESSION_TTL_SECONDS = 45


def safe_url(value):
    if not isinstance(value, str) or len(value) > 8192:
        raise ValueError("网页地址无效")
    url = urlsplit(value)
    if url.scheme != "https" or not url.hostname or url.username or url.password:
        raise ValueError("浏览器研究仅接受 HTTPS 文献网页")
    from thesis_research.tinyfish import _public_link

    if not _public_link(value):
        raise ValueError("不能打开本地或内部服务地址")
    # Browsers serialize a bare HTTPS origin with a trailing slash. Normalize
    # that equivalent spelling before validating a newly created tab.
    return urlunsplit((url.scheme, url.netloc, url.path or "/", url.query, ""))


class BrowserBridge:
    def __init__(self, preferences_path=None):
        self.lock = threading.RLock()
        self.sessions = {}
        self.pending = {}
        # Sent tab commands remain here after their caller stops waiting. Only
        # the browser's terminal reply proves that the tab can be used again.
        self.running = {}
        self.leases = {}
        self.controls = []
        self.preferences_path = preferences_path
        self.enabled = {"Chrome": True, "Edge": True}
        if preferences_path and preferences_path.exists():
            try:
                saved = json.loads(preferences_path.read_text("utf-8"))
                if not isinstance(saved, dict):
                    raise ValueError("Invalid browser preferences")
                for browser in self.enabled:
                    if browser in saved:
                        if type(saved[browser]) is not bool:
                            raise ValueError("Invalid browser preference")
                        self.enabled[browser] = saved[browser]
            except (ValueError, OSError):
                # A damaged permission file must not silently re-enable access.
                self.enabled = {"Chrome": False, "Edge": False}

    def set_enabled(self, payload):
        if (
            not isinstance(payload, dict)
            or not isinstance(payload.get("browser"), str)
            or payload.get("browser") not in {"Chrome", "Edge"}
            or type(payload.get("enabled")) is not bool
        ):
            raise ValueError("浏览器开关参数无效")
        browser = payload["browser"]
        with self.lock:
            updated = self.enabled | {browser: payload["enabled"]}
            if self.preferences_path:
                from .paths import atomic_json

                atomic_json(self.preferences_path, updated)
            self.enabled = updated
            if not updated[browser]:
                for item in self.pending.values():
                    session = self.sessions.get(item["session"])
                    if not session or session["browser"] != browser:
                        continue
                    if item["sent"] and not item["event"].is_set():
                        self.controls.append(
                            {
                                "session": item["session"],
                                "command": {
                                    "action": "cancel",
                                    "target": item["command"]["id"],
                                },
                            }
                        )
                    item["result"] = {"error": "此浏览器的 Agent 访问已关闭。"}
                    item["event"].set()
            return self.public()

    def _authorized_session(self, sid):
        session = self._session(sid)
        if not self.enabled[session["browser"]]:
            raise ValueError("此浏览器的 Agent 访问已关闭。")
        return session

    def register(self, payload):
        if payload.get("browser") not in {"Chrome", "Edge"}:
            raise ValueError("不支持的浏览器")
        sid = uuid4().hex
        with self.lock:
            self.sessions[sid] = {
                "id": sid,
                "browser": payload["browser"],
                "name": str(payload.get("name") or payload["browser"])[:80],
                "tabs": [],
                "seen": time.monotonic(),
            }
            self.update(sid, payload)
        return {"session_id": sid}

    def _session(self, sid):
        session = self.sessions.get(sid)
        if not session or time.monotonic() - session["seen"] >= SESSION_TTL_SECONDS:
            raise ValueError("浏览器连接已断开，请重新连接原浏览器")
        return session

    def update(self, sid, payload):
        tabs = payload.get("tabs", [])
        if not isinstance(tabs, list) or len(tabs) > 500:
            raise ValueError("浏览器网页目录无效")
        clean = []
        for tab in tabs:
            if type(tab.get("id")) is not int or tab["id"] < 0:
                raise ValueError("无效的网页编号")
            # An unrelated internal/private tab must not disconnect the browser.
            try:
                url = safe_url(tab.get("url"))
            except ValueError:
                continue
            # Readiness hints come from the browser's tab inventory, not page
            # text. Ignore malformed/older-extension hints without losing the
            # browser connection. They do not establish website login status.
            accessed = tab.get("last_accessed", 0)
            accessed = (
                int(accessed)
                if (
                    type(accessed) in (int, float)
                    and 0 <= accessed <= time.time() * 1000 + 300_000
                )
                else 0
            )
            clean.append(
                {
                    "id": tab["id"],
                    "title": str(tab.get("title", ""))[:200],
                    "url": url,
                    "active": tab.get("active") is True,
                    "suspended": tab.get("suspended") is True,
                    "last_accessed": accessed,
                }
            )
        with self.lock:
            session = self._session(sid)
            session.update(tabs=clean, seen=time.monotonic())
        return {"ok": True}

    def public(self):
        with self.lock:
            return {
                "sessions": [
                    {k: copy.deepcopy(s[k]) for k in ("id", "name", "browser", "tabs")}
                    for s in self.sessions.values()
                    if time.monotonic() - s["seen"] < SESSION_TTL_SECONDS
                    and self.enabled[s["browser"]]
                ],
                "enabled": dict(self.enabled),
                "connected_browsers": sorted(
                    {
                        s["browser"]
                        for s in self.sessions.values()
                        if time.monotonic() - s["seen"] < SESSION_TTL_SECONDS
                    }
                ),
            }

    def bind(self, sid, tab_id, *, lease=None):
        with self.lock:
            session = self._authorized_session(sid)
            tab = next((t for t in session["tabs"] if t["id"] == tab_id), None)
            if not tab:
                raise ValueError("该网页已关闭或不可用，请重新打开目标网站")
            key = (sid, tab_id)
            if key in self.leases:
                raise ValueError("此网页正在执行另一项研究，请等待结束或选择另一个网页")
            lease = lease or uuid4().hex
            self.leases[key] = lease
            return BrowserBinding(
                self, sid, tab_id, lease, session["browser"], copy.deepcopy(tab)
            )

    def poll(self, sid):
        with self.lock:
            session = self._session(sid)
            session["seen"] = time.monotonic()
            for index, item in enumerate(self.controls):
                if item["session"] == sid:
                    return {"command": self.controls.pop(index)["command"]}
            if not self.enabled[session["browser"]]:
                return {"command": None}
            for item in self.pending.values():
                if (
                    item["session"] == sid
                    and not item["sent"]
                    and not item["event"].is_set()
                ):
                    tab_id = item["command"].get("tab_id")
                    if tab_id is not None:
                        if any(
                            active == (sid, tab_id) for active in self.running.values()
                        ):
                            continue
                        self.running[item["command"]["id"]] = (sid, tab_id)
                    item["sent"] = True
                    return {"command": copy.deepcopy(item["command"])}
        return {"command": None}

    def result(self, sid, payload):
        with self.lock:
            self._session(sid)["seen"] = time.monotonic()
            ident = payload.get("id")
            item = self.pending.get(ident)
            running = self.running.get(ident)
            if not item or item["session"] != sid:
                if (
                    running
                    and running[0] == sid
                    and isinstance(payload.get("result"), dict)
                ):
                    # A cancelled/timed-out caller cannot consume this reply,
                    # but the terminal acknowledgement releases its tab queue.
                    self.running.pop(ident, None)
                    self.controls = [
                        control
                        for control in self.controls
                        if control["session"] != sid
                        or control["command"].get("target") != ident
                    ]
                return {"accepted": False}  # late results cannot enter a new task
            if item["event"].is_set():
                if isinstance(payload.get("result"), dict):
                    self.running.pop(ident, None)
                    self.controls = [
                        control
                        for control in self.controls
                        if control["session"] != sid
                        or control["command"].get("target") != ident
                    ]
                return {"accepted": False}
            result = payload.get("result")
            if not isinstance(result, dict):
                raise ValueError("浏览器返回内容无效")
            self.running.pop(ident, None)
            item["result"] = copy.deepcopy(result)
            item["event"].set()
        return {"accepted": True}

    def disconnect(self, sid):
        with self.lock:
            self.sessions.pop(sid, None)
            self.running = {
                ident: tab for ident, tab in self.running.items() if tab[0] != sid
            }
            self.controls = [item for item in self.controls if item["session"] != sid]
        return {"ok": True}

    def open_tab(self, sid, url, check):
        """Open a task-selected website without another per-page authorization."""
        url = safe_url(url)
        # A cancellation can happen after Chrome creates a tab but before
        # the first navigation. Give creation and cleanup the same owner.
        lease = uuid4().hex
        try:
            result = self.request(
                sid, {"action": "create_tab", "url": url, "lease_id": lease}, check
            )
            if result.get("error"):
                raise ValueError(result["error"])
            tab = result.get("tab", {})
            if (
                type(tab.get("id")) is not int
                or tab["id"] < 0
                or safe_url(tab.get("url")) != url
            ):
                raise ValueError("浏览器没有返回请求的网页")
            with self.lock:
                session = self._session(sid)
                session["tabs"] = [t for t in session["tabs"] if t["id"] != tab["id"]]
                session["tabs"].append(
                    {
                        "id": tab["id"],
                        "url": url,
                        "title": str(tab.get("title", ""))[:200],
                    }
                )
                return self.bind(sid, tab["id"], lease=lease)
        except BaseException:
            finish_tabs(self, sid, lease)
            raise

    def request(self, sid, command, check, *, timeout=COMMAND_TIMEOUT_SECONDS):
        check()
        ident = uuid4().hex
        item = {
            "session": sid,
            "event": threading.Event(),
            "sent": False,
            "command": {"id": ident, **command},
        }
        with self.lock:
            self._authorized_session(sid)
            self.pending[ident] = item
        try:
            deadline = time.monotonic() + timeout
            while not item["event"].wait(0.2):
                check()
                with self.lock:
                    self._authorized_session(sid)
                if time.monotonic() > deadline:
                    with self.lock:
                        blocked = (
                            not item["sent"]
                            and (sid, command.get("tab_id")) in self.running.values()
                        )
                    if blocked:
                        raise ValueError(
                            "浏览器操作超时；上一次操作尚未确认结束，请断开后重新连接原浏览器，任务可继续使用已取得的材料"
                        )
                    raise ValueError(
                        "浏览器操作超时；请检查原网页，任务可继续使用已取得的材料"
                    )
            check()
            with self.lock:
                self._authorized_session(sid)
            return item["result"]
        finally:
            with self.lock:
                self.pending.pop(ident, None)
                if command["action"] == "finish_research":
                    # Native hosts poll asynchronously. Leave an unclaimed finish
                    # for their next poll, never cancel one already in flight.
                    if not item["sent"] and sid in self.sessions:
                        self.controls.append(
                            {"session": sid, "command": item["command"]}
                        )
                elif (
                    item["sent"] and not item["event"].is_set() and sid in self.sessions
                ):
                    self.controls.append(
                        {
                            "session": sid,
                            "command": {
                                "action": "cancel",
                                "target": ident,
                                **(
                                    {"tab_id": command["tab_id"]}
                                    if "tab_id" in command
                                    else {}
                                ),
                            },
                        }
                    )


def finish_tabs(bridge, sid, lease):
    """The original extension is the sole authority on which tabs it may close."""
    try:
        response = bridge.request(
            sid,
            {"action": "finish_research", "lease_id": lease},
            lambda: None,
            timeout=0.8,
        )
    except (ValueError, ConnectionError, TimeoutError):
        return {}
    return response if isinstance(response, dict) else {}


class BrowserBinding:
    def __init__(self, bridge, sid, tab_id, lease, browser, tab):
        self.bridge, self.sid, self.tab_id, self.lease = bridge, sid, tab_id, lease
        self.browser, self.tab = browser, tab
        self.closed = False

    def current_tab(self):
        """Only the tab covered by this live lease. Ignore the initial cached title."""
        with self.bridge.lock:
            if (
                self.closed
                or self.bridge.leases.get((self.sid, self.tab_id)) != self.lease
            ):
                return {}
            session = self.bridge._authorized_session(self.sid)
            return next(
                (dict(t) for t in session["tabs"] if t["id"] == self.tab_id), {}
            )

    def describe(self):
        return {
            "browser": self.browser,
            "tab_id": self.tab_id,
            "title": self.tab["title"],
            "site": urlsplit(self.tab["url"]).hostname,
        }

    def request(self, action, check, *, timeout=COMMAND_TIMEOUT_SECONDS, **args):
        if action not in {
            "snapshot",
            "search",
            "next",
            "open",
            "read_pdf",
            "pdf_chunk",
            "pdf_release",
        }:
            raise ValueError("不支持的浏览器操作")
        if action in {"open", "read_pdf"}:
            args["url"] = safe_url(args.get("url"))
            if args.get("from_url"):
                args["from_url"] = safe_url(args["from_url"])
        if action == "search" and not 0 < len(str(args.get("query", ""))) <= 280:
            raise ValueError("请输入简短的检索词")

        def checked():
            check()
            with self.bridge.lock:
                if (
                    self.closed
                    or self.bridge.leases.get((self.sid, self.tab_id)) != self.lease
                ):
                    raise ValueError("浏览器研究连接已释放")

        return self.bridge.request(
            self.sid,
            {"tab_id": self.tab_id, "lease_id": self.lease, "action": action, **args},
            checked,
            timeout=timeout,
        )

    def close(self, *, return_to_app=False):
        if self.closed:
            return False
        self.cleanup = (
            finish_tabs(self.bridge, self.sid, self.lease) if return_to_app else {}
        )
        returned = bool(self.cleanup.get("minimized"))
        with self.bridge.lock:
            self.closed = True
            if self.bridge.leases.get((self.sid, self.tab_id)) == self.lease:
                self.bridge.leases.pop((self.sid, self.tab_id), None)
        return returned
