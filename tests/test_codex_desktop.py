"""Offline transcripts for the shared desktop connection. No client is launched."""

import io
import json
from pathlib import Path
import threading
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest

from test_client_adapters import (
    codex_end,
    codex_event,
    completed_text,
    transport as transport,
)
from zotero_research import client_adapters as adapters
from zotero_research import codex_host as host
from zotero_research.client_process import ClientCancelled, ClientError


@pytest.fixture
def desktop(transport, monkeypatch):
    process, turn, commands, _, sessions = transport
    endpoint = turn.cwd / "socket path" / "c.sock"
    monkeypatch.setattr(host, "connect", lambda cli, turn: (endpoint, 301))
    turn.session = "session"
    turn.model = "preferred"
    turn.effort = "high"
    warnings = []
    turn.on_cleanup_warning = warnings.append
    state = SimpleNamespace(
        process=process,
        turn=turn,
        warnings=warnings,
        sessions=sessions,
        commands=commands,
        endpoint=endpoint,
        early_stop=False,
        terminals=[],
        sticky=False,
        responses={
            "initialize": {},
            "account/read": {"account": {"type": "chatgpt"}},
            "server/diagnostics": {"process": {"id": 301}},
            "config/read": {"config": {}},
            "thread/read": {
                "thread": {
                    "id": "session",
                    "cwd": str(turn.cwd),
                    "status": {"type": "idle"},
                }
            },
            "thread/queue/list": {"data": []},
            "thread/settings/update": {},
            "thread/start": {"thread": {"id": "session"}},
            "thread/resume": {"thread": {"id": "session"}},
            "turn/start": {"turn": {"id": "current"}},
            "turn/interrupt": {},
        },
    )

    def request(method, params):
        if method == "turn/start" and state.early_stop:
            turn.cancelled.set()
            raise ClientCancelled()
        if method == "thread/backgroundTerminals/list":
            assert params["threadId"] == "session"
            return {"data": list(state.terminals)}
        if method == "thread/backgroundTerminals/terminate":
            assert params == {"threadId": "session", "processId": "ours"}
            if not state.sticky:
                state.terminals.remove({"itemId": "cmd", "processId": "ours"})
            return {}
        # In particular, no shared desktop cleanup RPC is expected from Zotero.
        assert method in state.responses, method
        return state.responses[method]

    process.on_request = request
    process.messages = [
        codex_event(
            "item/started",
            item={"type": "mcpToolCall", "server": "cua_repl", "tool": "js"},
        ),
        completed_text("a", "final_answer", "完成。"),
        codex_end(),
    ]
    return state


@pytest.mark.parametrize(
    "issue", ["owner", "cwd", "thread", "active", "queued", "resume"]
)
def test_desktop_checks_server_identity_and_idle_chat_before_sending(desktop, issue):
    r = desktop.responses
    info = r["thread/read"]["thread"]
    if issue == "owner":
        r["server/diagnostics"]["process"]["id"] += 1
    elif issue == "cwd":
        info["cwd"] = str(desktop.turn.cwd / "unrelated")
    elif issue == "thread":
        info["id"] = "someone-else"
    elif issue == "active":
        info["status"]["type"] = "active"
    elif issue == "queued":
        r["thread/queue/list"]["data"] = [{"id": "pending"}]
    else:
        r["thread/resume"]["thread"]["id"] = "different"
    with pytest.raises(ClientError, match="服务已变更|不匹配|进行中|未能继续"):
        adapters.run_codex(desktop.turn)
    methods = [m for m, _ in desktop.process.calls]
    assert not desktop.sessions and "turn/start" not in methods
    if issue != "resume":
        assert not {"thread/settings/update", "thread/start", "thread/resume"} & set(
            methods
        )
    if issue == "owner":
        assert methods[-1] == "server/diagnostics"


