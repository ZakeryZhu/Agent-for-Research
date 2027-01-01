"""In-memory exit transcripts. No real desktop, operating-system process or socket."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from zotero_research import codex_host as host


@pytest.fixture
def orphan(tmp_path, monkeypatch):
    cli = str(tmp_path / "codex")
    sock = tmp_path / "s-abcdef12" / "c.sock"
    sock.parent.mkdir()
    sock.touch()
    record = dict(
        cli=cli,
        pid=401,
        birth=22.25,
        adapter=400,
        adapter_birth=21.75,
        socket=str(sock.relative_to(tmp_path)),
    )
    state = SimpleNamespace(
        folder=tmp_path,
        record=record,
        cli=cli,
        sock=sock,
        adapter_alive=False,
        running=True,
        threads=[],
        requests=[],
        scans=0,
        retries=0,
        problem=None,
    )
    server = Mock(pid=401)
    server.ppid.return_value = 400
    server.exe.return_value = cli
    server.cmdline.return_value = [
        cli,
        "app-server",
        "--analytics-default-enabled",
        "--listen",
        "unix://" + str(sock),
    ]
    server.create_time.return_value = 22.25
    server.is_running.side_effect = lambda: state.running
    adapter = Mock(pid=400)
    adapter.create_time.return_value = 21.75
    state.server, state.adapter = server, adapter

    def process(pid):
        if pid == server.pid:
            return server
        assert pid == adapter.pid
        if not state.adapter_alive:
            raise host.psutil.NoSuchProcess(pid)
        return adapter

    def wait():
        assert not state.requests
        state.adapter_alive = False
        if state.problem == "normal_exit":
            state.running = False

    def sleep(delay):
        if delay == 30:
            state.retries += 1
            # Keep these tests bounded even if a malformed reply is retried.
            state.running = state.problem == "busy_then_idle" and state.retries == 1

    def reply():
        msg = state.requests[-1]
        op = msg["method"]
        result = {}
        problem = state.problem
        if op == "server/diagnostics":
            result = {"process": {"id": 402 if problem == "foreign_pid" else 401}}
        elif op == "thread/loaded/list":
            state.scans += 1
            result = {
                "data": ["first", "last"],
                "nextCursor": "more" if problem == "more" else None,
            }
            if problem == "changed_set" and state.scans == 2:
                result["data"] = []
            if problem == "missing":
                result = {}
        elif op == "thread/read":
            tid = msg["params"]["threadId"]
            busy = tid == "last" and (
                problem == "active"
                or (problem == "late_activity" and state.scans == 2)
                or (problem == "busy_then_idle" and state.scans == 1)
            )
            result = {
                "thread": {"id": tid, "status": {"type": "active" if busy else "idle"}}
            }
            if problem == "flags":
                result["thread"]["status"]["activeFlags"] = ["waitingOnApproval"]
            if problem == "approval":
                return json.dumps(
                    {"method": "mcpServer/elicitation/request", "id": msg["id"]}
                )
            if problem == "notice":
                return json.dumps(
                    {"method": "turn/started", "params": {"threadId": "first"}}
                )
        elif op in ("thread/queue/list", "thread/backgroundTerminals/list"):
            result = {"data": [{}] if op == f"thread/{problem}/list" else []}
            if problem == "late_swap" and state.scans == 2:
                server.cmdline.return_value[-1] = "unix:///other"
        return json.dumps({"id": msg["id"], "result": result})

    def proxy(client, endpoint, env):
        assert not state.adapter_alive and state.running
        assert client == cli and endpoint == sock
        ws = Mock()
        ws.send.side_effect = lambda raw: state.requests.append(json.loads(raw))
        ws.recv.side_effect = reply
        return ws, Mock()

    def thread(*, target, name, daemon):
        assert daemon
        return SimpleNamespace(start=lambda: state.threads.append(target))

    adapter.wait.side_effect = wait
    monkeypatch.setattr(host, "_WATCHING", set())
    monkeypatch.setattr(
        host,
        "psutil",
        SimpleNamespace(
            Process=process,
            Error=host.psutil.Error,
            NoSuchProcess=host.psutil.NoSuchProcess,
            pid_exists=lambda pid: state.adapter_alive,
        ),
    )
    monkeypatch.setattr(host, "_proxy", proxy)
    monkeypatch.setattr(host, "client_environment", lambda _: {})
    monkeypatch.setattr(host, "threading", SimpleNamespace(Thread=thread))
    monkeypatch.setattr(host, "time", SimpleNamespace(sleep=sleep))
    return state


def observe(state):
    (state.folder / "owner.json").write_text(json.dumps(state.record), encoding="utf8")
    with host._LOCK:
        host._watch_owner(state.folder, state.cli)
        host._watch_owner(state.folder, state.cli)
    assert len(state.threads) <= 1
    for job in state.threads:
        job()
    assert not host._WATCHING
    assert all("method" in req for req in state.requests)


@pytest.mark.parametrize("prior", [True, False])
def test_recover_only_verified_idle_after_adapter_is_gone(orphan, prior):
    orphan.adapter_alive = not prior
    observe(orphan)
    assert orphan.adapter.wait.call_count == int(not prior)
    assert orphan.scans == 2
    assert sum(req["method"] == "server/diagnostics" for req in orphan.requests) == 2
    orphan.server.terminate.assert_called_once_with()
    orphan.server.kill.assert_not_called()


@pytest.mark.parametrize(
    "problem",
    [
        "normal_exit",
        "foreign_pid",
        "active",
        "queue",
        "backgroundTerminals",
        "flags",
        "approval",
        "notice",
        "missing",
        "more",
        "late_swap",
        "changed_set",
        "late_activity",
    ],
)
def test_no_termination_if_busy_or_uncertain(orphan, problem):
    orphan.adapter_alive = True
    orphan.problem = problem
    observe(orphan)
    if problem == "normal_exit":
        assert not orphan.requests
    elif problem in ("late_activity", "late_swap", "changed_set"):
        assert orphan.scans == 2
    else:
        assert orphan.requests
    orphan.server.terminate.assert_not_called()


@pytest.mark.parametrize(
    "issue",
    [
        "reused_server",
        "reused_adapter",
        "foreign_parent",
        "wrong_cli",
        "wrong_image",
        "wrong_args",
        "wrong_socket",
        "wrong_listen",
        "access_denied",
        "ambiguous",
    ],
)
def test_no_probe_without_proven_ownership(orphan, issue):
    orphan.adapter_alive = True
    args = orphan.server.cmdline.return_value
    if issue == "reused_server":
        orphan.server.create_time.return_value = 100.1
    elif issue == "reused_adapter":
        orphan.adapter.create_time.return_value = 200.2
    elif issue == "foreign_parent":
        orphan.server.ppid.return_value = 700
    elif issue == "wrong_cli":
        orphan.record["cli"] = "other"
    elif issue == "wrong_image":
        orphan.server.exe.return_value = "other"
    elif issue == "wrong_args":
        args[0] = "other"
    elif issue == "wrong_socket":
        orphan.record["socket"] = "../c.sock"
    elif issue == "wrong_listen":
        args[-1] += "-other"
    elif issue == "access_denied":
        orphan.server.cmdline.side_effect = host.psutil.Error()
    elif issue == "ambiguous":
        args[2:2] = ["--listen", "unix:///unrelated"]
    observe(orphan)
    assert not orphan.requests
    orphan.server.terminate.assert_not_called()


def test_existing_work_finishes_before_two_confirmations(orphan):
    orphan.problem = "busy_then_idle"
    observe(orphan)
    assert orphan.scans == 3 and orphan.retries == 1
    orphan.server.terminate.assert_called_once_with()


@pytest.mark.parametrize(
    "prefix,expected",
    [
        (["-c", "features.code_mode_host=true"], True),
        (["-c", "key=value", "-c", "features.code_mode_host=true"], True),
        (["exec", "app-server"], False),
        (["-c", "missing-value"], False),
        (["-c", "foo=bar", "daemon"], False),
    ],
)
def test_desktop_launch_flags_are_not_other_subcommands(orphan, prefix, expected):
    orphan.server.cmdline.return_value[1:1] = prefix
    observe(orphan)
    assert orphan.server.terminate.call_count == int(expected)


@pytest.mark.parametrize(
    "case",
    ["private", "foreign_user", "public", "regular", "other_target", "non_mac"],
)
def test_only_accept_official_private_mac_socket(monkeypatch, case):
    sock = Mock()
    sock.is_symlink.return_value = True
    directory, target = Mock(), Mock()
    directory.__truediv__ = Mock(return_value=target)
    directory.resolve.return_value = directory
    directory.stat.return_value = SimpleNamespace(st_uid=501, st_mode=0o40700)
    target.lstat.return_value = SimpleNamespace(
        st_uid=502 if case == "foreign_user" else 501,
        st_mode=(host.stat.S_IFREG if case == "regular" else host.stat.S_IFSOCK)
        | (0o660 if case == "public" else 0o600),
    )
    root = Mock()
    root.__truediv__ = Mock(return_value=directory)
    system = SimpleNamespace(
        getuid=lambda: 501,
        fsencode=lambda _: b"/private/test/c.sock",
        readlink=lambda _: "another.sock" if case == "other_target" else str(target),
    )
    monkeypatch.setattr(host, "os", system)
    monkeypatch.setattr(host, "Path", lambda _: root)
    monkeypatch.setattr(
        host,
        "sys",
        SimpleNamespace(platform="linux" if case == "non_mac" else "darwin"),
    )
    assert host._recovery_socket(sock) == (case == "private")
    if case != "non_mac":
        root.__truediv__.assert_called_once_with("codex-daemon-501")
        directory.__truediv__.assert_called_once_with(
            host.hashlib.sha256(b"/private/test/c.sock").hexdigest()
        )
