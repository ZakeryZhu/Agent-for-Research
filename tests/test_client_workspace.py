"""External clients use normal Zotero tasks without needing an API key."""

import json
from pathlib import Path
import subprocess
import sys
import threading
import time
import uuid
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from test_research_tools import literature as literature
from zotero_research import client_login, client_settings, client_workspace
from zotero_research.api import TaskInput, create_app
from zotero_research.client_process import ClientCancelled, ClientError
from zotero_research.client_results import INLINE_BYTES, inline_json
from zotero_research.research_tools import ResearchTools

CHUNK = "doc_0123456789abcdef_chunk_0000"


@pytest.fixture
def client_runtime(literature, monkeypatch):
    rt, record, rows = literature
    with rt.base_rag().metadata.connect() as db:
        db.execute(
            "UPDATE chunks SET chunk_id=? WHERE chunk_id='mcp_chunk_0'", (CHUNK,)
        )
    monkeypatch.setattr(client_workspace, "executable", lambda *args: sys.executable)
    yield rt, record


def ask(rt, cid, **kwargs):
    return rt.chat.start(
        cid,
        TaskInput(
            question="中文问题",
            agent_backend="codex",
            request_id=str(uuid.uuid4()),
            scope={"mode": "all"},
            **kwargs,
        ),
    )["task_id"]


def finish(rt, tid):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        with rt.chat.lock:
            running = tid in rt.chat.jobs
        if not running:
            # The worker commits its final state before removing the job. Read
            # afterwards so a concurrent finish cannot leave us with a stale row.
            return rt.store.get_task(tid)
        time.sleep(0.01)
    pytest.fail("Client task did not terminate")


def test_no_api_key_stream_citation_history_and_resume(client_runtime, monkeypatch):
    rt, _ = client_runtime
    sessions, failures = [], []

    def runner(turn):
        sessions.append(turn.session)
        turn.on_session("official-session")
        turn.on_usage("resolved-model", "xhigh")
        if len(sessions) == 1:
            tid = turn.mcp["args"][turn.mcp["args"].index("--task") + 1]
            try:
                text = ResearchTools(rt, tid).call("chunk_read", {"chunk_id": CHUNK})
            except Exception as exc:
                failures.append(repr(exc))
                raise
            assert text["pages"] == [1]
        turn.on_delta("已收到一部分")
        return "正文证据 [" + CHUNK + "]。"

    monkeypatch.setitem(client_workspace.RUNNERS, "codex", runner)
    cid = rt.store.create_conversation()
    first = ask(rt, cid)
    assert finish(rt, first)["status"] == "completed", failures
    assert sessions == [None]
    assert rt.chat.conversation(cid)["messages"][-1]["text"].startswith("正文证据")
    detail = rt.chat.detail(cid, first)
    assert detail["client_run"]["effort"] == "xhigh"
    assert detail["model"] == "resolved-model"
    assert (
        rt.chat.conversation(cid)["messages"][-1]["client_run"] == detail["client_run"]
    )
    assert "client_run" not in rt.chat.conversation(cid)["messages"][0]
    assert detail["references"][0]["chunk_id"] == CHUNK
    assert detail["references"][0]["pages"] == [1]
    second = ask(rt, cid)
    assert finish(rt, second)["status"] == "completed"
    assert sessions == [None, "official-session"]
    assert not rt.store.read_ids(second)  # Historical evidence isn't a new read.
    assert rt.chat.detail(cid, second)["references"][0]["chunk_id"] == CHUNK
    assert (
        client_workspace.Sessions(rt.directory).get(cid, "claude", "anything") is None
    )


def test_skill_is_one_turn_only_and_does_not_change_question(
    client_runtime, monkeypatch
):
    rt, _ = client_runtime
    prompts = []
    sessions = []

    def runner(turn):
        prompts.append(turn.prompt)
        sessions.append(turn.session)
        turn.on_session("test-session")
        return "ok"

    monkeypatch.setitem(client_workspace.RUNNERS, "codex", runner)
    cid = rt.store.create_conversation()
    skill = {"name": "Methods", "content": "Output a numbered comparison"}
    for options in ({}, {"custom_skill": skill}, {}, {}):
        task = ask(rt, cid, **options)
        result = finish(rt, task)
        assert result["status"] == "completed"
        assert result["question"] == "中文问题"
    assert sessions == [None, None, None, "test-session"]
    assert [p.count(skill["content"]) for p in prompts] == [0, 1, 0, 0]
    assert all(p.endswith("中文问题") for p in prompts)