@pytest.mark.parametrize(
    "mode", ["user", "auto_review", "danger-full-access", "follow"]
)
@pytest.mark.parametrize("state", ["new", "idle", "notLoaded"])
def test_native_policy_and_research_tools_share_the_desktop_thread(
    desktop, mode, state
):
    turn = desktop.turn
    turn.native_mode = mode
    r = desktop.responses
    method = "thread/start" if state == "new" else "thread/resume"
    if state == "new":
        turn.session = None
    else:
        r["thread/read"]["thread"]["status"]["type"] = state
    roots = [str(turn.cwd / "client directory")]
    r["config/read"]["config"]["sandbox_workspace_write"] = {
        "writable_roots": roots,
        "network_access": True,
        "exclude_slash_tmp": True,
        "exclude_tmpdir_env_var": False,
    }
    policy, start = {}, {}
    if mode != "follow":
        full = mode == "danger-full-access"
        start["approvalPolicy"] = "never" if full else "on-request"
        if not full:
            start["approvalsReviewer"] = mode
        policy = {
            **start,
            "sandboxPolicy": {"type": "dangerFullAccess"}
            if full
            else {
                "type": "workspaceWrite",
                "writableRoots": roots,
                "networkAccess": True,
                "excludeSlashTmp": True,
                "excludeTmpdirEnvVar": False,
            },
        }
        start["sandbox"] = "danger-full-access" if full else "workspace-write"
    r[method].update(start)
    assert adapters.run_codex(turn) == "完成。"
    assert desktop.sessions == ["session"] and not desktop.warnings
    assert desktop.process.closed and not desktop.process.sent
    (command,) = desktop.commands
    assert command[-3:] == ["proxy", turn.executable, str(desktop.endpoint)]
    # The bundle imports its own module even if the Mac launcher cleared PYTHONPATH.
    assert "-I" in command and str(Path(host.__file__).resolve().parents[1]) in command
    calls = dict(desktop.process.calls)
    assert ("config/read" in calls) == (mode in {"user", "auto_review"})
    if "config/read" in calls:
        assert calls["config/read"]["cwd"] == str(turn.cwd)
    opened = calls[method]
    assert opened["cwd"] == str(turn.cwd) and opened["model"] == "preferred"
    assert {k: opened[k] for k in start} == start
    assert opened["config"] == {
        "model_reasoning_effort": "high",
        "mcp_servers": {
            "agent_for_research": {
                **turn.mcp,
                "enabled": True,
                "omit_tools_from": ["code_mode", "deferred"],
            }
        },
    }
    changes = {"threadId": "session", "model": "preferred", "effort": "high", **policy}
    if state == "idle":
        assert calls["thread/settings/update"] == changes
    else:
        assert "thread/settings/update" not in calls
    if state != "new":
        assert opened["threadId"] == "session" and "thread/start" not in calls
    sent = dict(calls["turn/start"])
    assert UUID(sent.pop("clientUserMessageId")).version == 4
    assert sent == {
        **changes,
        "input": [{"type": "text", "text": turn.prompt, "text_elements": []}],
    }


def test_mismatched_native_permissions_prevent_turn_start(desktop):
    desktop.turn.native_mode = "user"
    desktop.responses["thread/resume"].update(
        sandbox="workspace-write",
        approvalPolicy="on-request",
        approvalsReviewer="auto_review",
    )
    with pytest.raises(ClientError, match="权限与选择不一致"):
        adapters.run_codex(desktop.turn)
    assert "turn/start" not in dict(desktop.process.calls)


def command_event(item, pid, **scope):
    return codex_event(
        "item/started",
        item={"type": "commandExecution", "id": item, "processId": pid},
        **scope,
    )


@pytest.mark.parametrize("sticky", [False, True])
def test_interrupt_only_ends_the_exact_owned_command_and_never_resets_cua(
    desktop, sticky
):
    p = desktop.process
    desktop.sticky = sticky
    unrelated = [
        {"itemId": "cmd", "processId": "recycled"},
        {"itemId": "other", "processId": "different"},
        {"itemId": "unrelated", "processId": "other-chat"},
        {"itemId": "older", "processId": "old-turn"},
        {"itemId": "match-id", "processId": "wrong-process"},
        {"itemId": "wrong-item", "processId": "match-pid"},
    ]
    desktop.terminals = [*unrelated, {"itemId": "cmd", "processId": "ours"}]
    p.messages = [
        p.messages[0],
        command_event("match-id", "match-pid"),
        command_event("older", "old-turn", turnId="old"),
        command_event("unrelated", "other-chat", threadId="someone-else"),
        ClientCancelled(),
        codex_event("turn/completed", turn={"id": "other", "status": "completed"}),
        command_event("cmd", "ours"),
        codex_end("interrupted"),
    ]
    with pytest.raises(ClientCancelled):
        adapters.run_codex(desktop.turn)
    assert not p.messages and p.closed and not p.sent
    assert p.afr_commands == {"match-id": "match-pid", "cmd": "ours"}
    assert [args for m, args in p.calls if m == "turn/interrupt"] == [
        {"threadId": "session", "turnId": "current"}
    ]
    assert [m for m, _ in p.calls if m.startswith("thread/backgroundTerminals/")] == [
        "thread/backgroundTerminals/list",
        "thread/backgroundTerminals/terminate",
        "thread/backgroundTerminals/list",
    ]
    assert desktop.terminals[: len(unrelated)] == unrelated
    assert len(desktop.terminals) == len(unrelated) + int(sticky)
    assert bool(desktop.warnings) == sticky


