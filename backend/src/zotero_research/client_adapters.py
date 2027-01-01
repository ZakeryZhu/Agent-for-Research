"""Official client interfaces: Codex app-server, Claude CLI and Antigravity ACP."""

from dataclasses import dataclass, field
import json
from pathlib import Path
import subprocess
import threading
import time
from typing import Any, Callable
import uuid

from . import VERSION, workbuddy
from .client_process import (
    ClientCancelled,
    ClientError,
    JsonProcess,
    RequestIds,
    client_environment,
)
from .client_cleanup import finish_acp, interrupt_claude
from .client_codex_text import CodexText
from .client_permissions import TurnPermissions, requires_review
from .client_native import Forward, FOLLOW, codex_options, stream_flags, verify_codex
from .client_links import pipe
from .client_requests import TurnDecisions
from .client_interaction import (
    acp_permission,
    claude_request,
    codex_request,
    elicitation,
    merge_acp_call,
)
from .client_visibility import agy_profile, harness_patch, stream_args
from .client_models import (
    acp_models,
    acp_option,
    acp_values,
    claude_control,
    claude_models,
    clean,
    codex_models,
)


@dataclass
class ClientTurn:
    executable: str
    cwd: Path
    model: str
    session: str | None
    mcp: dict
    prompt: str
    cancelled: threading.Event
    on_delta: Callable[[str], None]
    on_session: Callable[[str], None]
    on_status: Callable[[str], None]
    effort: str = ""
    chat_title: str = field(default="", kw_only=True)
    show_thread: bool = field(default=True, kw_only=True)
    archived_by_plugin: bool = field(default=False, kw_only=True)
    on_archive: Callable[[str, bool], None] | None = field(default=None, kw_only=True)
    on_usage: Callable[[str, str], None] | None = None
    on_request: Callable[[dict], dict] | None = None
    on_tokens: Callable[[dict], None] | None = None
    fork_from: tuple[str, str] | None = field(default=None, kw_only=True)
    save_turn: Callable[[str, str], None] | None = field(default=None, kw_only=True)
    account_usage: Callable[[str, dict], dict] | None = field(
        default=None, kw_only=True
    )
    permissions: TurnPermissions | Forward = field(default_factory=TurnPermissions)
    on_flush: Callable[[bool], None] = field(default=lambda force: None)
    on_replace: Callable[[str], None] | None = None
    on_cleanup_warning: Callable[[str], None] | None = None
    check_policy: Callable[[], None] | None = None

    live_pipe: Any = field(init=False, default=None, repr=False, compare=False)
    live_slot: tuple | None = field(init=False, default=None, repr=False, compare=False)
    current_task: str = field(init=False, default="", repr=False, compare=False)

    native_mode: str = field(default=FOLLOW, kw_only=True)
    _using_tool: bool = field(default=False, init=False)
    _decisions: TurnDecisions = field(default_factory=TurnDecisions, init=False)
    _disconnected: threading.Event | None = field(default=None, init=False)
    _incoming: RequestIds | None = field(default=None, init=False)
    on_question: Callable[[dict], Callable] | None = field(default=None, kw_only=True)
    wb_browser: bool = field(default=False, init=False)
    wb_browser_connected: bool = field(default=False, init=False)
    wb_pending: dict = field(default_factory=dict, init=False)
    wb_tabs: set[tuple[int, int]] = field(default_factory=set, init=False)
    reading: object | None = field(default=None, init=False)

    def __post_init__(self):
        self.permissions.refused = self._decisions.refused

    def ensure_active(self):
        if self.cancelled.is_set():
            raise ClientCancelled()
        if self._disconnected is not None and self._disconnected.is_set():
            raise ClientError("客户端连接已断开，请重试。")
        if self._incoming:
            self._incoming.check()
        if self.check_policy:
            self.check_policy()

    def tool_status(self, text: str):
        self.on_flush(True)
        self._using_tool = True
        self.on_status(text)

    def text(self, text: str, *, replace: bool = False):
        if self._using_tool:
            self.on_status("正在生成回答…")
            self._using_tool = False
        if replace and self.on_replace:
            self.on_replace(text)
        else:
            self.on_delta(text)

    def attach(self, process: JsonProcess) -> None:
        # Also flush a short final burst if a client goes silent without a
        # block-end event. Run on the producer thread, never after completion.
        last_check = 0.0

        def tick():
            nonlocal last_check
            self.on_flush(False)
            if self.check_policy and time.monotonic() - last_check > 0.25:
                self.check_policy()
                last_check = time.monotonic()

        self._disconnected = getattr(process, "disconnected", None)
        self._incoming = getattr(process, "incoming", None)
        process.before_reply = self.ensure_active
        process.on_tick = tick

    def ask(self, request: dict) -> dict:
        self.on_flush(True)
        self.ensure_active()
        if not self.on_request:
            raise ClientError("客户端需要确认，请在 Zotero 中继续。")
        if isinstance(self.permissions, Forward):
            answer = self.on_request(
                {k: v for k, v in request.items() if k != "_operation"}
            )
        else:
            answer = self._decisions.ask(self.on_request, request)
        self.ensure_active()
        return answer

    def report(self, model, effort) -> None:
        if self.on_usage and (clean(model) or clean(effort)):
            self.on_usage(clean(model), clean(effort))