@pytest.mark.parametrize("kind", list(client_settings.CLIENTS))
def test_client_reads_only_charge_delivered_spans(client_runtime, monkeypatch, kind):
    rt, _ = client_runtime
    observed = []

    def runner(turn):
        tid = turn.mcp["args"][turn.mcp["args"].index("--task") + 1]
        tools = ResearchTools(rt, tid)
        turn.on_session("inline-" + kind)
        observed.append(turn.prompt)
        first = tools.call(
            "document_read", {"document_id": "doc_mcp_fixture", "limit": 10}
        )
        assert first["next_offset"] == 1
        assert set(rt.store.read_ids(tid)) == {CHUNK}
        page = tools.call(
            "document_read", {"document_id": "doc_mcp_fixture", "offset": 1}
        )
        assert page["next_offset"] is None
        assert len(inline_json(page).encode()) <= INLINE_BYTES
        chunk = page["chunks"][0]
        assert chunk["pages"] == [2]
        assert chunk["next_offset"] == len(chunk["text"]) < chunk["total_chars"]
        with rt.store.connect() as db:
            got = db.execute(
                "SELECT start,end,full FROM task_deliveries WHERE task_id=? AND chunk_id=?",
                (tid, chunk["chunk_id"]),
            ).fetchone()
        assert tuple(got) == (0, len(chunk["text"]), 0)
        pieces = [chunk["text"]]
        while chunk["next_offset"] is not None:
            chunk = tools.call(
                "chunk_read",
                {"chunk_id": chunk["chunk_id"], "offset": chunk["next_offset"]},
            )
            assert len(inline_json(chunk).encode()) <= INLINE_BYTES
            assert chunk["text"] and chunk["offset"] == sum(map(len, pieces))
            pieces.append(chunk["text"])
        assert "".join(pieces) == "第二页：ocean evidence " + "长文" * 4000
        return "文献证据 [" + CHUNK + "]"

    monkeypatch.setitem(client_workspace.RUNNERS, kind, runner)
    cid = rt.store.create_conversation()
    tid = rt.chat.start(
        cid,
        TaskInput(
            question="这两篇文献有什么差异",
            agent_backend=kind,
            request_id=str(uuid.uuid4()),
            scope={"mode": "all"},
        ),
    )["task_id"]
    assert finish(rt, tid)["status"] == "completed"
    assert observed == ["这两篇文献有什么差异"]
    assert rt.chat.detail(cid, tid)["references"][0]["chunk_id"] == CHUNK


def test_strict_paper_selection_never_drops_an_id(client_runtime):
    rt, _ = client_runtime
    first = rt.registry.rows(True)[0]["source_id"]
    pick = {"mode": "attachments", "require_all": True, "source_ids": [first]}
    assert rt.registry.snapshot(pick)["coverage"]["total"] == 1
    with pytest.raises(ValueError, match="重新选择"):
        rt.registry.snapshot({**pick, "source_ids": [first, "missing"]})


@pytest.mark.parametrize(
    "skill",
    [
        {"name": "Test", "content": "   "},
        {"name": "Test", "content": "a" * 24001},
        {"name": "Test", "content": "test", "command": "placeholder"},
        {"name": "Test", "path": "SKILL.md"},
    ],
)
def test_invalid_skill_payload_rejected(skill):
    with pytest.raises(ValueError):
        TaskInput(question="Question", custom_skill=skill, request_id="test-task")


def test_cancel_revokes_scoped_tools_and_preserves_partial(client_runtime, monkeypatch):
    rt, _ = client_runtime
    entered = threading.Event()

    def runner(turn):
        turn.on_session("cancellable")
        turn.on_delta("未完成的部分")
        entered.set()
        assert turn.cancelled.wait(5)
        raise ClientCancelled()

    monkeypatch.setitem(client_workspace.RUNNERS, "codex", runner)
    cid = rt.store.create_conversation()
    tid = ask(rt, cid)
    assert entered.wait(5)
    assert rt.chat.stop(cid, tid)["requested"]
    task = finish(rt, tid)
    assert task["end_reason"] == "cancelled" and task["result"] == "未完成的部分"
    with pytest.raises(ValueError, match="not_active"):
        ResearchTools(rt, tid).call("library_list", {})