@pytest.mark.parametrize("outcome", ["accepted", "error", "timeout", "wrong_stop"])
def test_cancel_during_start_needs_exact_reply_and_completion(desktop, outcome):
    desktop.early_stop = True
    p = desktop.process
    # Capture the actual request number on entry, not a fixed transcript position.
    request = p.on_request

    def stop(method, params):
        if method == "turn/start":
            p.messages = [
                {"id": p.counter - 1, "result": {"turn": {"id": "stale"}}},
                {
                    "id": p.counter,
                    "method": "item/commandExecution/requestApproval",
                    "params": {},
                },
                codex_event("turn/started", turn={"id": "foreign"}),
            ]
            if outcome == "error":
                p.messages.append({"id": p.counter, "error": {"code": -32000}})
            elif outcome != "timeout":
                p.messages.extend(
                    [
                        {"id": p.counter, "result": {"turn": {"id": "new"}}},
                        codex_event(
                            "turn/completed", threadId="other", turn={"id": "new"}
                        ),
                        codex_event("turn/completed", turn={"id": "old"}),
                    ]
                )
                if outcome == "accepted":
                    p.messages.append(
                        codex_event(
                            "turn/completed",
                            turn={"id": "new", "status": "interrupted"},
                        )
                    )
        return request(method, params)

    p.on_request = stop
    with pytest.raises(ClientCancelled):
        adapters.run_codex(desktop.turn)
    assert desktop.turn.cancelled.is_set()
    assert p.closed and not p.sent and not p.messages
    expected = (
        [{"threadId": "session", "turnId": "new"}]
        if outcome in {"accepted", "wrong_stop"}
        else []
    )
    assert [params for m, params in p.calls if m == "turn/interrupt"] == expected
    assert bool(desktop.warnings) == (outcome in {"timeout", "wrong_stop"})


def test_host_reuse_requires_matching_cli_and_live_server_and_adapter(
    tmp_path, monkeypatch
):
    endpoint = tmp_path / "s-abcdef12" / "c.sock"
    endpoint.parent.mkdir()
    endpoint.touch()
    owner = {
        "cli": "codex",
        "pid": 301,
        "birth": 100,
        "adapter": 302,
        "adapter_birth": 200,
        "socket": str(endpoint.relative_to(tmp_path)),
    }
    (tmp_path / "owner.json").write_text(json.dumps(owner), encoding="utf8")
    birth = {301: 100, 302: 200}
    monkeypatch.setattr(
        host.psutil,
        "Process",
        lambda pid: SimpleNamespace(create_time=lambda: birth[pid]),
    )
    assert host._live(tmp_path, "codex") == (endpoint, 301)
    assert host._live(tmp_path, "different-cli") is None
    for pid in (301, 302):
        birth[pid] += 1
        assert host._live(tmp_path, "codex") is None
        birth[pid] -= 1
    monkeypatch.setattr(host, "_location", lambda root: tmp_path)
    monkeypatch.setattr(
        host, "_application", lambda: pytest.fail("live desktop already exists")
    )
    assert host.connect("codex") == (endpoint, 301)