def initialize_codex(process: JsonProcess) -> dict:
    process.request(
        "initialize",
        {
            "clientInfo": {
                "name": "agent_for_research",
                "title": "Agent for Research",
                "version": VERSION,
            },
            "capabilities": {"experimentalApi": True},
        },
    )
    process.notify("initialized", {})
    account = process.request("account/read", {"refreshToken": False}).get("account")
    if not account:
        raise ClientError("Codex 尚未登录，请在本地客户端设置中点击登录。")
    return account


def run_codex(turn: ClientTurn) -> str:
    from . import codex_desktop, codex_dialogs

    command, owner = codex_desktop.command(turn.executable, turn)
    with pipe(turn, JsonProcess, command) as process:
        turn.attach(process)
        reused = getattr(process, "afr_reused", False)
        if not reused:
            initialize_codex(process)
        items: dict = {}
        options = codex_options(turn.native_mode)
        params: dict = {"cwd": str(turn.cwd), **options}
        if turn.model:
            params["model"] = turn.model
        if turn.effort:
            params["config"] = {"model_reasoning_effort": turn.effort}
        response = codex_desktop.open_thread(process, turn, params, owner)
        verify_codex(response, options)
        session = response["thread"]["id"]
        process.afr_result = {
            **{
                k: response[k]
                for k in (*options, "model", "reasoningEffort")
                if k in response
            },
            "thread": {"id": session},
        }
        if turn.session and turn.archived_by_plugin and turn.on_archive:
            turn.on_archive(session, False)
        turn.on_session(session)
        if turn.chat_title and not turn.session:
            try:
                process.request(
                    "thread/name/set",
                    {"threadId": session, "name": turn.chat_title},
                    timeout=8,
                )
            except ClientError:
                turn.on_status("Codex 无法设置会话标题。")
        actual_model = response.get("model")
        actual_effort = response.get("reasoningEffort")
        turn.report(actual_model, actual_effort)
        # Codex owns MCP startup and reports individual tool failures. A
        # missing optional tool must not prevent the user's turn from starting.
        turn.on_status("已连接 Codex，正在生成回答…")
        text = CodexText(turn)
        terminal = None
        turn_id = ""
        dialogs = codex_dialogs.Dialogs(session)

        def notice(message):
            nonlocal actual_model, actual_effort, turn_id, terminal
            method, values = message.get("method"), message.get("params", {})
            if values.get("threadId") not in (None, session):
                return
            if method == "turn/started" and not turn_id:
                turn_id = values["turn"]["id"]
            if turn_id and values.get("turnId") not in (None, turn_id):
                return
            if method == codex_dialogs.PROMPT:
                if terminal is None:
                    dialogs.handle(message, turn, process, permission)
                return
            if method in {"item/started", "item/completed"}:
                codex_desktop.record_command(process, values, turn_id)
                item = values["item"]
                if item.get("id"):
                    items[item["id"]] = item
            if method == "thread/tokenUsage/updated" and turn.on_tokens:
                snapshot = values.get("tokenUsage") or {}
                total = (
                    turn.account_usage(session, snapshot)
                    if turn.account_usage
                    else snapshot.get("total") or {}
                )
                turn.on_tokens(
                    {
                        "session": "codex:" + session,
                        "usage": {
                            "input_tokens": total.get("inputTokens"),
                            "output_tokens": total.get("outputTokens"),
                        },
                        "cached_tokens": total.get("cachedInputTokens"),
                    }
                )
            if method == "thread/settings/updated":
                settings = values.get("threadSettings", {})
                actual_model = settings.get("model", actual_model)
                actual_effort = settings.get("effort", actual_effort)
                turn.report(actual_model, actual_effort)
            elif method == "model/rerouted":
                actual_model = values.get("toModel")
                turn.report(actual_model, actual_effort)
            elif method == "item/agentMessage/delta":
                text.delta(values)
            elif method == "item/completed":
                if values["item"].get("type") == "agentMessage":
                    text.complete(values["item"])
                    if values.get("threadId") == session:
                        dialogs.question(values)
                turn.on_flush(True)
            elif method == "turn/completed":
                if not turn_id or values["turn"].get("id") in (None, turn_id):
                    terminal = values["turn"].get("status", "failed")
            elif method == "item/started":
                item = values["item"]
                if item.get("type") == "mcpToolCall":
                    turn.tool_status(codex_dialogs.tool_progress(item))
                elif item.get("type") == "webSearch":
                    turn.tool_status("客户端正在联网检索…")
                elif item.get("type") == "commandExecution":
                    turn.tool_status("客户端正在执行命令…")

        def permission(message):
            values = message.get("params", {})
            if (
                terminal is not None
                or not isinstance(values, dict)
                or values.get("threadId") not in (None, session)
                or (turn_id and values.get("turnId") not in (None, turn_id))
            ):
                return {"error": {"code": -32602, "message": "Inactive turn"}}
            return codex_request(message, turn.ask, items, turn.permissions)

        process.notification = notice
        process.server_request = permission
        if turn._incoming:
            turn._incoming.dialogs = dialogs
        previous_tick = process.on_tick

        def update_dialogs():
            if previous_tick:
                previous_tick()
            if terminal is None:
                dialogs.tick(turn, process)

        process.on_tick = update_dialogs
        try:
            response = process.request(
                "turn/start",
                {
                    "threadId": session,
                    **codex_desktop.turn_options(turn),
                    **({"effort": turn.effort} if turn.effort else {}),
                    "input": [
                        {"type": "text", "text": turn.prompt, "text_elements": []}
                    ],
                },
            )
            turn_id = response["turn"]["id"]
            if turn.save_turn:
                turn.save_turn(session, turn_id)
            dialogs.start(turn_id, notice)
            deadline = time.monotonic() + 1800
            while terminal is None:
                process.dispatch(process.receive(deadline))
        finally:
            process.on_tick = previous_tick
            dialogs.close()
            if turn._incoming:
                turn._incoming.dialogs = None
            codex_desktop.finish(process, turn, session, turn_id, terminal)
            turn.on_flush(True)
        if terminal != "completed":
            raise ClientError("Codex 本轮未完成，请检查客户端用量、模型或连接状态。")
        if not turn.show_thread:
            try:
                process.request("thread/archive", {"threadId": session}, timeout=15)
                if turn.on_archive:
                    turn.on_archive(session, True)
            except ClientError:
                turn.on_status("无法将本轮 Codex 会话归档。")
        return text.answer or text.partial


