"""Per-client visibility, independent of menu membership and permissions."""

import json
import uuid

import pytest

from test_client_workspace import client_runtime as client_runtime, finish
from test_research_tools import literature as literature
from zotero_research import client_settings, client_workspace
from zotero_research.api import TaskInput
from zotero_research.client_adapters import acp_command
from zotero_research.client_process import ClientError
from zotero_research.client_visibility import stream_args, agy_profile


@pytest.mark.parametrize("client", list(client_settings.CLIENTS))
def test_menu_and_visibility_independent(tmp_path, client):
    path = tmp_path / "clients.json"
    old = {
        "enabled": False,
        "permission_mode": "full",
        "permission_revision": 4,
        "browser_grants": {"chrome": "old"},
        "model": "keep",
        "show_thread": False,
    }
    path.write_text(
        json.dumps({"default": "api", "clients": {client: old}}), encoding="utf8"
    )
    initial = client_settings.read(tmp_path)
    assert all(cfg["enabled"] for cfg in initial["clients"].values())
    cfg = initial["clients"][client]
    assert cfg["model"] == "keep" and not cfg["show_thread"]
    assert cfg["permission_mode"] == client_settings.selected(
        client, "ask"
    ) and not cfg.get("browser_grants")
    assert cfg["permission_revision"] == 5
    scope = client_settings.permission_scope(cfg)
    for show in (True, False):
        data = client_settings.save(
            tmp_path, {"default": client, "clients": {client: {"show_thread": show}}}
        )
        assert data["default"] == client
        assert len(data["clients"]) == 5
        assert all(c["enabled"] for c in data["clients"].values())
        assert data["clients"][client]["show_thread"] is show
        assert client_settings.permission_scope(data["clients"][client]) == scope
        assert all(
            row["show_thread"] for k, row in data["clients"].items() if k != client
        )
    with pytest.raises(ClientError):
        client_settings.save(tmp_path, {"clients": {client: {"show_thread": "false"}}})
    with pytest.raises(ClientError, match="完全访问"):
        client_settings.save(
            tmp_path,
            {
                "clients": {
                    client: {"permission_mode": client_settings.choices(client)[-1]}
                }
            },
        )


def test_codex_desktop_connection_compatibility_and_stale_form(tmp_path, monkeypatch):
    from zotero_research import client_links

    path = tmp_path / "clients.json"
    old = {
        "permission_revision": 7,
        "desktop_connection": False,
        "permission_mode": "danger-full-access",
        "show_thread": False,
        "browser_grants": {"chrome.exe": "prior"},
    }
    path.write_text(json.dumps({"clients": {"codex": old}}), encoding="utf8")
    released = []
    monkeypatch.setattr(client_links, "release", lambda *args: released.append(args))
    before = client_settings.read(tmp_path)["clients"]["codex"]
    assert before["desktop_connection"] is True and before["desktop_epoch"] == 0
    scope = client_settings.permission_scope(before)
    assert scope == (True, "danger-full-access", "", 7)
    clients = client_settings.save(
        tmp_path,
        {
            "clients": {
                "codex": {
                    "desktop_connection": True,
                    "desktop_epoch": 999,
                    "expected_permission_revision": 7,
                },
                "claude": {"desktop_connection": True, "desktop_epoch": 999},
            }
        },
    )["clients"]
    enabled = clients["codex"]
    assert enabled["desktop_connection"] is True and enabled["desktop_epoch"] == 0
    assert enabled["show_thread"] is False
    assert client_settings.permission_scope(enabled) == scope
    assert released == []
    client_settings.check_scope(tmp_path, "codex", scope)
    for name, row in clients.items():
        if name != "codex":
            assert "desktop_connection" not in row and "desktop_epoch" not in row
    with pytest.raises(ClientError, match="其他窗口"):
        client_settings.save(
            tmp_path,
            {
                "clients": {
                    "codex": {
                        "desktop_connection": False,
                        "expected_permission_revision": 6,
                    }
                }
            },
        )
    # Old plugins and saves for other clients have no desktop fields.
    for payload in ({"codex": {"model": "new"}}, {"claude": {"model": "new"}}):
        client_settings.save(tmp_path, {"clients": payload})
        kept = client_settings.read(tmp_path)["clients"]["codex"]
        assert kept["desktop_connection"] is True and kept["desktop_epoch"] == 0
        assert kept["permission_revision"] == 7 and kept["show_thread"] is False
        assert kept["browser_grants"] == old["browser_grants"]
    assert released == []
    for invalid in ("false", 0, 1, None):
        with pytest.raises(ClientError):
            client_settings.save(
                tmp_path, {"clients": {"codex": {"desktop_connection": invalid}}}
            )
    restored = client_settings.save(
        tmp_path, {"clients": {"codex": {"desktop_connection": False}}}
    )["clients"]["codex"]
    assert restored["desktop_connection"] is True and restored["desktop_epoch"] == 0
    assert client_settings.permission_scope(restored) == scope
    assert released == []


