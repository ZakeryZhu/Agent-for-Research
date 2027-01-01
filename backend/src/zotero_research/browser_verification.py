"""Live prompts for the store extension. Never send window titles to the UI or model."""

import secrets
import sys
import threading
import time
from contextlib import contextmanager
from urllib.parse import urlsplit

_EXECUTABLE = {"Chrome": "chrome.exe", "Edge": "msedge.exe"}


class Verification:
    """One lease per task. An old event or button cannot activate a later prompt."""

    def __init__(self, cancelled):
        self.cancelled = cancelled
        self._lock = threading.Lock()
        self._ticket = None

    @contextmanager
    def waiting(self, binding, page):
        browser = getattr(binding, "browser", None)
        if browser not in _EXECUTABLE or page.get("status") != "needs_user":
            yield
            return
        try:
            host = urlsplit(page.get("url") or binding.tab.get("url") or "").hostname
        except (ValueError, AttributeError, TypeError):
            host = None
        ticket = secrets.token_hex(12)
        with self._lock:
            self._ticket = ticket
            self._browser = browser
            self._host = host or ""
            self._began = time.monotonic()
            self._confirmed = None
            self._attempted = False
        try:
            yield
        finally:
            with self._lock:
                if self._ticket == ticket:
                    self._ticket = None

    def observe(self, page):
        with self._lock:
            if page.get("status") != "needs_user":
                self._ticket = None
            elif self._ticket:
                self._confirmed = time.monotonic()

    def current(self):
        with self._lock:
            if self._ticket and not self.cancelled.is_set():
                return dict(id=self._ticket, browser=self._browser)
        return None

    def reveal(self, ticket, automatic):
        with self._lock:
            if not self._ticket or ticket != self._ticket or self.cancelled.is_set():
                return "expired"
            if automatic:
                now = time.monotonic()
                if (
                    self._attempted
                    or now - self._began < 2
                    or self._confirmed is None
                    or now - self._confirmed > 2.5
                ):
                    return "skipped"
            self._attempted = True
            try:
                return _reveal(self._browser, self._host, automatic)
            except (OSError, AttributeError, ValueError):
                return "manual"


def _choose(windows, host):
    # The extension's reader tabs aren't enumerated. Do not pick the first
    # window of a multi-window profile or use a partial paper-title match.
    if len(windows) == 1:
        return windows[0][0]
    if host == "cnki.net" or host.endswith(".cnki.net"):
        markers = ("中国知网", "cnki", "html阅读-", "知网研学")
    elif host == "webofscience.com" or host.endswith(".webofscience.com"):
        markers = ("web of science",)
    else:
        return None
    matches = [h for h, title in windows if any(m in title.casefold() for m in markers)]
    return matches[0] if len(matches) == 1 else None


def _reveal(browser, host, automatic):
    if sys.platform != "win32":
        return "manual"
    import ctypes as c
    from ctypes import wintypes as w
    from pathlib import PureWindowsPath

    user = c.WinDLL("user32", use_last_error=True)
    kernel = c.WinDLL("kernel32", use_last_error=True)
    target = _EXECUTABLE[browser]

    def function(dll, name, result, *args):
        fn = getattr(dll, name)
        fn.restype, fn.argtypes = result, list(args)
        return fn

    handle = w.HWND
    pid_for = function(
        user, "GetWindowThreadProcessId", w.DWORD, handle, c.POINTER(w.DWORD)
    )
    open_proc = function(kernel, "OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
    path_for = function(
        kernel,
        "QueryFullProcessImageNameW",
        w.BOOL,
        w.HANDLE,
        w.DWORD,
        w.LPWSTR,
        c.POINTER(w.DWORD),
    )
    close = function(kernel, "CloseHandle", w.BOOL, w.HANDLE)
    foreground = function(user, "GetForegroundWindow", handle)
    visible = function(user, "IsWindowVisible", w.BOOL, handle)
    minimized = function(user, "IsIconic", w.BOOL, handle)
    title = function(user, "GetWindowTextW", c.c_int, handle, w.LPWSTR, c.c_int)
    kind = function(user, "GetClassNameW", c.c_int, handle, w.LPWSTR, c.c_int)

    def executable(hwnd):
        pid = w.DWORD()
        if not hwnd or not pid_for(hwnd, c.byref(pid)):
            return ""
        proc = open_proc(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not proc:
            return ""
        try:
            size = w.DWORD(32768)
            buf = c.create_unicode_buffer(size.value)
            if path_for(proc, 0, buf, c.byref(size)):
                return PureWindowsPath(buf.value).name.lower()
            return ""
        finally:
            close(proc)

    front = foreground()
    if automatic and executable(front) != "zotero.exe":
        return "skipped"
    windows = []
    callback = c.WINFUNCTYPE(w.BOOL, handle, w.LPARAM)

    @callback
    def collect(hwnd, _):
        if visible(hwnd):
            buf = c.create_unicode_buffer(600)
            kind(hwnd, buf, len(buf))
            if buf.value == "Chrome_WidgetWin_1" and executable(hwnd) == target:
                if title(hwnd, buf, len(buf)):
                    windows.append((hwnd, buf.value))
        return True

    if not function(user, "EnumWindows", w.BOOL, callback, w.LPARAM)(collect, 0):
        return "manual"
    hwnd = _choose(windows, host)
    if not hwnd or executable(hwnd) != target:
        return "manual"
    if foreground() == hwnd:
        return "shown"
    if automatic and foreground() != front:
        return "skipped"
    if minimized(hwnd):
        function(user, "ShowWindowAsync", w.BOOL, handle, c.c_int)(hwnd, 9)
    function(user, "SetForegroundWindow", w.BOOL, handle)(hwnd)
    if foreground() == hwnd:
        return "shown"
    # Respect Windows focus policy. Indicate the correct taskbar button
    # without generating input or changing the user's focus preferences.
    if executable(hwnd) == target:

        class Flash(c.Structure):
            _fields_ = [
                ("cbSize", w.UINT),
                ("hwnd", handle),
                ("dwFlags", w.DWORD),
                ("uCount", w.UINT),
                ("dwTimeout", w.DWORD),
            ]

        info = Flash(c.sizeof(Flash), hwnd, 2, 2, 0)  # FLASHW_TRAY
        function(user, "FlashWindowEx", w.BOOL, c.POINTER(Flash))(c.byref(info))
    return "manual"
