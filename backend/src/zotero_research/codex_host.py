"""Local-only transport for a Codex desktop session owned by the user.

The desktop launches the official App Server. This module only adapts transports.
No credential copies, TCP listeners, desktop RPC impersonation or tab handling.
"""

from contextlib import suppress
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import socket
import stat
import subprocess
import sys
import threading
import time
import uuid
import zipfile

import psutil

from .client_process import ClientError, client_environment
from .codex_dialogs import PROMPT, as_prompt

_LOCK = threading.Lock()
_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_NULL: dict = dict(
    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
)
_PY = Path(sys.executable)
if _PY.name.lower() == "pythonw.exe":
    _PY = _PY.with_name("python.exe")


def spawn_args(*args):
    return [
        str(_PY),
        "-I",
        "-B",
        "-u",
        "-c",
        "import sys,runpy;sys.path.insert(0,sys.argv.pop(1));"
        "runpy.run_module('zotero_research.codex_host',run_name='__main__')",
        str(Path(__file__).resolve().parents[1]),
        *map(str, args),
    ]


def _proxy(cli, endpoint, env):
    """Codex proxy forwards WebSocket frames. Do not bind a local TCP port."""
    from websocket import create_connection

    peer, pipe = socket.socketpair()
    child = subprocess.Popen(
        [cli, "app-server", "proxy", "--sock", str(endpoint)],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=_FLAGS,
    )

    stdin, stdout = child.stdin, child.stdout
    assert stdin is not None and stdout is not None

    def tx():
        try:
            while buf := pipe.recv(65536):
                stdin.write(buf)
                stdin.flush()
        except (OSError, ValueError):
            pass
        finally:
            with suppress(OSError):
                stdin.close()

    def rx():
        try:
            while buf := os.read(stdout.fileno(), 65536):
                pipe.sendall(buf)
        except (OSError, ValueError):
            pass
        finally:
            with suppress(OSError):
                pipe.shutdown(socket.SHUT_RDWR)
            pipe.close()

    for func in (tx, rx):
        threading.Thread(target=func, daemon=True).start()
    try:
        ws = create_connection(
            "ws://localhost/rpc",
            socket=peer,
            suppress_origin=True,
            timeout=12,
            enable_multithread=True,
            http_no_proxy=["localhost"],
        )
        ws.settimeout(None)
        return ws, child
    except Exception:
        peer.close()
        raise


def _stream(cli, endpoint, env, *, desktop):
    ws, proc = _proxy(cli, endpoint, env)
    end = threading.Event()

    def back():
        try:
            while ws.connected:
                raw = ws.recv()
                if not raw:
                    break
                if isinstance(raw, str):
                    raw = raw.encode()
                if not desktop:
                    msg = json.loads(raw)
                    if msg.get("method") == PROMPT:
                        continue
                    if "method" in msg and "id" in msg:
                        prompt = as_prompt(msg)
                        if prompt is None:
                            continue
                        raw = json.dumps(prompt, ensure_ascii=False).encode()
                sys.stdout.buffer.write(raw + b"\n")
                sys.stdout.buffer.flush()
        except (ValueError, OSError):
            pass
        finally:
            end.set()

    def forward():
        try:
            for line in sys.stdin.buffer:
                if line.strip():
                    ws.send(line.rstrip(b"\r\n").decode())
        finally:
            end.set()

    for func in (back, forward):
        threading.Thread(target=func, daemon=True).start()
    end.wait()
    with suppress(Exception):
        ws.shutdown()
    with suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=1)
    # The opposite stdin reader may still be blocked. No application state
    # lives in this short-lived pipe adapter.
    return 0


def _alive(pid, started):
    try:
        return psutil.Process(pid).create_time() == started
    except (TypeError, ValueError, psutil.Error):
        return False