def run_claude(turn: ClientTurn) -> str:
    session = turn.session or str(uuid.uuid4())
    command = [
        turn.executable,
        "--print",
        "--output-format",
        "stream-json",
        "--input-format",
        "stream-json",
        "--verbose",
        "--include-partial-messages",
        "--mcp-config",
        json.dumps({"mcpServers": {"agent_for_research": turn.mcp}}),
        "--permission-prompt-tool",
        "stdio",
        *stream_flags("claude", turn.native_mode),
        *stream_args(session, resume=bool(turn.session), visible=turn.show_thread),
    ]
    if turn.model:
        command.extend(["--model", turn.model])
    if turn.effort:
        command.extend(["--effort", turn.effort])
    with pipe(turn, JsonProcess, command) as process:
        turn.attach(process)
        actual_model = actual_effort = ""
        if not getattr(process, "afr_reused", False):
            claude_control(process, "initialize")
            claude_control(process, "get_settings")
        process.send(
            {
                "type": "user",
                "session_id": session,
                "parent_tool_use_id": None,
                "message": {"role": "user", "content": turn.prompt},
            }
        )
        # Keep stdin open for native approval and AskUserQuestion responses.
        deadline = time.monotonic() + 1800
        finished = False
        try:
            while True:
                message = process.receive(deadline)
                kind = message.get("type")
                if kind == "control_request":
                    turn.ensure_active()
                    response = claude_request(message, turn.ask, turn.permissions)
                    turn.ensure_active()
                    process.send(response)
                elif kind == "control_response":
                    envelope = message.get("response", {})
                    if envelope.get("request_id") == "zra-get_settings":
                        applied = (envelope.get("response") or {}).get("applied") or {}
                        actual_model = actual_model or clean(applied.get("model"))
                        actual_effort = clean(applied.get("effort"))
                        turn.report(actual_model, actual_effort)
                elif kind == "system" and message.get("subtype") == "init":
                    if any(
                        "agent_for_research" in str(error)
                        for error in message.get("mcp_server_errors") or []
                    ):
                        raise ClientError("Claude Code 未能加载科研工具，请检查连接。")
                    turn.on_session(message.get("session_id", session))
                    actual_model = clean(message.get("model")) or actual_model
                    actual_effort = clean(message.get("effort")) or actual_effort
                    turn.report(actual_model, actual_effort)
                elif kind == "assistant" and not message.get("parent_tool_use_id"):
                    turn.on_flush(True)
                    for part in message.get("message", {}).get("content", []):
                        if part.get("type") == "tool_use":
                            turn.tool_status(
                                "客户端正在联网检索…"
                                if part.get("name") in {"WebSearch", "WebFetch"}
                                else "客户端正在调用工具…"
                            )
                    model = clean(message.get("message", {}).get("model"))
                    if model and not model.startswith("<"):
                        actual_model = model
                        turn.report(actual_model, actual_effort)
                elif kind == "stream_event":
                    event = message.get("event", {})
                    if event.get("type") in {"content_block_stop", "message_stop"}:
                        turn.on_flush(True)
                    delta = event.get("delta", {})
                    if delta.get("type") == "text_delta":
                        turn.text(delta.get("text", ""))
                elif kind == "result":
                    finished = True
                    if message.get("is_error") or message.get("subtype") != "success":
                        if "not logged in" in str(message.get("result", "")).casefold():
                            raise ClientError(
                                "Claude Code 尚未登录，请点击“登录 Claude Code”。"
                            )
                        raise ClientError(
                            "Claude Code 本轮未完成，请检查客户端登录、用量或模型。"
                        )
                    turn.on_session(message.get("session_id", session))
                    return str(message.get("result") or "")
        finally:
            if not finished:
                interrupt_claude(process)
            turn.on_flush(True)