def test_client_failure_is_visible_without_secret_diagnostic(
    client_runtime, monkeypatch
):
    rt, _ = client_runtime

    def runner(turn):
        raise RuntimeError("PRIVATE TOKEN")

    monkeypatch.setitem(client_workspace.RUNNERS, "codex", runner)
    cid = rt.store.create_conversation()
    tid = ask(rt, cid)
    assert finish(rt, tid)["end_reason"] == "client_failed"
    assert "PRIVATE TOKEN" not in json.dumps(rt.chat.detail(cid, tid))


def test_task_bound_tools_freeze_selection_and_recheck_revocation(
    client_runtime, monkeypatch
):
    rt, record = client_runtime
    entered, release = threading.Event(), threading.Event()

    def runner(turn):
        turn.on_session("bounded")
        entered.set()
        assert release.wait(5)
        return "done"

    monkeypatch.setitem(client_workspace.RUNNERS, "codex", runner)
    cid = rt.store.create_conversation()
    tid = ask(rt, cid)
    assert entered.wait(5)
    try:
        tools = ResearchTools(rt, tid)
        assert tools.call("library_status", {})["coverage"]["total"] == 1
        other = record | {"attachment_key": "ADDED001"}
        rt.registry.reconcile([record, other])
        coverage = tools.call("library_status", {})["coverage"]
        assert coverage["total"] == 1 and coverage["text_pending"] == 0
        assert tools.call("library_list", {})["total"] == 1
        rt.registry.reconcile([other])
        assert tools.call("library_list", {})["total"] == 0
        with pytest.raises(ValueError, match="not_authorized"):
            tools.call("chunk_read", {"chunk_id": CHUNK})
    finally:
        release.set()
        finish(rt, tid)


def test_sessions_are_persistent_and_scope_specific(tmp_path):
    scope = {
        "selection": {"mode": "all"},
        "attachments": [{"source_id": "a", "sha256": "1"}],
    }
    key = client_workspace.fingerprint(scope)
    sessions = client_workspace.Sessions(tmp_path)
    sessions.save("chat", "codex", key, "s1")
    assert client_workspace.Sessions(tmp_path).get("chat", "codex", key) == "s1"
    scope["attachments"][0]["sha256"] = "2"
    assert sessions.get("chat", "codex", client_workspace.fingerprint(scope)) is None
    assert sessions.get("chat", "claude", key) is None
    assert sessions.get("different", "codex", key) is None


def test_client_choices_are_scoped_to_one_request(client_runtime, monkeypatch):
    rt, _ = client_runtime
    settings = client_settings.read(rt.directory)
    settings["clients"]["codex"].update(
        model="configured", effort="medium", permission_mode="user"
    )
    client_settings.save(rt.directory, settings)
    selections = []
    policies = []

    def runner(turn):
        selections.append((turn.model, turn.effort))
        assert turn.native_mode == "user"
        policies.append(turn.permissions)
        turn.on_session("official-session")
        return "ok"

    monkeypatch.setitem(client_workspace.RUNNERS, "codex", runner)
    cid = rt.store.create_conversation()
    for options in [
        {},
        {"model": "override", "reasoning_choice": "low"},
        {"model": "", "reasoning_choice": "default"},
    ]:
        task = ask(rt, cid, **options)
        assert finish(rt, task)["status"] == "completed"
    assert selections == [("configured", "medium"), ("override", "low"), ("", "")]
    assert all(p.mode == "forward" for p in policies)
    assert len({id(p) for p in policies}) == 3
    assert client_settings.read(rt.directory)["clients"]["codex"]["effort"] == "medium"
    with pytest.raises(ClientError):
        ask(rt, cid, model="--unsafe")
    assert not any(m.get("client_run") for m in rt.chat.conversation(cid)["messages"])


def test_windows_background_backend_uses_stdio_python(tmp_path, monkeypatch):
    python = tmp_path / "python.exe"
    python.write_text("fixture")
    monkeypatch.setattr(
        client_workspace.sys, "executable", str(tmp_path / "pythonw.exe")
    )
    runtime = SimpleNamespace(
        directory=tmp_path / "profiles/test-profile", namespace="test-profile"
    )
    config = client_workspace.mcp_config(runtime, "research_0123456789abcdef")
    assert config["command"] == str(python)
    assert config["args"][-4:] == [
        "--task",
        "research_0123456789abcdef",
        "mcp",
        "serve",
    ]