def _live(folder, cli):
    try:
        data = json.loads((folder / "owner.json").read_text(encoding="utf8"))
        if (
            data["cli"] != str(cli)
            or not _alive(data["pid"], data["birth"])
            or not _alive(data["adapter"], data["adapter_birth"])
        ):
            return None
        path = folder / data["socket"]
        if (
            path.name == "c.sock"
            and path.parent.parent == folder
            and path.exists()
            and not path.parent.is_symlink()
            and not (path.parent / "closing").exists()
        ):
            return path, data["pid"]
    except (ValueError, TypeError, KeyError, OSError):
        pass
    return None


def _start_app_server(cli, folder, args):
    env = os.environ.copy()
    for key in (
        "CODEX_CLI_PATH",
        "ZRA_DESKTOP_BOOTSTRAP",
        "CODEX_ELECTRON_START_IN_BACKGROUND",
    ):
        env.pop(key, None)
    env["CODEX_APP_RUNTIME_CLI_PATH"] = str(cli)
    original_home = env.pop("ZRA_DESKTOP_ORIGINAL_HOME", "")
    if "app-server" in args and "--startup-sign-out" not in args:
        if original_home:
            env["CODEX_HOME"] = original_home
        else:
            env.pop("CODEX_HOME", None)
    if (
        "app-server" not in args
        or "--analytics-default-enabled" not in args
        or any(
            k in args
            for k in (
                "--print-startup-config",
                "--startup-oauth",
                "--startup-sign-out",
                "--version",
                "daemon",
                "proxy",
                "--help",
            )
        )
    ):
        return subprocess.call(
            [str(cli), *args],
            env=env,
            creationflags=_FLAGS,
            stdin=sys.stdin.buffer,
            stdout=sys.stdout.buffer,
            stderr=sys.stderr.buffer,
        )
    if "--listen" in args or "--stdio" in args or _live(folder, cli):
        return 2
    directory = folder / ("s-" + uuid.uuid4().hex[:8])
    directory.mkdir(mode=0o700)
    if os.name == "nt":
        # Python's 0700 ACL grants OWNER RIGHTS rather than the actual SID.
        # The official local transport requires a user-only parent directory.
        import csv

        tools = Path(os.environ["SystemRoot"]) / "System32"
        raw = subprocess.check_output(
            [str(tools / "whoami.exe"), "/user", "/fo", "csv", "/nh"],
            creationflags=_FLAGS,
        )
        sid = next(csv.reader([raw.decode("mbcs", errors="replace").strip()]))[-1]
        if not sid.startswith("S-1-") or not sid.replace("-", "")[1:].isdecimal():
            return 3
        subprocess.run(
            [str(tools / "icacls.exe"), str(directory), "/reset"],
            check=True,
            creationflags=_FLAGS,
            **_NULL,
        )
        subprocess.run(
            [
                str(tools / "icacls.exe"),
                str(directory),
                "/inheritance:r",
                "/grant:r",
                "*" + sid + ":(OI)(CI)F",
            ],
            check=True,
            creationflags=_FLAGS,
            **_NULL,
        )
    sock = directory / "c.sock"
    server = subprocess.Popen(
        [str(cli), *args, "--listen", "unix://" + str(sock)],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=_FLAGS,
    )
    return _serve_desktop(server, str(cli), folder, sock, env)


def _serve_desktop(server, cli, folder, sock, env):
    from .paths import atomic_json

    published = False
    closing = sock.parent / "closing"
    try:
        for _ in range(400):
            if server.poll() is not None:
                return 3
            if sock.exists():
                break
            time.sleep(0.05)
        else:
            return 4
        atomic_json(
            folder / "owner.json",
            dict(
                cli=cli,
                pid=server.pid,
                birth=psutil.Process(server.pid).create_time(),
                adapter=os.getpid(),
                adapter_birth=psutil.Process().create_time(),
                socket=str(sock.relative_to(folder)),
            ),
        )
        published = True
        return _stream(cli, sock, env, desktop=True)
    finally:
        if published:
            # The desktop has disconnected. Do not route a new turn to this
            # server while waiting for existing work or approvals to finish.
            with suppress(OSError):
                closing.touch()
        elif server.poll() is None:
            # No socket was ever handed to either client.
            server.terminate()
        while server.poll() is None:
            if published:
                _retire_idle(server, cli, sock, env)
            with suppress(subprocess.TimeoutExpired):
                server.wait(timeout=10)
        # Only this launch's private socket and marker belong to us.
        with suppress(OSError):
            closing.unlink(missing_ok=True)
            sock.unlink(missing_ok=True)
            sock.parent.rmdir()