@pytest.mark.parametrize("desktop", [True, False])
def test_only_scoped_prompts_are_forwarded_to_zotero(monkeypatch, desktop):
    request = {
        "id": 3,
        "method": "mcpServer/elicitation/request",
        "params": {"serverName": "cua_repl"},
    }
    scoped = {
        **request,
        "params": {**request["params"], "threadId": "s", "turnId": "t"},
    }
    machine = {**scoped, "method": "item/tool/call"}
    events = [{"id": 3, "result": {"ok": True}}, codex_end()]
    received = [request, machine, scoped, *events]
    frames = iter([json.dumps(v) for v in received] + [""])
    ws = Mock(connected=True)
    ws.recv.side_effect = lambda: next(frames)
    out = io.BytesIO()
    monkeypatch.setattr(host, "_proxy", lambda *args: (ws, Mock()))
    monkeypatch.setattr(
        host,
        "sys",
        SimpleNamespace(
            stdin=SimpleNamespace(buffer=io.BytesIO()),
            stdout=SimpleNamespace(buffer=out),
        ),
    )
    # Run the two short in-memory pumps deterministically; no sockets or subprocesses.
    monkeypatch.setattr(
        host,
        "threading",
        SimpleNamespace(
            Event=threading.Event,
            Thread=lambda *, target, daemon: SimpleNamespace(start=target),
        ),
    )
    assert host._stream("codex", "socket", {}, desktop=desktop) == 0
    assert [json.loads(line) for line in out.getvalue().splitlines()] == (
        received if desktop else [host.as_prompt(scoped), *events]
    )
    ws.send.assert_not_called()
    ws.shutdown.assert_called_once()


@pytest.mark.parametrize(
    "busy", ["idle", "active", "queue", "backgroundTerminals", "approval", "more"]
)
def test_desktop_exit_retires_only_an_idle_owned_server(monkeypatch, busy):
    server = Mock()
    server.poll.return_value = None
    ws = Mock()
    sent = []

    def response():
        msg = sent[-1]
        op = msg["method"]
        result = {}
        if op == "thread/loaded/list":
            result = {
                "data": ["one", "two"],
                "nextCursor": "next" if busy == "more" else None,
            }
        elif op == "thread/read":
            active = busy == "active" and msg["params"]["threadId"] == "two"
            result = {"thread": {"status": {"type": "active" if active else "idle"}}}
        elif op.startswith("thread/"):
            if busy == "approval":
                return json.dumps(
                    {"id": 8, "method": "item/commandExecution/requestApproval"}
                )
            result = {"data": [{}] if op == f"thread/{busy}/list" else []}
        return json.dumps({"id": msg["id"], "result": result})

    ws.send.side_effect = lambda raw: sent.append(json.loads(raw))
    ws.recv.side_effect = response
    monkeypatch.setattr(host, "_proxy", lambda *args: (ws, Mock()))
    host._retire_idle(server, "codex", "socket", {})
    assert any(m["method"] == "thread/loaded/list" for m in sent)
    assert server.terminate.call_count == int(busy == "idle")
    assert all("method" in m for m in sent)
    ws.shutdown.assert_called_once()


@pytest.mark.parametrize("case", ["timeout", "publish_failure", "busy_then_idle"])
def test_host_owns_startup_and_waits_for_existing_work(monkeypatch, tmp_path, case):
    from zotero_research import paths

    folder = tmp_path / "s-unique"
    folder.mkdir()
    sock = folder / "c.sock"
    if case != "timeout":
        sock.touch()
    server = Mock(pid=host.os.getpid())
    server.poll.return_value = None
    server.terminate.side_effect = lambda: setattr(server.poll, "return_value", 0)
    monkeypatch.setattr(host.time, "sleep", lambda seconds: None)
    if case == "publish_failure":
        monkeypatch.setattr(paths, "atomic_json", Mock(side_effect=OSError("disk")))
    stream = Mock(return_value=0)
    monkeypatch.setattr(host, "_stream", stream)
    checked = []

    def recheck(process, cli, socket, env):
        assert process == server and socket == sock
        assert host._live(tmp_path, cli) is None
        checked.append(process)
        if len(checked) == 2:
            server.terminate()
        assert len(checked) <= 2

    monkeypatch.setattr(host, "_retire_idle", recheck)
    if case == "publish_failure":
        with pytest.raises(OSError, match="disk"):
            host._serve_desktop(server, "codex", tmp_path, sock, {})
    else:
        rc = host._serve_desktop(server, "codex", tmp_path, sock, {})
        assert rc == (4 if case == "timeout" else 0)
    assert len(checked) == (2 if case == "busy_then_idle" else 0)
    assert stream.call_count == int(case == "busy_then_idle")
    assert not folder.exists()
    server.terminate.assert_called_once()