@pytest.mark.parametrize(
    "platform,kind,relative",
    [
        ("darwin", "codex", ".local/bin/codex"),
        ("darwin", "claude", ".local/bin/claude"),
        ("darwin", "antigravity", ".local/bin/agy"),
        ("darwin", "deepseek", ".local/bin/dsh"),
        ("win32", "antigravity", "local/agy/bin/agy.exe"),
    ],
)
def test_discovery_works_without_gui_shell_path(
    tmp_path, monkeypatch, platform, kind, relative
):
    binary = tmp_path / relative
    binary.parent.mkdir(parents=True)
    binary.write_text("stub")
    binary.chmod(0o700)
    monkeypatch.setattr(client_settings.sys, "platform", platform)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(client_settings.shutil, "which", lambda command: None)
    # A real desktop installation has priority over ~/.local/bin/dsh.
    monkeypatch.setattr("zotero_research.client_harness.candidates", lambda: [])
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    assert client_settings.executable(kind) == str(binary.resolve())


def test_settings_validation_and_authenticated_routes(client_runtime):
    rt, _ = client_runtime
    settings = client_settings.read(rt.directory)
    settings["default"] = "codex"
    assert client_settings.save(rt.directory, settings)["default"] == "codex"
    settings["clients"]["codex"]["executable"] = "codex --unsafe-flag"
    with pytest.raises(ClientError):
        client_settings.save(rt.directory, settings)
    with TestClient(
        create_app("local-test-token", runtime_factory=lambda directory, ns: rt)
    ) as client:
        path = "/v1/" + rt.namespace + "/settings/clients"
        assert client.put(path, json={}).status_code == 401
        response = client.put(
            path,
            headers={"Authorization": "Bearer local-test-token"},
            json=client_settings.read(rt.directory),
        )
        assert response.status_code == 200
        assert set(response.json()["clients"]) == {
            "codex",
            "claude",
            "antigravity",
            "deepseek",
            "workbuddy",
        }


@pytest.mark.parametrize(
    "kind,args",
    [
        ("claude", ["auth", "login"]),
        ("codex", ["login"]),
        ("antigravity", ["acp", "--login"]),
    ],
)
def test_client_browser_login(client_runtime, monkeypatch, kind, args):
    rt, _ = client_runtime
    processes = []
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-client-key")
    monkeypatch.setattr(
        client_login, "executable", lambda kind, override: "test program"
    )

    class Process:
        code = None

        def __init__(self, command, **kwargs):
            assert command == ["test program", *args]
            assert not kwargs.get("shell")
            assert "ANTHROPIC_API_KEY" not in kwargs["env"]
            assert kwargs["stdout"] == kwargs["stderr"] == subprocess.DEVNULL
            processes.append(self)

        def poll(self):
            return self.code

        def terminate(self):
            self.code = -1

        def wait(self, timeout=None):
            assert self.code is not None
            return self.code

    monkeypatch.setattr(subprocess, "Popen", Process)
    path = f"/v1/{rt.namespace}/clients/{kind}/login"
    with TestClient(
        create_app("local-test-token", runtime_factory=lambda directory, ns: rt)
    ) as client:
        assert client.post(path).status_code == 401
        client.headers["Authorization"] = "Bearer local-test-token"
        assert client.post(path.replace(f"/{kind}/", "/unknown/")).status_code == 422
        initial = client.post(path, json={"command": "ignored"}).json()
        assert set(initial) == {"id", "state"} and initial["state"] == "pending"
        assert client.post(path).json() == initial and len(processes) == 1
        url = path + "/" + initial["id"]
        assert client.delete(url.replace(rt.namespace, "other")).status_code == 422
        assert client.get(url).json() == initial
        processes[0].code = 0
        assert client.get(url).json()["state"] == "finished"
        next_id = client.post(path).json()["id"]
        assert client.delete(url).status_code == 422
        assert client.delete(path + "/" + next_id).json()["state"] == "cancelled"
        assert processes[1].code == -1
        client.post(path)
    assert processes[2].code == -1