def test_codex_desktop_epoch_distinguishes_modes_from_retirement(tmp_path, monkeypatch):
    def save(**values):
        return client_settings.save(tmp_path, {"clients": {"codex": values}})[
            "clients"
        ]["codex"]

    previous = save(desktop_connection=True)
    for mode in ("user", "auto_review", "danger-full-access", "follow"):
        expected = client_settings.permission_scope(previous)
        current = save(permission_mode=mode, confirm_full_access=True)
        assert current["permission_revision"] == previous["permission_revision"] + 1
        assert current["desktop_epoch"] == previous["desktop_epoch"] == 0
        with pytest.raises(client_settings.PermissionChanged):
            client_settings.check_scope(tmp_path, "codex", expected)
        previous = current

    hidden = save(show_thread=False)
    assert hidden["desktop_epoch"] == 1
    assert client_settings.permission_scope(hidden) == client_settings.permission_scope(
        previous
    )
    assert save(show_thread=False, desktop_epoch=0)["desktop_epoch"] == 1
    monkeypatch.setattr(
        client_settings, "executable", lambda _, override: override or None
    )
    assert save(executable="other")["desktop_epoch"] == 2
    granted = client_settings.read(tmp_path)["clients"]["codex"]
    scope = client_settings.permission_scope(granted)
    assert client_settings.browser_access(
        tmp_path, "codex", "other", scope, "chrome.exe", True
    )
    revoked = save(revoke_browser="chrome.exe", expected_permission_revision=scope[-1])
    assert revoked["desktop_epoch"] == 3
    legacy = save(enabled=False)
    assert legacy["desktop_epoch"] == 4
    assert (
        save(show_thread=True, desktop_connection=False, executable="")["desktop_epoch"]
        == 5
    )


def test_codex_desktop_reuses_thread_across_explicit_modes(client_runtime, monkeypatch):
    rt, _ = client_runtime
    cid = rt.store.create_conversation()
    turns = []

    def runner(turn):
        turns.append(turn)
        turn.on_session(turn.session or f"chat-{len(turns)}")
        return "ok"

    def ask(**settings):
        if settings:
            client_settings.save(rt.directory, {"clients": {"codex": settings}})
        tid = rt.chat.start(
            cid,
            TaskInput(
                agent_backend="codex",
                question=f"question-{len(turns) + 1}",
                request_id=str(uuid.uuid4()),
                scope={"mode": "all"},
            ),
        )["task_id"]
        assert finish(rt, tid)["status"] == "completed"
        return turns[-1]

    monkeypatch.setitem(client_workspace.RUNNERS, "codex", runner)
    monkeypatch.setattr(rt.settings, "openalex_enabled", lambda: True)
    ask(desktop_connection=True, show_thread=False, permission_mode="user")
    ask(permission_mode="auto_review")
    ask(permission_mode="danger-full-access", confirm_full_access=True)
    ask(permission_mode="user")
    assert [t.native_mode for t in turns] == [
        "user",
        "auto_review",
        "danger-full-access",
        "user",
    ]
    assert [t.session for t in turns] == [None, "chat-1", "chat-1", "chat-1"]
    assert all(t.on_question is not None and not t.show_thread for t in turns)
    assert len({t.current_task for t in turns}) == 4
    assert [t.prompt for t in turns] == [f"question-{i}" for i in range(1, 5)]
    assert len({t.mcp["env"]["ZRA_NATIVE_LINK"] for t in turns}) == 1

    follow = ask(permission_mode="follow")
    assert follow.session is None and follow.mcp["env"]["ZRA_OPENALEX"] == "1"
    monkeypatch.setattr(rt.settings, "openalex_enabled", lambda: False)
    offline = ask()
    assert offline.session is None and "ZRA_OPENALEX" not in offline.mcp["env"]
    assert offline.mcp["env"]["ZRA_NATIVE_LINK"] != follow.mcp["env"]["ZRA_NATIVE_LINK"]
    standard = ask(desktop_connection=False)
    assert standard.session == "chat-6" and standard.on_question is not None