def initialize_acp(process: JsonProcess) -> dict:
    return process.request(
        "initialize",
        {
            "protocolVersion": 1,
            "clientInfo": {
                "name": "agent-for-research",
                "title": "Agent for Research",
                "version": VERSION,
            },
            "clientCapabilities": {
                # These describe editor-host endpoints, not agent-native tools.
                # Zotero is not a filesystem editor or terminal host.
                "fs": {"readTextFile": False, "writeTextFile": False},
                "terminal": False,
                "elicitation": {"form": {}},
            },
        },
    )


def acp_command(kind: str, executable: str, cwd: Path, visible: bool) -> list[str]:
    if kind == "deepseek":
        from .client_harness import command

        args = ["acp"]
        if not visible:
            args.extend(["--patch", harness_patch(cwd)])
        return command(executable, *args)
    cmd = [executable, "acp"]
    if not visible:
        cmd.extend(["--app-data-dir", agy_profile(cwd)])
    return cmd


def run_antigravity(turn: ClientTurn) -> str:
    cmd = acp_command("antigravity", turn.executable, turn.cwd, turn.show_thread)
    if turn.native_mode == "turbo":
        cmd.append("--dangerously-skip-permissions")
    return run_acp(turn, cmd)


def run_deepseek(turn: ClientTurn) -> str:
    cmd = acp_command("deepseek", turn.executable, turn.cwd, turn.show_thread)
    env = None
    if turn.native_mode != FOLLOW:
        env = client_environment(cmd[0])
        env["DSH_PERMISSION_MODE"] = turn.native_mode
    return run_acp(turn, cmd, env=env)


