"""Protocol transcripts cover new/resumed turns, cancellation and permissions."""

import io
import threading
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
        self.counter = 0

    def request(self, method, params, **kwargs):
        self.counter += 1
        self.calls.append((method, params))
        response = self.on_request(method, params)
        if method == "server/diagnostics" and "process" not in response:
            return {"process": {"id": 301}}
        return response

    def receive(self, deadline):
        value = self.messages.pop(0)
        if isinstance(value, Exception):
            raise value
        return value

    def drain(self, finished, timeout=1.5):
        while self.messages:
            if finished(self.receive(None)):
                return True
        return False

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
    from zotero_research import codex_host

    monkeypatch.setattr(
        codex_host, "connect", lambda cli, turn: (tmp_path / "socket", 301)
    )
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
    reports = []
    tokens = []
    turn.on_tokens = tokens.append
    turn.model = "preferred"
    turn.effort = "high"
    turn.on_usage = lambda m, e: reports.append((m, e))

    def request(method, params):
        if method == "account/read":
            return {"account": {"type": "chatgpt"}}
        if method == "config/read":
            return {
                "config": {
                    "approval_policy": "on-request",
                    "sandbox_mode": "workspace-write",
                    "developer_instructions": "Personal client instructions",
                }
            }
        if method == "thread/read":
            return {
                "thread": {
                    "id": "saved-thread",
                    "cwd": str(turn.cwd),
                    "status": {"type": "idle"},
                }
            }
        if method == "thread/queue/list":
            return {"data": []}
        if method.startswith("thread/"):
            return {
                "thread": {"id": "saved-thread"},
                "model": "resolved",
                "reasoningEffort": "high",
            }
        if method == "turn/start":
            return {"turn": {"id": "turn-1"}}
        if method == "mcpServerStatus/list":
            pytest.fail("A missing research server must not block a normal turn")
        return {}

    process.on_request = request
    process.messages = [
        {
            "method": "thread/tokenUsage/updated",
            "params": {
                "threadId": "saved-thread",
                "tokenUsage": {
                    "total": {
                        "inputTokens": 1000,
                        "outputTokens": 40,
                        "cachedInputTokens": 800,
                    }
                },
            },
        },
        {
            "method": "model/rerouted",
            "params": {"threadId": "saved-thread", "toModel": "fallback"},
        },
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
    assert reports == [("resolved", "high"), ("fallback", "high")]
    assert tokens == [
        {
            "session": "codex:saved-thread",
            "usage": {"input_tokens": 1000, "output_tokens": 40},
            "cached_tokens": 800,
        }
    ]
    assert dict(process.calls)["turn/start"]["effort"] == "high"
    assert deltas == ["回答"] and sessions == ["saved-thread"] and process.closed
    args = dict(process.calls)["thread/resume" if resumed else "thread/start"]
    assert args["model"] == "preferred"
    assert args["config"]["model_reasoning_effort"] == "high"
    assert "developerInstructions" not in args
    assert "thread/inject_items" not in dict(process.calls)
    assert "approvalPolicy" not in args and "sandbox" not in args
    assert "proxy" in commands[0] and "--stdio" not in commands[0]
    assert set(args["config"]["mcp_servers"]) == {"agent_for_research"}
    assert args["config"]["mcp_servers"]["agent_for_research"]["enabled"]
    assert "mcpServerStatus/list" not in dict(process.calls)


def test_codex_cancellation_interrupts_and_closes(transport):
    process, turn, _, _, _ = transport
    process.on_request = lambda method, params: {
        "account": {"type": "chatgpt"},
        "thread": {"id": "t"},
        "turn": {"id": "v"},
    }
    process.messages = [ClientCancelled()]
    with pytest.raises(ClientCancelled):
        adapters.run_codex(turn)
    assert dict(process.calls)["turn/interrupt"] == {"threadId": "t", "turnId": "v"}
    assert process.closed


def test_codex_preserves_client_config_and_inherited_servers(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text(
        '[mcp_servers.private]\ncommand="private"\n', encoding="utf-8"
    )
    from zotero_research import codex_desktop, codex_host

    monkeypatch.setattr(codex_host, "connect", lambda cli, turn: (tmp_path / "sock", 1))
    command, _ = codex_desktop.command("codex")
    assert command[-3:] == ["proxy", "codex", str(tmp_path / "sock")]
    assert not any("mcp_servers" in arg for arg in command)
    assert (tmp_path / "config.toml").read_text().startswith("[mcp_servers.private]")


@pytest.mark.parametrize("resumed", [False, True])
def test_claude_preserves_native_tools_settings_and_stream(transport, resumed):
    process, turn, commands, deltas, sessions = transport
    reports = []
    turn.on_usage = lambda m, e: reports.append((m, e))
    turn.model = "opus"
    turn.effort = "high"
    turn.session = "saved" if resumed else None
    process.messages = [
        {
            "type": "control_response",
            "response": {
                "request_id": "zra-get_settings",
                "response": {"applied": {"model": "opus", "effort": "medium"}},
            },
        },
        {"type": "system", "subtype": "init", "session_id": "saved", "model": "opus"},
        {"type": "assistant", "message": {"model": "resolved-opus"}},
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
    assert "--tools" not in args and "--permission-mode" not in args
    assert "--setting-sources" not in args and "--settings" not in args
    assert "--system-prompt" not in args and "--allowedTools" not in args
    assert args[args.index("--permission-prompt-tool") + 1] == "stdio"
    assert ("--resume" if resumed else "--session-id") in args
    assert "--strict-mcp-config" not in args and not process.process.stdin.closed
    assert process.sent[-1]["message"]["content"] == "中文问题"
    assert args[args.index("--effort") + 1] == "high"
    assert args[args.index("--model") + 1] == "opus"
    assert reports[-1] == ("resolved-opus", "medium")
    assert deltas == ["回答"] and sessions[-1] == "saved" and process.closed


def test_claude_login_error_is_not_a_tool_denial(transport):
    process, turn, _, _, _ = transport
    process.messages = [
        {"type": "result", "is_error": True, "result": "Not logged in. secret"}
    ]
    with pytest.raises(ClientError, match="尚未登录") as error:
        adapters.run_claude(turn)
    assert "secret" not in str(error.value)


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


@pytest.mark.parametrize("client", ["antigravity", "deepseek"])
@pytest.mark.parametrize("resume_capability", ["new", "resume", "load"])
def test_acp_session_stream_permissions_and_replay(
    transport, resume_capability, client
):
    process, turn, _, deltas, sessions = transport
    turn.session = None if resume_capability == "new" else "saved"
    turn.model = "gemini-test"
    turn.effort = "high"
    reports = []
    turn.on_usage = lambda model, level: reports.append((model, level))
    rejected = []
    approvals = []

    def choose(request):
        approvals.append(request)
        return {"option": "yes", "answers": {}}

    turn.on_request = choose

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
                "modes": {
                    "availableModes": [{"id": "plan"}, {"id": "agent"}],
                    "currentModeId": "agent",
                },
                "configOptions": [
                    {"id": "model", "category": "model", "currentValue": "previous"}
                ],
            }
        if method == "session/set_config_option":
            assert (
                params["value"]
                == {"model": "gemini-test", "thinking": "high"}[params["configId"]]
            )
            return {
                "configOptions": [
                    {"id": "model", "category": "model", "currentValue": "gemini-test"},
                    {
                        "id": "thinking",
                        "category": "thought_level",
                        "currentValue": "high"
                        if params["configId"] == "thinking"
                        else "low",
                        "options": [{"value": "low"}, {"value": "high"}],
                    },
                ]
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
    assert adapters.RUNNERS[client](turn) == "新回答"
    assert reports == [("gemini-test", "high")]
    assert deltas == ["新回答"] and sessions == ["saved"]
    assert (
        process.calls[1][0]
        == "session/"
        + {"new": "new", "resume": "resume", "load": "load"}[resume_capability]
    )
    assert [r["result"]["outcome"]["outcome"] for r in rejected] == [
        "selected",
        "selected",
        "selected",
        "selected",
    ]
    # Even a qualified read title has no verified arguments in this trace.
    assert len(approvals) == 4
    assert not any(method == "session/set_mode" for method, _ in process.calls)
    assert process.closed


def test_catalog_defaults_and_model_specific_efforts():
    process = Transcript()
    process.on_request = lambda method, params: {
        "model/list": {
            "data": [
                {"model": "listed", "isDefault": True},
                {
                    "model": "chosen",
                    "supportedReasoningEfforts": [{"reasoningEffort": "high"}],
                },
            ]
        },
        "config/read": {
            "config": {"model": "chosen", "model_reasoning_effort": "high"}
        },
    }[method]
    catalog = adapters.codex_models(process, ".")
    assert catalog["default_model"] == "chosen"
    assert catalog["default_effort"] == "high"
    assert catalog["models"][0]["efforts"] == []
    assert catalog["models"][1]["efforts"] == ["high"]
    acp = adapters.acp_models(
        {
            "configOptions": [
                {
                    "category": "model",
                    "id": "engine",
                    "options": [
                        {
                            "group": "Group",
                            "options": [{"value": "demo", "name": "Demo"}],
                        }
                    ],
                    "currentValue": "demo",
                },
                {
                    "category": "mode",
                    "id": "mode",
                    "options": [{"value": "plan"}],
                    "currentValue": "plan",
                },
            ]
        }
    )
    assert acp["models"][0]["id"] == "demo" and not acp["efforts"]
    assert acp["default_effort"] == ""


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


def codex_transcript(process, *, plugin="unified-computer-use@openai-bundled", fail=""):
    def request(method, params):
        if method == "mcpServerStatus/list":
            desktop = params["serverName"] == "cua_repl"
            names = ("js", "turn_ended", "js_reset") if desktop else ()
            return {
                "data": [
                    {
                        "name": params["serverName"],
                        "environmentId": "local",
                        "pluginId": plugin if desktop else None,
                        "tools": {name: {"name": name} for name in names},
                    }
                ]
            }
        if method == "mcpServer/tool/call":
            assert not process.closed
            assert params["server"] == "cua_repl" and params["environmentId"] == "local"
            assert params["threadId"] == "session"
            assert "error" in process.server_request(
                {"method": "item/commandExecution/requestApproval"}
            )
            if fail == params["tool"]:
                raise ClientError("private diagnostic")
            return {"content": [], "isError": fail == "isError"}
        return {
            "account/read": {"account": {"type": "chatgpt"}},
            "thread/start": {"thread": {"id": "session"}},
            "turn/start": {"turn": {"id": "current"}},
        }.get(method, {})

    process.on_request = request


def codex_event(method, **values):
    return {
        "method": method,
        "params": {"threadId": "session", "turnId": "current", **values},
    }


def completed_text(key, phase, text):
    return codex_event(
        "item/completed",
        item={"id": key, "type": "agentMessage", "phase": phase, "text": text},
    )


def codex_end(status="completed"):
    return codex_event("turn/completed", turn={"status": status, "id": "current"})


def test_codex_progress_tail_corrections_and_browser_markers(transport):
    process, turn, _, _, _ = transport
    codex_transcript(process)
    snapshots, visible = [], [""]
    turn.on_delta = lambda s: visible.append(visible[-1] + s)
    turn.on_replace = visible.append
    turn.on_flush = lambda force: snapshots.append(visible[-1]) if force else None
    marker = '::browser-complete{title="Read browser page"}'
    process.messages = [
        codex_event("item/agentMessage/delta", itemId="a", delta="正在查"),
        completed_text("a", "commentary", "正在查询。"),
        codex_event("item/started", item={"type": "webSearch"}),
        codex_event("item/agentMessage/delta", itemId="b", delta=marker[:4]),
        codex_event("item/agentMessage/delta", itemId="b", delta=marker[4:]),
        completed_text("b", "commentary", marker),
        completed_text("p", "partial_answer", "第一点。"),
        codex_event("item/agentMessage/delta", itemId="c", delta="第二天"),
        completed_text("c", "final_answer", "第二点。"),
        completed_text("c", "final_answer", "第二点。"),
        codex_end(),
    ]
    assert adapters.run_codex(turn) == "第一点。第二点。"
    assert snapshots[0] == "正在查询。" and snapshots[-1] == "第一点。第二点。"
    assert all("::" not in s for s in visible)
    assert not any(p.get("serverName") == "cua_repl" for _, p in process.calls)


def test_progress_alone_is_not_a_completed_answer(transport):
    process, turn, *_ = transport
    codex_transcript(process)
    process.messages = [completed_text("a", "commentary", "查询中"), codex_end()]
    assert not adapters.run_codex(turn)


@pytest.mark.parametrize("end", ["completed", "failed", "cancel", "timeout"])
def test_desktop_shutdown_is_scoped_and_acknowledged_before_disconnect(transport, end):
    process, turn, *_ = transport
    codex_transcript(process)
    warnings = []
    turn.on_cleanup_warning = warnings.append
    process.messages = [
        codex_event(
            "item/started",
            item={"type": "mcpToolCall", "server": "cua_repl", "tool": "js"},
        ),
        codex_event("turn/completed", turn={"id": "old", "status": "completed"}),
        completed_text("a", "final_answer", "完成。"),
    ]
    if end in ("cancel", "timeout"):
        if end == "cancel":
            turn.cancelled.set()
        process.messages += [
            ClientCancelled() if end == "cancel" else ClientError("timed out"),
            codex_end("interrupted"),
        ]
    else:
        process.messages.append(codex_end(end))
    if end == "completed":
        assert adapters.run_codex(turn) == "完成。"
    else:
        with pytest.raises(ClientCancelled if end == "cancel" else ClientError):
            adapters.run_codex(turn)
    assert turn.cancelled.is_set() == (end == "cancel")
    assert ("turn/interrupt" in dict(process.calls)) == (end in ("cancel", "timeout"))
    assert process.closed and not process.messages and not warnings
    assert "mcpServer/tool/call" not in dict(process.calls)


@pytest.mark.parametrize("failure", ["turn_ended", "js_reset", "isError", "untrusted"])
def test_shared_desktop_never_resets_browser_tools(transport, failure):
    process, turn, *_ = transport
    if failure == "untrusted":
        codex_transcript(process, plugin="other")
    else:
        codex_transcript(process, fail=failure)
    warnings = []
    turn.on_cleanup_warning = warnings.append
    process.messages = [
        codex_event(
            "item/completed",
            item={"type": "mcpToolCall", "server": "cua_repl", "tool": "js"},
        ),
        completed_text("a", "final_answer", "完成。"),
        codex_end(),
    ]
    assert adapters.run_codex(turn) == "完成。"
    assert not warnings
    assert "mcpServer/tool/call" not in dict(process.calls)


def test_codex_probe_shares_desktop_without_starting_a_thread(transport):
    process, turn, commands, _, _ = transport
    codex_transcript(process)
    assert adapters.probe("codex", turn.executable, turn.cwd)["ready"]
    assert (
        len(commands) == 1 and "proxy" in commands[0] and "--stdio" not in commands[0]
    )
    assert "server/diagnostics" in dict(process.calls)
    assert "model/list" in dict(process.calls)
    assert "thread/start" not in dict(process.calls)


def test_foreign_tool_or_turn_never_resets_another_session(transport):
    process, turn, *_ = transport
    codex_transcript(process)
    item = {"type": "mcpToolCall", "server": "cua_repl", "tool": "js"}
    process.messages = [
        codex_event("item/started", threadId="other", item=item),
        codex_event("item/started", turnId="other", item=item),
        codex_event("item/started", item={**item, "pluginId": "third-party"}),
        codex_event("item/started", item={**item, "environmentId": "remote"}),
        completed_text("a", "final_answer", "完成。"),
        codex_end(),
    ]
    assert adapters.run_codex(turn) == "完成。"
    assert not any(
        p.get("serverName") == "cua_repl" or p.get("server") == "cua_repl"
        for _, p in process.calls
    )


@pytest.mark.parametrize("client", ["antigravity", "deepseek"])
@pytest.mark.parametrize("end", ["success", "cancel", "timeout", "provider_failure"])
def test_acp_releases_loaded_session_without_losing_history(transport, client, end):
    process, turn, *_ = transport
    history = []
    turn.on_flush = lambda force: history.append(force)

    def request(method, params):
        if method == "initialize":
            return {"agentCapabilities": {"sessionCapabilities": {"close": {}}}}
        if method == "session/new":
            return {"sessionId": "mine"}
        if method == "session/prompt":

            def update(**data):
                process.notification(
                    {
                        "method": "session/update",
                        "params": {"sessionId": "mine", "update": data},
                    }
                )

            update(
                sessionUpdate="agent_message_chunk",
                content={"type": "text", "text": "完成"},
            )
            update(sessionUpdate="tool_call", toolCallId="q", title="web_search")
            assert history[-1] is True
            if end == "timeout":
                raise ClientError("timeout")
            if end == "cancel":
                raise ClientCancelled()
            return {"stopReason": "end_turn" if end == "success" else "refusal"}
        assert method == "session/close" and params == {"sessionId": "mine"}
        assert not process.closed
        assert (
            process.server_request({"method": "session/request_permission"})["result"][
                "outcome"
            ]["outcome"]
            == "cancelled"
        )
        return {}

    process.on_request = request
    if end == "success":
        assert adapters.RUNNERS[client](turn) == "完成"
    else:
        with pytest.raises(ClientCancelled if end == "cancel" else ClientError):
            adapters.RUNNERS[client](turn)
    assert process.calls[-1][0] == "session/close" and process.closed
    assert bool(process.notices) == (end in ("cancel", "timeout"))


@pytest.mark.parametrize("error", [ClientCancelled(), ClientError("timeout")])
def test_claude_interruption_waits_for_control_response(transport, error):
    process, turn, *_ = transport
    history = []
    turn.on_flush = lambda force: history.append(force)
    process.messages = [
        {"type": "stream_event", "event": {"type": "content_block_stop"}},
        error,
        {"type": "control_response", "response": {"request_id": "zra-interrupt"}},
    ]
    with pytest.raises(type(error)):
        adapters.run_claude(turn)
    assert process.sent[-1]["request"]["subtype"] == "interrupt"
    assert process.closed and not process.messages and history == [True, True]