_WATCHING = set()


def _watch_owner(folder, cli):
    """Called under _LOCK before replacing owner.json and on a fresh connection."""
    try:
        owner = folder / "owner.json"
        if owner.is_symlink():
            return
        record = json.loads(owner.read_text(encoding="utf8"))
        if record["cli"] != str(cli) or not Path(cli).is_absolute():
            return
        if any(
            type(record[k]) is not int or record[k] <= 0 for k in ("pid", "adapter")
        ):
            return
        if any(
            type(record[k]) not in (int, float) or record[k] <= 0
            for k in ("birth", "adapter_birth")
        ):
            return
        sub = Path(record["socket"])
        if (
            len(sub.parts) != 2
            or sub.name != "c.sock"
            or not re.fullmatch("s-[0-9a-f]{8}", sub.parent.name)
            or str(sub) != record["socket"]
        ):
            return
        key = record["pid"], record["birth"]
        if key in _WATCHING or not _alive(*key):
            return
    except (ValueError, TypeError, KeyError, OSError, OverflowError):
        return

    def watch():
        try:
            _recover(folder / sub, cli, record)
        except (psutil.Error, ValueError, OSError):
            pass  # Unknown process or socket identity: leave it alone.
        finally:
            with _LOCK:
                _WATCHING.discard(key)

    _WATCHING.add(key)
    try:
        threading.Thread(target=watch, name="afr-desktop-exit", daemon=True).start()
    except RuntimeError:
        _WATCHING.discard(key)


def _recovery_socket(sock):
    if not sock.is_symlink():
        return sock.exists()
    if sys.platform != "darwin":
        return False
    # The macOS CLI binds a private socket named after the requested path.
    uid = os.getuid()
    directory = Path("/private/tmp") / f"codex-daemon-{uid}"
    target = directory / hashlib.sha256(os.fsencode(sock)).hexdigest()
    if os.readlink(sock) != str(target) or directory.resolve() != directory:
        return False
    parent, endpoint = directory.stat(), target.lstat()
    return (
        parent.st_uid == endpoint.st_uid == uid
        and not (parent.st_mode | endpoint.st_mode) & 0o077
        and stat.S_ISSOCK(endpoint.st_mode)
    )


def _recover(sock, cli, record):
    """A forced adapter exit bypasses _serve_desktop's finally on both platforms."""
    server = psutil.Process(record["pid"])
    adapter_id = record["adapter"]
    if server.create_time() != record["birth"] or server.pid == adapter_id:
        return
    try:
        adapter = psutil.Process(adapter_id)
    except psutil.NoSuchProcess:
        pass  # A previous launch can outlive both the shim and Zotero.
    else:
        if (
            adapter.create_time() != record["adapter_birth"]
            or server.ppid() != adapter_id
        ):
            return
        adapter.wait()

    def same_orphan():
        if (
            psutil.pid_exists(adapter_id)
            or not server.is_running()
            or not _recovery_socket(sock)
            or sock.parent.is_symlink()
            or sock.parent.resolve() != sock.parent.parent.resolve() / sock.parent.name
        ):
            return False
        args = server.cmdline()
        # The desktop can pass global configuration before the subcommand.
        pos = 1
        while pos + 1 < len(args) and args[pos] == "-c" and "=" in args[pos + 1]:
            pos += 2
        return (
            server.create_time() == record["birth"]
            and len(args) >= 5
            and Path(server.exe()) == Path(cli) == Path(args[0])
            and args[pos : pos + 1] == ["app-server"]
            and "--analytics-default-enabled" in args
            and args.count("--listen") == 1
            and args[-2:] == ["--listen", "unix://" + str(sock)]
        )

    while same_orphan():
        if _retire_idle(server, cli, sock, client_environment(cli), orphan=same_orphan):
            return
        time.sleep(30)


