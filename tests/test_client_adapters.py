"""Protocol transcripts cover new/resumed turns, cancellation and permissions."""

import io
import threading
import tomllib
from types import SimpleNamespace

import pytest

from zotero_research import client_adapters as adapters
from zotero_research.client_process import ClientCancelled, ClientError


class Transcript:
    def __init__(self):
        self.calls, self.sent, self.notices, self.messages = [], [], [], []
        self.process = SimpleNamespace(stdin=io.BytesIO())
        self.notification = lambda message: None
        self.server_request = lambda message: {"error": {"code": -32601}}
        self.on_request = lambda method, params: {}
        self.closed = False

    def request(self, method, params, **kwargs):
        self.calls.append((method, params))
        return self.on_request(method, params)

    def receive(self, deadline):
        value = self.messages.pop(0)
        if isinstance(value, Exception):
            raise value
        return value

    def dispatch(self, message):
        self.notification(message)

    def notify(self, method, params):
        self.notices.append((method, params))

    def send(self, message):
        self.sent.append(message)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True


@pytest.fixture
def transport(tmp_path, monkeypatch):
    process, commands, deltas, sessions = Transcript(), [], [], []

    def spawn(command, cwd, cancelled):
        commands.append(command)
        return process

    monkeypatch.setattr(adapters, "JsonProcess", spawn)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    turn = adapters.ClientTurn(
        "client",
        tmp_path,
        "",
        None,
        {"command": "python", "args": ["-m", "bridge"], "env": {"UTF8": "1"}},
        "中文问题",
        threading.Event(),
        deltas.append,
        sessions.append,
        lambda text: None,
    )
    return process, turn, commands, deltas, sessions


@pytest.mark.parametrize("resumed", [False, True])
def test_codex_stream_and_session(transport, resumed):
    process, turn, commands, deltas, sessions = transport
    turn.session = "saved-thread" if resumed else None

    def request(method, params):
        if method == "account/read":
            return {"account": {"type": "chatgpt"}}
        if method.startswith("thread/"):
            return {"thread": {"id": "saved-thread"}}
        if method == "turn/start":
            return {"turn": {"id": "turn-1"}}
        if method == "mcpServerStatus/list":
            return {
                "data": [
                    {
                        "name": "agent_for_research",
                        "tools": {name: {"name": name} for name in adapters.TOOLS},
                    }
                ]
            }
        return {}

    process.on_request = request
    process.messages = [
        {
            "method": "item/agentMessage/delta",
            "params": {"threadId": "other", "delta": "wrong"},
        },
        {
            "method": "item/agentMessage/delta",
            "params": {"threadId": "saved-thread", "delta": "回答"},
        },
        {
            "method": "item/completed",
            "params": {"item": {"type": "agentMessage", "text": "回答"}},
        },
        {"method": "turn/completed", "params": {"turn": {"status": "completed"}}},
    ]
    assert adapters.run_codex(turn) == "回答"
    assert deltas == ["回答"] and sessions == ["saved-thread"] and process.closed
    method, args = process.calls[2]
    assert method == ("thread/resume" if resumed else "thread/start")
    assert args["approvalPolicy"] == "never" and args["sandbox"] == "read-only"
    overrides = tomllib.loads("\n".join(commands[0][4::2]))
    assert not overrides["features"]["shell_tool"]
    assert overrides["mcp_servers"]["agent_for_research"]["enabled"]


def test_codex_cancellation_interrupts_and_closes(transport):
    process, turn, _, _, _ = transport
    process.on_request = lambda method, params: {
        "account": {"type": "chatgpt"},
        "thread": {"id": "t"},
        "turn": {"id": "v"},
        "data": [
            {
                "name": "agent_for_research",
                "tools": {name: {"name": name} for name in adapters.TOOLS},
            }
        ],
    }
    process.messages = [ClientCancelled()]
    with pytest.raises(ClientCancelled):
        adapters.run_codex(turn)
    assert process.sent[-1]["method"] == "turn/interrupt" and process.closed