def test_private_commands_keep_login_and_hide_history(tmp_path):
    cwd = tmp_path / "p" / "client-workspaces" / "test"
    cwd.mkdir(parents=True)
    assert acp_command("antigravity", "agy", cwd, True) == ["agy", "acp"]
    private = acp_command("antigravity", "agy", cwd, False)
    assert private == ["agy", "acp", "--app-data-dir", agy_profile(cwd)]
    assert agy_profile(cwd) == agy_profile(cwd.parent / "other")
    assert agy_profile(cwd) != agy_profile(
        tmp_path / "q" / "client-workspaces" / "test"
    )
    assert acp_command("deepseek", "dsh", cwd, True) == ["dsh", "acp"]
    cmd = acp_command("deepseek", "dsh", cwd, False)
    assert cmd[:3] == ["dsh", "acp", "--patch"]
    from pathlib import Path

    opts = json.loads(Path(cmd[3]).read_text("utf8"))
    assert opts == [
        {
            "id": "session-persistence-jsonl",
            "config": {
                "root": str(
                    tmp_path / "p" / "private-client-history" / "deepseek" / "sessions"
                )
            },
        }
    ]
    assert stream_args("one", resume=True, visible=True) == ["--resume", "one"]
    for resume in (True, False):
        assert stream_args("two", resume=resume, visible=False) == [
            "--no-session-persistence",
            "--session-id",
            "two",
        ]


@pytest.mark.parametrize(
    "client", ["claude", "workbuddy", "antigravity", "deepseek", "codex"]
)
def test_hidden_then_visible_keeps_conversations_separate(
    client_runtime, monkeypatch, client
):
    rt, _ = client_runtime
    cid = rt.store.create_conversation()
    turns = []

    def runner(turn):
        turns.append(turn)
        turn.on_session(turn.session or ("visible" if turn.show_thread else "hidden"))
        return "reply-" + str(len(turns))

    monkeypatch.setitem(client_workspace.RUNNERS, client, runner)
    for i, visible in enumerate([True, False, False, True, False]):
        client_settings.save(
            rt.directory, {"clients": {client: {"show_thread": visible}}}
        )
        tid = rt.chat.start(
            cid,
            TaskInput(
                agent_backend=client,
                scope={"mode": "all"},
                request_id=str(uuid.uuid4()),
                question=f"message-{i + 1}",
            ),
        )["task_id"]
        assert finish(rt, tid)["status"] == "completed"
    assert [t.show_thread for t in turns] == [True, False, False, True, False]
    if client == "codex":
        # A change in desktop visibility retires the previous binding.
        # Only consecutive turns in the same visibility scope may resume.
        assert [t.session for t in turns] == [None, None, "hidden", None, None]
    else:
        assert [t.session for t in turns] == [None, None, "hidden", "visible", "hidden"]
    assert "reply-2" not in turns[3].prompt
    if client in ("workbuddy", "claude"):
        assert "reply-2" in turns[2].prompt
        assert "reply-1" not in turns[2].prompt
        assert "reply-3" in turns[4].prompt and "reply-4" not in turns[4].prompt


@pytest.mark.parametrize(
    "scenario,attempts",
    [
        ("missing", 1),
        ("permanent", 1),
        ("already_queried", 1),
        ("other_error", 1),
        ("wrong_client", 1),
    ],
)
def test_client_response_is_final_even_when_dispatcher_is_missing(
    client_runtime, monkeypatch, scenario, attempts
):
    from test_citation_lineage import Network
    from thesis_research.openalex import OpenAlex

    rt, _ = client_runtime
    kind = "workbuddy" if scenario == "wrong_client" else "antigravity"
    network = Network()
    monkeypatch.setattr(OpenAlex, "resolve", lambda self, seed: network.resolve("W10"))
    monkeypatch.setattr(OpenAlex, "neighbors", lambda self, *a: network.neighbors(*a))
    runs = []
    error = 'Encountered error in tool validation: unknown tool: "call_mcp_tool"'

    def runner(turn):
        runs.append(turn.session)
        turn.on_session("test-thread")
        if len(runs) == 1:
            return "ready"
        if scenario == "other_error":
            return "Permission denied"
        if (
            len(runs) == 2 and scenario != "already_queried"
        ) or scenario == "permanent":
            turn.on_delta(error)
            return error
        assert "ZRA_CITATION_TASK" not in turn.mcp["env"]
        return "model response"

    monkeypatch.setitem(client_workspace.RUNNERS, kind, runner)
    cid = rt.store.create_conversation()
    for q in ("你好", "谁引用了 W10？"):
        tid = rt.chat.start(
            cid,
            TaskInput(
                question=q,
                request_id=str(uuid.uuid4()),
                scope={"mode": "all"},
                agent_backend=kind,
            ),
        )["task_id"]
        task = finish(rt, tid)
    assert runs == [None] + ["test-thread"] * attempts
    assert task["status"] == "completed" and not network.calls
    assert task["result"] == {
        "already_queried": "model response",
        "other_error": "Permission denied",
    }.get(scenario, error)