def _retire_idle(server, cli, sock, env, *, orphan=None):
    try:
        ws, proxy = _proxy(cli, sock, env)
        ws.settimeout(3)
        serial = 0

        def ask(method, **params):
            nonlocal serial
            serial += 1
            ws.send(json.dumps(dict(method=method, id=serial, params=params)))
            while True:
                result = json.loads(ws.recv())
                if "method" in result and "id" in result:
                    raise ValueError("decision pending")
                if orphan and result.get("method", "").startswith(
                    ("turn/", "thread/", "item/", "serverRequest/")
                ):
                    raise ValueError("activity during idle check")
                if result.get("id") == serial:
                    return result["result"]

        try:
            ask(
                "initialize",
                clientInfo=dict(name="agent_for_research", version="1"),
                capabilities={"experimentalApi": True},
            )
            ws.send(json.dumps({"method": "initialized", "params": {}}))

            snapshots = []

            def idle():
                if orphan and ask("server/diagnostics")["process"]["id"] != server.pid:
                    return False
                page = ask("thread/loaded/list", limit=100)
                if page.get("nextCursor") or not isinstance(page["data"], list):
                    return False
                if orphan:
                    loaded = frozenset(page["data"])
                    if len(loaded) != len(page["data"]) or (
                        snapshots and loaded != snapshots[0]
                    ):
                        return False
                    snapshots.append(loaded)
                for tid in page["data"]:
                    thread = ask("thread/read", threadId=tid, includeTurns=False)[
                        "thread"
                    ]
                    if orphan and (not tid or thread.get("id") != tid):
                        return False
                    status = thread["status"]
                    if status["type"] != "idle" or status.get("activeFlags"):
                        return False
                    for op in ("queue", "backgroundTerminals"):
                        pending = ask(f"thread/{op}/list", threadId=tid, limit=1)
                        if pending.get("nextCursor") or pending["data"] != []:
                            return False
                return True

            if not idle():
                return
            if orphan:
                # No atomic shutdown-if-idle RPC. Require a second quiet snapshot
                # on the same connection and recheck the OS identity immediately.
                time.sleep(1)
                if not idle() or not orphan():
                    return
            elif server.poll() is not None:
                return
            server.terminate()
            return True
        finally:
            ws.shutdown()
            if orphan:
                with suppress(subprocess.TimeoutExpired):
                    proxy.wait(timeout=1)
    except Exception:
        return


def _adapter(folder, cli):
    """Private, per-installation desktop launch shim, with no shell command."""
    entry = (
        "import sys\nsys.path.insert(0,"
        + repr(str(Path(__file__).resolve().parents[1]))
        + ")\n"
        "from zotero_research.codex_host import _start_app_server\n"
        "from pathlib import Path\nimport os\n"
        "if os.environ.get('ZRA_DESKTOP_BOOTSTRAP') != "
        + repr(str(folder))
        + ":sys.exit(2)\n"
        "os._exit(_start_app_server("
        + repr(str(cli))
        + ",Path("
        + repr(str(folder))
        + "),sys.argv[1:]))\n"
    )
    name = "desktop-" + hashlib.sha256((entry + str(_PY)).encode()).hexdigest()[:14]
    if os.name == "nt":
        try:
            from distlib import scripts
        except ImportError:
            from pip._vendor.distlib import scripts
        suffix = "64-arm" if platform.machine().lower() == "arm64" else "64"
        base = Path(scripts.__file__).with_name("t" + suffix + ".exe").read_bytes()
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as out:
            out.writestr(zipfile.ZipInfo("__main__.py"), entry)
        body = base + ('#!"' + str(_PY) + '"\n').encode() + data.getvalue()
        name += ".exe"
    else:
        import shlex

        body = (
            "#!/bin/sh\nexec "
            + shlex.quote(str(_PY))
            + " -c "
            + shlex.quote(entry)
            + ' "$@"\n'
        ).encode()
    adapter = folder / name
    if not adapter.exists() or adapter.read_bytes() != body:
        tmp = folder / (uuid.uuid4().hex + ".tmp")
        tmp.write_bytes(body)
        tmp.chmod(0o700)
        tmp.replace(adapter)
    return adapter