@pytest.mark.parametrize(
    "bundle,entry",
    [
        ("Codex", "codex"),
        ("ChatGPT", "codex"),
        ("ChatGPT", "codex-cli/CodexCLI.app/Contents/MacOS/codex"),
    ],
)
def test_mac_prefers_the_selected_app_bundle(monkeypatch, tmp_path, bundle, entry):
    contents = tmp_path / "Nonstandard Path" / f"{bundle}.app" / "Contents"
    app = contents / "MacOS" / bundle
    app.parent.mkdir(parents=True)
    app.touch()
    cli = contents / "Resources" / entry
    cli.parent.mkdir(parents=True)
    cli.touch()
    monkeypatch.setattr(host.sys, "platform", "darwin")
    assert host._application(str(cli)) == app.resolve()


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_cold_desktop_starts_once_in_background(monkeypatch, tmp_path, platform):
    app = tmp_path / "Codex.app/Contents/MacOS/Codex"
    monkeypatch.setattr(host.sys, "platform", platform)
    monkeypatch.setattr(host, "_application", lambda cli: app)
    monkeypatch.setattr(host, "_location", lambda home: tmp_path)
    monkeypatch.setattr(host, "_adapter", lambda folder, cli: folder / "shim")
    monkeypatch.setattr(host, "_watch_owner", Mock())
    endpoint = (tmp_path / "socket", 5)
    monkeypatch.setattr(host, "_live", Mock(side_effect=[None, endpoint, endpoint]))
    monkeypatch.setattr(
        host, "client_environment", lambda cli: {"CODEX_HOME": "original"}
    )
    launch, worker = Mock(), Mock()
    monkeypatch.setattr(host.subprocess, "Popen", launch)
    monkeypatch.setattr(host.threading, "Thread", worker)
    turn = Mock(executable="codex")
    assert (
        host.connect(turn.executable, turn)
        == host.connect(turn.executable, turn)
        == endpoint
    )
    launch.assert_called_once()
    worker.assert_called_once()
    worker.return_value.start.assert_called_once()
    env = launch.call_args.kwargs["env"]
    assert env["CODEX_ELECTRON_START_IN_BACKGROUND"] == "1"
    assert env["ZRA_DESKTOP_ORIGINAL_HOME"] == "original"
    cmd = launch.call_args.args[0]
    assert cmd[-1] == "--user-data-dir=" + str(tmp_path / "desktop")
    if platform == "win32":
        assert cmd[:-1] == [str(app)]
        assert worker.call_args.kwargs["target"] is host._start_behind
        assert worker.call_args.kwargs["args"] == (launch.return_value,)
    else:
        assert cmd[:-1] == [
            "/usr/bin/open",
            "-n",
            "-g",
            "-j",
            str(app.parents[2]),
            "--args",
        ]
        assert worker.call_args.kwargs["target"] == launch.return_value.wait


def test_background_option_is_not_inherited_by_cli(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_ELECTRON_START_IN_BACKGROUND", "1")
    run = Mock(return_value=0)
    monkeypatch.setattr(host.subprocess, "call", run)
    assert host._start_app_server("codex", tmp_path, ["--version"]) == 0
    assert "CODEX_ELECTRON_START_IN_BACKGROUND" not in run.call_args.kwargs["env"]


@pytest.mark.parametrize(
    "state", ["hidden", "visible", "minimized", "replaced", "exited"]
)
def test_only_place_new_unshown_main_window(monkeypatch, state):
    import ctypes

    monkeypatch.setattr(host.sys, "platform", "win32")
    api = Mock()
    monkeypatch.setattr(ctypes, "WinDLL", lambda name: api, raising=False)
    desktop = Mock(pid=91)
    desktop.poll.side_effect = [None, 0 if state == "exited" else None]
    # Other clients, owned dialogs and tool windows precede the main window.
    api.FindWindowExW.side_effect = [1, 2, 3, 4, 5]
    identities = iter([8, 91, 91, 91, 91, 9 if state == "replaced" else 91])

    def read_pid(hwnd, pointer):
        pointer._obj.value = next(identities)
        return 1

    api.GetWindowThreadProcessId.side_effect = read_pid
    api.GetWindow.side_effect = lambda hwnd, kind: 100 if hwnd == 2 else 0
    api.GetWindowLongW.side_effect = lambda hwnd, kind: {
        (4, -20): 0x40000,
        (5, -20): 0x40000,
        (5, -16): 0x20000,
    }.get((hwnd, kind), 0)
    api.IsWindowVisible.return_value = state == "visible"
    api.IsIconic.return_value = state == "minimized"
    host._start_behind(desktop)
    if state == "hidden":
        api.SetWindowPos.assert_called_once_with(5, 1, 0, 0, 0, 0, 0x4053)
    else:
        api.SetWindowPos.assert_not_called()