def test_login_expiry_and_missing_program(tmp_path, monkeypatch):
    manager = client_login.ClientLogins()
    monkeypatch.setattr(client_login, "executable", lambda kind, override: None)
    with pytest.raises(ClientError, match="未找到客户端"):
        manager.start(tmp_path, "profile", "claude")
    monkeypatch.setattr(
        client_login, "executable", lambda kind, override: sys.executable
    )
    popen = subprocess.Popen
    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda cmd, **kw: popen(
            [sys.executable, "-c", "import time; time.sleep(15)"], **kw
        ),
    )
    try:
        job = manager.start(tmp_path, "profile", "claude")
        assert manager.busy()
        manager.expire("claude", job["id"])
        assert manager.status("profile", "claude", job["id"])["state"] == "expired"
        assert not manager.busy()
    finally:
        manager.close()


@pytest.mark.parametrize("end", ["completed", "cancelled", "client_failed"])
def test_desktop_release_warning_survives_history_and_does_not_replace_output(
    client_runtime, monkeypatch, end
):
    from zotero_research.client_cleanup import DESKTOP_WARNING

    rt, _ = client_runtime

    def runner(turn):
        turn.on_usage("model", "low")
        turn.on_delta("进度")
        turn.on_replace("有效回答。")
        turn.on_cleanup_warning(DESKTOP_WARNING)
        if end == "cancelled":
            raise ClientCancelled()
        if end == "client_failed":
            raise ClientError("connection closed")
        return "有效回答。"

    monkeypatch.setitem(client_workspace.RUNNERS, "codex", runner)
    cid = rt.store.create_conversation()
    tid = ask(rt, cid)
    assert finish(rt, tid)["end_reason"] == end
    reply = rt.chat.conversation(cid)["messages"][-1]
    assert reply["client_run"]["cleanup_warning"] == DESKTOP_WARNING
    assert reply["client_run"]["model"] == "model"
    assert reply["text"] == "有效回答。"