def _application(cli=None):
    if sys.platform == "win32":
        location = Path(os.environ["LOCALAPPDATA"]) / "Microsoft/WindowsApps"
        choices = [location / "chatgpt-desktop.exe", location / "Codex.exe"]
    elif sys.platform == "darwin":
        choices = []
        if cli:
            # ChatGPT can also ship codex inside a nested CodexCLI.app.
            for parent in Path(cli).resolve().parents:
                if parent.name == "Contents" and parent.parent.name in (
                    "ChatGPT.app",
                    "Codex.app",
                ):
                    choices.append(parent / "MacOS" / parent.parent.stem)
                    break
        choices.extend(
            p / (n + ".app") / "Contents/MacOS" / n
            for p in (Path("/Applications"), Path.home() / "Applications")
            for n in ("Codex", "ChatGPT")
        )
    else:
        choices = []
    for path in choices:
        if path.is_file():
            return path
    raise ClientError("未找到 Codex 桌面程序，请检查是否已安装。")


def _location(root):
    # Keep AF_UNIX names short, including on Windows. The CLI checks the
    # socket directory ACL before accepting a local connection.
    code = hashlib.sha256(str(root.resolve()).encode()).hexdigest()[:10]
    if os.name == "nt":
        parent = Path(os.environ["LOCALAPPDATA"]) / "ZoteroResearchAgent"
    else:
        parent = Path.home() / ".local" / "share" / "AgentForResearch"
    folder = parent / ("d-" + code)
    parent.mkdir(parents=True, exist_ok=True)
    if not folder.exists():
        folder.mkdir(mode=0o700, exist_ok=True)
    if (
        folder.is_symlink()
        or folder.resolve() != folder.absolute().resolve().parent / folder.name
    ):
        raise ClientError("桌面连接目录无效。")
    if os.name != "nt" and (
        folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o077
    ):
        raise ClientError("桌面连接目录必须仅由当前用户访问。")
    return folder


def _start_behind(desktop):
    """Place only the new Windows main window behind the user on first show."""
    import ctypes as c
    from ctypes import wintypes as w

    if sys.platform != "win32":
        return
    user = c.WinDLL("user32")

    def bind(name, result, *args):
        func = getattr(user, name)
        func.argtypes = args
        func.restype = result
        return func

    find = bind("FindWindowExW", w.HWND, w.HWND, w.HWND, w.LPCWSTR, w.LPCWSTR)
    get_pid = bind("GetWindowThreadProcessId", w.DWORD, w.HWND, c.POINTER(w.DWORD))
    get_window = bind("GetWindow", w.HWND, w.HWND, w.UINT)
    style = bind("GetWindowLongW", w.LONG, w.HWND, c.c_int)
    visible = bind("IsWindowVisible", w.BOOL, w.HWND)
    minimized = bind("IsIconic", w.BOOL, w.HWND)
    place = bind(
        "SetWindowPos",
        w.BOOL,
        w.HWND,
        w.HWND,
        c.c_int,
        c.c_int,
        c.c_int,
        c.c_int,
        w.UINT,
    )

    def owned(window):
        pid = w.DWORD()
        return get_pid(window, c.byref(pid)) and pid.value == desktop.pid

    # showInactive() alone can cover Zotero. Minimizing before first paint
    # makes some desktop versions restore themselves in the foreground.
    GW_OWNER, GWL_STYLE, GWL_EXSTYLE = 4, -16, -20
    WS_MINIMIZEBOX, WS_EX_APPWINDOW = 0x20000, 0x40000
    HWND_BOTTOM = 1
    SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 1, 2, 0x10
    SWP_SHOWWINDOW, SWP_ASYNCWINDOWPOS = 0x40, 0x4000
    until = time.monotonic() + 8
    while desktop.poll() is None and time.monotonic() < until:
        window = None
        while window := find(None, window, "Chrome_WidgetWin_1", None):
            if not owned(window) or get_window(window, GW_OWNER):
                continue
            if not style(window, GWL_EXSTYLE) & WS_EX_APPWINDOW:
                continue
            if not style(window, GWL_STYLE) & WS_MINIMIZEBOX:
                continue
            # Never move a window the user can already see or has minimized.
            if (
                desktop.poll() is not None
                or not owned(window)
                or visible(window)
                or minimized(window)
            ):
                return
            place(
                window,
                HWND_BOTTOM,
                0,
                0,
                0,
                0,
                SWP_NOSIZE
                | SWP_NOMOVE
                | SWP_NOACTIVATE
                | SWP_SHOWWINDOW
                | SWP_ASYNCWINDOWPOS,
            )
            return
        time.sleep(0.015)