def run_acp(turn: ClientTurn, command: list[str], *, env=None) -> str:
    with pipe(turn, JsonProcess, command, env=env) as process:
        turn.attach(process)
        reused = getattr(process, "afr_reused", False)
        if not reused:
            process.afr_caps = initialize_acp(process).get("agentCapabilities", {})
        caps = process.afr_caps
        mcp = {
            **turn.mcp,
            "name": "agent_for_research",
            "env": [
                {"name": k, "value": v} for k, v in turn.mcp.get("env", {}).items()
            ],
        }
        params = {"cwd": str(turn.cwd), "mcpServers": [mcp]}
        if reused:
            response = process.afr_result
            session = turn.session
        elif turn.session:
            if "resume" in caps.get("sessionCapabilities", {}):
                method = "session/resume"
            elif caps.get("loadSession"):
                method = "session/load"
            else:
                raise ClientError("此客户端版本不支持会话续接，请升级客户端。")
            response = process.request(method, {**params, "sessionId": turn.session})
            session = turn.session
        else:
            response = process.request("session/new", params)
            session = response["sessionId"]
        if not session:
            raise ClientError("客户端未返回会话标识。")
        pending = False
        try:
            turn.on_session(session)

            def configure(option, value):
                allowed = acp_values(option)
                if not option or (
                    allowed and value not in {v["value"] for v in allowed}
                ):
                    raise ClientError("此客户端未提供该选项，请刷新模型列表后重试。")
                changed = process.request(
                    "session/set_config_option",
                    {"sessionId": session, "configId": option["id"], "value": value},
                )
                if "configOptions" in changed:
                    response["configOptions"] = changed["configOptions"]
                else:
                    option.pop("currentValue", None)

            if not reused and turn.native_mode == "request-review":
                ids = {
                    x["id"]
                    for x in (response.get("modes") or {}).get("availableModes", [])
                }
                if "default" in ids:
                    process.request(
                        "session/set_mode", {"sessionId": session, "modeId": "default"}
                    )
                else:
                    configure(
                        next(
                            (
                                opt
                                for opt in response.get("configOptions", [])
                                if opt["id"] == "mode"
                            ),
                            {},
                        ),
                        "default",
                    )
            if turn.model and not reused:
                option = acp_option(response, "model")
                if option:
                    configure(option, turn.model)
                elif response.get("models"):
                    process.request(
                        "session/set_model",
                        {"sessionId": session, "modelId": turn.model},
                    )
                    response["models"]["currentModelId"] = turn.model
                else:
                    raise ClientError(
                        "此客户端版本未提供模型选择接口，请留空以使用客户端默认模型。"
                    )
            if turn.effort and not reused:
                configure(acp_option(response, "effort"), turn.effort)
            process.afr_result = response

            def report_config():
                current = acp_models(response)
                turn.report(current["default_model"], current["default_effort"])

            report_config()
            parts: list[str] = []
            tool_calls: dict = {}

            def notice(message):
                values = message.get("params", {})
                if (
                    message.get("method") != "session/update"
                    or values.get("sessionId") != session
                ):
                    return
                update = values.get("update", {})
                if update.get("sessionUpdate") == "config_option_update":
                    response["configOptions"] = update.get("configOptions", [])
                    report_config()
                elif update.get("sessionUpdate") == "agent_message_chunk":
                    content = update.get("content", {})
                    if content.get("type") == "text":
                        text = content.get("text", "")
                        parts.append(text)
                        turn.text(text)
                elif update.get("sessionUpdate") in {"tool_call", "tool_call_update"}:
                    key = update.get("toolCallId")
                    if not isinstance(key, str) or not key.strip():
                        return
                    tool_calls[key] = merge_acp_call(tool_calls.get(key, {}), update)
                    turn.tool_status(
                        "客户端正在联网检索…"
                        if str(tool_calls[key].get("title", "")).lower()
                        in {"web_search", "web_fetch"}
                        else "客户端正在调用工具…"
                    )

            def permission(message):
                params = message.get("params", {})
                if not isinstance(params, dict):
                    return {"error": {"code": -32602, "message": "Invalid parameters"}}
                if params.get("sessionId") not in (None, session):
                    return {"error": {"code": -32602, "message": "Unknown session"}}
                if message.get("method") == "session/request_permission":
                    if requires_review(message):
                        params = {**params, "requiresHumanApproval": True}
                    return acp_permission(
                        params, turn.ask, tool_calls, turn.permissions
                    )
                if (
                    message.get("method") == "elicitation/create"
                    and params.get("mode") == "form"
                ):
                    return {"result": elicitation(turn.ask, params)}
                return {
                    "error": {
                        "code": -32601,
                        "message": "Unsupported client request",
                    }
                }

            process.notification = notice
            process.server_request = permission
            pending = True
            result = process.request(
                "session/prompt",
                {
                    "sessionId": session,
                    "prompt": [{"type": "text", "text": turn.prompt}],
                },
                timeout=1800,
            )
            pending = False
            if result.get("stopReason") != "end_turn":
                raise ClientError("客户端本轮未完成，请检查用量和连接状态。")
            return "".join(parts)
        finally:
            if pending or not getattr(turn, "live_slot", None):
                finish_acp(process, session, caps, pending)
            else:
                process.afr_close = lambda: finish_acp(process, session, caps, False)
            turn.on_flush(True)