def test_client_fork_is_local_until_first_question(client_runtime, monkeypatch):
    from zotero_research import client_history
    from zotero_research.token_usage import conversation_usage

    rt, _ = client_runtime
    seen = []
    inputs = [100, 200, 300, 400, 500]

    def runner(turn):
        index = len(seen)
        seen.append((turn.session, turn.fork_from, turn.prompt, turn.cwd))
        thread = turn.session or ("thread-B" if turn.fork_from else "thread-A")
        turn.on_session(thread)
        turn.save_turn(thread, f"turn-{index}")
        total = [100, 300, 400, 800, 800][index]

        def snap(n):
            return dict(inputTokens=n, outputTokens=n // 10, cachedInputTokens=n // 5)

        counted = turn.account_usage(
            thread, dict(total=snap(total), last=snap(inputs[index]))
        )
        turn.on_tokens(
            dict(
                session="codex:" + thread,
                usage=dict(
                    input_tokens=counted["inputTokens"],
                    output_tokens=counted["outputTokens"],
                ),
                cached_tokens=counted["cachedInputTokens"],
            )
        )
        return f"reply-{index}"

    monkeypatch.setitem(client_workspace.RUNNERS, "codex", runner)
    parent = rt.store.create_conversation()

    def send(c):
        t = finish(rt, ask(rt, c))
        assert t["status"] == "completed", t

    send(parent)
    mid = rt.chat.conversation(parent)["messages"][-1]["id"]
    send(parent)
    child = rt.store.fork_conversation(parent, mid, "click", "分支")
    assert (
        len(seen) == 2 and conversation_usage(rt.store, child)["total_tokens"] is None
    )
    assert rt.chat.conversation(child)["messages"][-1]["text"] == "reply-0"
    assert rt.chat.conversation(parent)["messages"][-1]["text"] == "reply-1"
    send(child)
    assert seen[-1][:2] == (None, ("thread-A", "turn-0"))
    assert "reply-0" not in seen[-1][2] and seen[0][3] != seen[-1][3]
    assert conversation_usage(rt.store, child)["input_tokens"] == 300
    send(child)
    assert seen[-1][:2] == ("thread-B", None)
    assert conversation_usage(rt.store, child)["input_tokens"] == 700
    assert conversation_usage(rt.store, child)["cached_tokens"] == 140
    send(parent)
    assert seen[-1][:2] == ("thread-A", None)
    assert conversation_usage(rt.store, parent)["input_tokens"] == 800
    anchor, legacy = client_history.branch_input(
        rt.store, child, "changed", "new", True
    )
    assert (
        not anchor
        and "reply-0" in legacy
        and "reply-1" not in legacy
        and "reply-2" not in legacy
    )


@pytest.mark.parametrize(
    "kind", ["codex", "antigravity", "workbuddy", "claude", "deepseek"]
)
def test_branch_fallback_delivers_prefix_only(client_runtime, monkeypatch, kind):
    rt, _ = client_runtime
    seen = []

    def run(turn):
        seen.append(turn)
        turn.on_session(turn.session or ("original" if len(seen) == 1 else "child"))
        return "answer-" + str(len(seen))

    monkeypatch.setitem(client_workspace.RUNNERS, kind, run)

    def send(c, q):
        item = TaskInput(
            question=q,
            agent_backend=kind,
            request_id=str(uuid.uuid4()),
            scope={"mode": "all"},
        )
        assert finish(rt, rt.chat.start(c, item)["task_id"])["status"] == "completed"

    parent = rt.store.create_conversation()
    send(parent, "QUESTION_A")
    anchor = rt.chat.conversation(parent)["messages"][-1]["id"]
    send(parent, "QUESTION_B")
    child = rt.store.fork_conversation(parent, anchor, "test", "Branch")
    send(child, "QUESTION_C")
    assert not seen[-1].session and not seen[-1].fork_from
    assert "QUESTION_A" in seen[-1].prompt and "answer-1" in seen[-1].prompt
    assert "QUESTION_B" not in seen[-1].prompt and "answer-2" not in seen[-1].prompt
    assert seen[-1].prompt.endswith("QUESTION_C")
    send(parent, "QUESTION_D")
    assert seen[-1].session == "original" and "QUESTION_C" not in seen[-1].prompt


@pytest.mark.parametrize("cancelled", [False, True])
def test_hidden_codex_fork_restores_parent_before_sending(cancelled):
    from zotero_research.codex_desktop import open_thread
    from zotero_research.client_process import JsonProcess, cancelled_request

    events = []
    stopped = threading.Event()
    proc = JsonProcess.__new__(JsonProcess)
    proc.cancelled = stopped
    proc.on_tick = proc.notification = proc.server_request = object()
    hooks = (proc.on_tick, proc.notification, proc.server_request)
    target = {"threadId": "parent"}

    def request(method, params, **kw):
        events.append(method)
        if method == "server/diagnostics":
            return {"process": {"id": 12}}
        if method == "thread/read":
            assert params["threadId"] == "parent"
            return {
                "thread": dict(
                    id="parent",
                    status={"type": "notLoaded"},
                    path="home/archived_sessions/one.jsonl",
                )
            }
        if method == "thread/unarchive":
            assert params == target
            return {}
        if method == "thread/fork":
            assert params["lastTurnId"] == "first" and params["threadId"] == "parent"
            if cancelled:
                stopped.set()
                raise ClientCancelled()
            return {
                "thread": dict(id="fork", forkedFromId="parent", cwd=str(Path.cwd()))
            }
        if method == "thread/archive":
            assert params == target and not proc.cancelled.is_set()
            assert proc.server_request == cancelled_request and kw["timeout"] == 15
            return {}
        if method == "thread/turns/list":
            assert params["threadId"] == "fork"
            return {"data": [{"id": "first"}]}
        raise AssertionError(method)

    proc.request = request
    turn = SimpleNamespace(
        native_mode="follow",
        mcp={},
        cwd=Path.cwd(),
        session=None,
        fork_from=("parent", "first"),
        archived_by_plugin=True,
        ensure_active=lambda: None,
    )
    if cancelled:
        with pytest.raises(ClientCancelled):
            open_thread(proc, turn, {}, 12)
    else:
        assert open_thread(proc, turn, {}, 12)["thread"]["id"] == "fork"
    assert events == [
        "server/diagnostics",
        "thread/read",
        "thread/unarchive",
        "thread/fork",
        "thread/archive",
    ] + ([] if cancelled else ["thread/turns/list"])
    assert proc.cancelled is stopped and stopped.is_set() == cancelled
    assert (proc.on_tick, proc.notification, proc.server_request) == hooks


@pytest.mark.parametrize("owned", [True, False])
def test_codex_fork_does_not_toggle_other_archives(owned):
    from zotero_research.codex_desktop import _fork_source

    events = []

    def request(method, params):
        events.append(method)
        return {
            "thread": dict(
                id="source", status={"type": "idle"}, path="home/sessions/x.jsonl"
            )
        }

    with _fork_source(
        SimpleNamespace(request=request),
        SimpleNamespace(archived_by_plugin=owned),
        "source",
    ):
        events.append("fork")
    assert events == (["thread/read"] if owned else []) + ["fork"]