def test_codex_honors_custom_home_and_disables_inherited_servers(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text(
        '[mcp_servers.private]\ncommand="private"\n', encoding="utf-8"
    )
    command = adapters.codex_command("codex")
    config = tomllib.loads("\n".join(command[4::2]))
    assert config["mcp_servers"]["private"]["enabled"] is False


@pytest.mark.parametrize("resumed", [False, True])
def test_claude_only_supplied_tools_and_stream(transport, resumed):
    process, turn, commands, deltas, sessions = transport
    turn.session = "saved" if resumed else None
    process.messages = [
        {"type": "system", "subtype": "init", "session_id": "saved"},
        {
            "type": "stream_event",
            "event": {"delta": {"type": "text_delta", "text": "回答"}},
        },
        {
            "type": "result",
            "subtype": "success",
            "result": "回答",
            "session_id": "saved",
        },
    ]
    assert adapters.run_claude(turn) == "回答"
    args = commands[0]
    assert args[args.index("--tools") + 1] == ""
    assert args[args.index("--permission-mode") + 1] == "dontAsk"
    assert ("--resume" if resumed else "--session-id") in args
    assert "--strict-mcp-config" in args
    assert process.sent[0]["message"]["content"] == "中文问题"
    assert deltas == ["回答"] and sessions[-1] == "saved" and process.closed


def test_claude_failure_is_not_success(transport):
    process, turn, _, _, _ = transport
    process.messages = [
        {
            "type": "result",
            "subtype": "error_during_execution",
            "is_error": True,
            "result": "secret",
        }
    ]
    with pytest.raises(ClientError) as error:
        adapters.run_claude(turn)
    assert "secret" not in str(error.value) and process.closed


@pytest.mark.parametrize("resume_capability", ["new", "resume", "load"])
def test_acp_session_stream_permissions_and_replay(transport, resume_capability):
    process, turn, _, deltas, sessions = transport
    turn.session = None if resume_capability == "new" else "saved"
    turn.model = "gemini-test"
    rejected = []

    def request(method, params):
        if method == "initialize":
            assert not params["clientCapabilities"]["terminal"]
            return {
                "agentCapabilities": {
                    "loadSession": True,
                    "sessionCapabilities": {"resume": {}}
                    if resume_capability == "resume"
                    else {},
                }
            }
        if method in {"session/new", "session/resume", "session/load"}:
            process.notification(
                {
                    "method": "session/update",
                    "params": {
                        "sessionId": "saved",
                        "update": {
                            "sessionUpdate": "agent_message_chunk",
                            "content": {"type": "text", "text": "old history"},
                        },
                    },
                }
            )
            assert params["mcpServers"][0]["env"] == [{"name": "UTF8", "value": "1"}]
            return {
                "sessionId": "saved",
                "configOptions": [{"id": "model", "category": "model"}],
            }
        if method == "session/prompt":
            assert params["prompt"][0]["text"] == "中文问题"
            for title in [
                "write_file",
                "run_command",
                "run_command: agent_for_research document_read",
                "agent_for_research: document_read",
            ]:
                rejected.append(
                    process.server_request(
                        {
                            "method": "session/request_permission",
                            "params": {
                                "toolCall": {"title": title},
                                "options": [{"kind": "allow_once", "optionId": "yes"}],
                            },
                        }
                    )
                )
            process.notification(
                {
                    "method": "session/update",
                    "params": {
                        "sessionId": "saved",
                        "update": {
                            "sessionUpdate": "agent_message_chunk",
                            "content": {"type": "text", "text": "新回答"},
                        },
                    },
                }
            )
            return {"stopReason": "end_turn"}
        return {}

    process.on_request = request
    assert adapters.run_antigravity(turn) == "新回答"
    assert deltas == ["新回答"] and sessions == ["saved"]
    assert (
        process.calls[1][0]
        == "session/"
        + {"new": "new", "resume": "resume", "load": "load"}[resume_capability]
    )
    assert [r["result"]["outcome"]["outcome"] for r in rejected] == [
        "cancelled",
        "cancelled",
        "cancelled",
        "selected",
    ]
    assert process.closed


def test_acp_cancellation_notifies_before_close(transport):
    process, turn, _, _, _ = transport

    def request(method, params):
        if method == "session/prompt":
            raise ClientCancelled()
        return {"sessionId": "saved"}

    process.on_request = request
    with pytest.raises(ClientCancelled):
        adapters.run_antigravity(turn)
    assert process.notices[-1] == ("session/cancel", {"sessionId": "saved"})
    assert process.closed