RUNNERS = {
    "codex": run_codex,
    "claude": run_claude,
    "antigravity": run_antigravity,
    "deepseek": run_deepseek,
    "workbuddy": workbuddy.run,
}


def probe(kind: str, executable: str, cwd: Path) -> dict:
    if kind == "workbuddy":
        return workbuddy.probe(executable, cwd)
    cancelled = threading.Event()
    if kind == "codex":
        from . import codex_desktop

        # Save checks the same desktop server that will receive the chat.
        command, owner = codex_desktop.command(executable)
        with JsonProcess(command, cwd, cancelled) as process:
            account = initialize_codex(process)
            codex_desktop.verify_owner(process, owner)
            return {
                "ready": True,
                "authentication": account.get("type"),
                **codex_models(process, cwd),
            }
    if kind == "claude":
        result = subprocess.run(
            [executable, "auth", "status"],
            cwd=cwd,
            env=client_environment(),
            capture_output=True,
            timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            status = json.loads(result.stdout)
        except ValueError:
            raise ClientError(
                "无法读取 Claude Code 登录状态，请升级客户端后重试。"
            ) from None
        if result.returncode or not status.get("loggedIn"):
            return {
                "ready": False,
                "message": "Claude Code 尚未登录，请点击“登录 Claude Code”。",
                **claude_models(executable, cwd),
            }
        return {
            "ready": True,
            "authentication": status.get("authMethod"),
            **claude_models(executable, cwd),
        }
    # Both ACP clients create a session when the model list is probed.
    # Never put these blank settings checks into the user's regular list.
    launch = acp_command(kind, executable, cwd, False)
    with JsonProcess(launch, cwd, cancelled) as process:
        initialized = initialize_acp(process)
        session = process.request(
            "session/new", {"cwd": str(cwd), "mcpServers": []}, timeout=20
        )
        if session.get("sessionId"):
            finish_acp(
                process,
                session["sessionId"],
                initialized.get("agentCapabilities", {}),
                False,
            )
        return {
            "ready": True,
            "authentication": "client",
            **acp_models(session),
        }