def _desktop_server_cli(cli):
    """For the macOS desktop relay, pin the process that survives exec."""
    if sys.platform != "darwin":
        return cli
    entry = Path(cli)
    if entry.parts[-5:] != ("Contents", "Resources", "codex-cli", "bin", "codex"):
        return cli
    if entry.parents[4].name not in ("ChatGPT.app", "Codex.app"):
        return cli
    binary = entry.parents[1] / "CodexCLI.app/Contents/MacOS/codex"
    if binary.is_file() and binary.resolve() == binary and os.access(binary, os.X_OK):
        return str(binary)
    return cli


def connect(cli, turn=None):
    cli = _desktop_server_cli(cli)
    root = Path(os.getenv("CODEX_HOME", str(Path.home() / ".codex")))
    with _LOCK:
        folder = _location(root)
        _watch_owner(folder, cli)
        if live := _live(folder, cli):
            return live
        app = _application(cli)
        env = client_environment(cli)
        user_data = folder / "desktop"
        user_data.mkdir(exist_ok=True)
        (folder / "app-home").mkdir(exist_ok=True, mode=0o700)
        env.update(
            ZRA_DESKTOP_ORIGINAL_HOME=env.get("CODEX_HOME", ""),
            CODEX_HOME=str(folder / "app-home"),
            CODEX_CLI_PATH=str(_adapter(folder, cli)),
            ZRA_DESKTOP_BOOTSTRAP=str(folder),
            CODEX_ELECTRON_USER_DATA_PATH=str(user_data),
            CODEX_ELECTRON_START_IN_BACKGROUND="1",
        )
        args = ["--user-data-dir=" + str(user_data)]
        if sys.platform == "darwin":
            # Launch a separate hidden instance without activating the user's
            # daily app. Pass the environment privately, never on the command line.
            command = ["/usr/bin/open", "-n", "-g", "-j", str(app.parents[2]), "--args"]
        else:
            command = [str(app)]
        if turn is not None:
            turn.on_status("正在后台启动 Codex 桌面端，共用本机连接…")
        desktop = subprocess.Popen(
            [*command, *args],
            env=env,
            cwd=folder,
            creationflags=_FLAGS,
            **_NULL,
        )
        if sys.platform == "win32":
            threading.Thread(
                target=_start_behind,
                args=(desktop,),
                name="afr-desktop-start",
                daemon=True,
            ).start()
        elif sys.platform == "darwin":
            threading.Thread(
                target=desktop.wait, name="afr-desktop-wait", daemon=True
            ).start()
        until = time.monotonic() + 40
        while time.monotonic() < until:
            if turn is not None:
                turn.ensure_active()
            if live := _live(folder, cli):
                _watch_owner(folder, cli)
                return live
            time.sleep(0.2)
    raise ClientError("桌面端未建立本机共享连接，请检查 Codex 的版本和登录状态。")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "proxy":
        os._exit(
            _stream(
                sys.argv[2],
                Path(sys.argv[3]),
                client_environment(sys.argv[2]),
                desktop=False,
            )
        )
    sys.exit(2)
