"""Official client interfaces: Codex app-server, Claude CLI and Antigravity ACP."""

from dataclasses import dataclass
from contextlib import suppress
import json
import os
from pathlib import Path
import subprocess
import threading
import time
import tomllib
from typing import Callable
import uuid

from . import VERSION
from .client_process import (
    ClientCancelled,
    ClientError,
    JsonProcess,
    client_environment,
)
from .tool_contracts import TOOLS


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


def _toml(value) -> str:
    if isinstance(value, dict):
        return (
            "{"
            + ",".join(json.dumps(k) + "=" + _toml(v) for k, v in value.items())
            + "}"
        )
    return json.dumps(value, ensure_ascii=False)


def codex_command(executable: str, mcp: dict | None = None) -> list[str]:
    config: dict = {
        "approval_policy": "never",
        "sandbox_mode": "read-only",
        "web_search": "disabled",
        "agents": {"enabled": False},
        "tools": {
            "experimental_request_user_input": {"enabled": False},
            "update_plan": {"enabled": False},
        },
        "mcp_servers": {},
        "features": {
            name: False
            for name in (
                "shell_tool",
                "unified_exec",
                "code_mode",
                "code_mode_host",
                "apps",
                "plugins",
                "multi_agent",
                "multi_agent_v2",
                "browser_use",
                "browser_use_external",
                "computer_use",
                "view_image",
                "hooks",
                "goals",
                "sleep_tool",
                "skill_search",
            )
        },
    }
    # Explicitly disable inherited MCP servers, including per-user custom ones.
    path = (
        Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))) / "config.toml"
    )
    if path.is_file():
        for name in tomllib.loads(path.read_text("utf-8")).get("mcp_servers", {}):
            config["mcp_servers"][name] = {"enabled": False}
    if mcp:
        config["mcp_servers"]["agent_for_research"] = {
            **mcp,
            "enabled": True,
            # Keep these six bounded tools directly visible even when the
            # model catalog defaults to deferred/code-mode-only tools.
            "omit_tools_from": ["code_mode", "deferred"],
        }
    command = [executable, "app-server", "--stdio"]
    for key, value in config.items():
        command.extend(["-c", key + "=" + _toml(value)])
    return command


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
        raise ClientError("Codex 尚未登录，请先打开 Codex 完成登录，再检查连接。")
    return account


def run_codex(turn: ClientTurn) -> str:
    with JsonProcess(
        codex_command(turn.executable, turn.mcp), turn.cwd, turn.cancelled
    ) as process:
        initialize_codex(process)
        params = {
            "cwd": str(turn.cwd),
            "approvalPolicy": "never",
            "sandbox": "read-only",
            "developerInstructions": "You are the research agent inside Zotero. Use only the supplied literature MCP tools. Do not access files, run commands, or change settings. Cite the exact chunk IDs you read.",
        }
        if turn.model:
            params["model"] = turn.model
        if turn.session:
            response = process.request(
                "thread/resume", {**params, "threadId": turn.session}
            )
        else:
            response = process.request("thread/start", params)
        session = response["thread"]["id"]
        turn.on_session(session)
        inventory = process.request(
            "mcpServerStatus/list",
            {"threadId": session, "serverName": "agent_for_research"},
            timeout=60,
        )
        server = next(
            (
                s
                for s in inventory.get("data", [])
                if s.get("name") == "agent_for_research"
            ),
            {},
        )
        names = {tool.get("name") for tool in server.get("tools", {}).values()}
        if not set(TOOLS) <= names:
            raise ClientError(
                "Codex 未能加载科研工具，请检查后端运行状态和客户端版本。"
            )
        turn.on_status("科研工具已连接，正在生成回答…")
        final: list[str] = []
        terminal: list[dict] = []

        def notice(message):
            method, values = message.get("method"), message.get("params", {})
            if values.get("threadId") not in (None, session):
                return
            if method == "item/agentMessage/delta":
                turn.on_delta(values.get("delta", ""))
            elif method == "item/completed":
                item = values.get("item", {})
                if item.get("type") == "agentMessage" and item.get("text"):
                    final.append(item["text"])
            elif method == "turn/completed":
                terminal.append(values["turn"])
            elif (
                method == "item/started"
                and values.get("item", {}).get("type") == "mcpToolCall"
            ):
                turn.on_status("客户端正在调用科研工具…")

        process.notification = notice
        response = process.request(
            "turn/start",
            {
                "threadId": session,
                "input": [{"type": "text", "text": turn.prompt, "text_elements": []}],
            },
        )
        turn_id = response["turn"]["id"]
        deadline = time.monotonic() + 1800
        try:
            while not terminal:
                process.dispatch(process.receive(deadline))
        except ClientCancelled:
            with suppress(ClientError):
                process.send(
                    {
                        "jsonrpc": "2.0",
                        "id": 999999,
                        "method": "turn/interrupt",
                        "params": {"threadId": session, "turnId": turn_id},
                    }
                )
            raise
        if terminal[-1].get("status") != "completed":
            raise ClientError("Codex 本轮未完成，请检查客户端用量、模型或连接状态。")
        return final[-1] if final else ""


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
        "--strict-mcp-config",
        "--mcp-config",
        json.dumps({"mcpServers": {"agent_for_research": turn.mcp}}),
        "--tools",
        "",
        "--permission-mode",
        "dontAsk",
        "--allowedTools",
        "mcp__agent_for_research__*",
        "--setting-sources",
        "",
        "--settings",
        '{"disableAllHooks":true}',
        "--system-prompt",
        "You are the research assistant inside Zotero. Use only the supplied literature tools. Cite exact chunk IDs from text you have read; report missing text and do not invent evidence.",
        "--resume" if turn.session else "--session-id",
        session,
    ]
    if turn.model:
        command.extend(["--model", turn.model])
    with JsonProcess(command, turn.cwd, turn.cancelled) as process:
        process.send(
            {
                "type": "user",
                "session_id": session,
                "parent_tool_use_id": None,
                "message": {"role": "user", "content": turn.prompt},
            }
        )
        assert process.process.stdin is not None
        process.process.stdin.close()
        deadline = time.monotonic() + 1800
        while True:
            message = process.receive(deadline)
            kind = message.get("type")
            if kind == "system" and message.get("subtype") == "init":
                if message.get("mcp_server_errors"):
                    raise ClientError("Claude Code 未能加载科研工具，请检查连接。")
                turn.on_session(message.get("session_id", session))
            elif kind == "stream_event":
                delta = message.get("event", {}).get("delta", {})
                if delta.get("type") == "text_delta":
                    turn.on_delta(delta.get("text", ""))
            elif kind == "result":
                if message.get("is_error") or message.get("subtype") != "success":
                    raise ClientError(
                        "Claude Code 本轮未完成，请检查客户端登录、用量或模型。"
                    )
                turn.on_session(message.get("session_id", session))
                return str(message.get("result") or "")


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
                "fs": {"readTextFile": False, "writeTextFile": False},
                "terminal": False,
            },
        },
    )


def run_antigravity(turn: ClientTurn) -> str:
    with JsonProcess([turn.executable, "acp"], turn.cwd, turn.cancelled) as process:
        initialized = initialize_acp(process)
        caps = initialized.get("agentCapabilities", {})
        mcp = {
            **turn.mcp,
            "name": "agent_for_research",
            "env": [
                {"name": k, "value": v} for k, v in turn.mcp.get("env", {}).items()
            ],
        }
        params = {"cwd": str(turn.cwd), "mcpServers": [mcp]}
        if turn.session:
            if "resume" in caps.get("sessionCapabilities", {}):
                method = "session/resume"
            elif caps.get("loadSession"):
                method = "session/load"
            else:
                raise ClientError("此 Antigravity 版本不支持会话续接，请升级客户端。")
            response = process.request(method, {**params, "sessionId": turn.session})
            session = turn.session
        else:
            response = process.request("session/new", params)
            session = response["sessionId"]
        turn.on_session(session)
        if turn.model:
            option = next(
                (
                    v
                    for v in response.get("configOptions", [])
                    if v.get("category") == "model" or v.get("id") == "model"
                ),
                None,
            )
            if option:
                process.request(
                    "session/set_config_option",
                    {
                        "sessionId": session,
                        "configId": option["id"],
                        "value": turn.model,
                    },
                )
            elif response.get("models"):
                process.request(
                    "session/set_model", {"sessionId": session, "modelId": turn.model}
                )
            else:
                raise ClientError(
                    "此 Antigravity 版本未提供模型选择接口，请留空以使用客户端默认模型。"
                )
        modes = response.get("modes", {}).get("availableModes", [])
        if any(mode.get("id") == "plan" for mode in modes):
            process.request(
                "session/set_mode", {"sessionId": session, "modeId": "plan"}
            )
        parts: list[str] = []

        def notice(message):
            values = message.get("params", {})
            if (
                message.get("method") != "session/update"
                or values.get("sessionId") != session
            ):
                return
            update = values.get("update", {})
            if update.get("sessionUpdate") == "agent_message_chunk":
                content = update.get("content", {})
                if content.get("type") == "text":
                    text = content.get("text", "")
                    parts.append(text)
                    turn.on_delta(text)
            elif update.get("sessionUpdate") == "tool_call":
                turn.on_status("客户端正在调用工具…")

        def permission(message):
            if message.get("method") == "session/request_permission":
                params = message.get("params", {})
                call = params.get("toolCall", {})
                title = str(call.get("title", ""))
                known = title.strip() in {
                    prefix + name
                    for name in TOOLS
                    for prefix in (
                        "agent_for_research: ",
                        "agent_for_research:",
                        "agent_for_research/",
                        "mcp__agent_for_research__",
                    )
                }
                option = next(
                    (
                        o
                        for o in params.get("options", [])
                        if o.get("kind") == "allow_once"
                    ),
                    None,
                )
                if known and option:
                    return {
                        "result": {
                            "outcome": {
                                "outcome": "selected",
                                "optionId": option["optionId"],
                            }
                        }
                    }
                return {"result": {"outcome": {"outcome": "cancelled"}}}
            return {
                "error": {
                    "code": -32601,
                    "message": "Only literature MCP tools are supported",
                }
            }

        process.notification = notice
        process.server_request = permission
        try:
            result = process.request(
                "session/prompt",
                {
                    "sessionId": session,
                    "prompt": [{"type": "text", "text": turn.prompt}],
                },
                timeout=1800,
            )
        except ClientCancelled:
            with suppress(ClientError):
                process.notify("session/cancel", {"sessionId": session})
            raise
        if result.get("stopReason") != "end_turn":
            raise ClientError("Antigravity 本轮未完成，请检查客户端用量和连接状态。")
        return "".join(parts)


RUNNERS = {"codex": run_codex, "claude": run_claude, "antigravity": run_antigravity}


def probe(kind: str, executable: str, cwd: Path) -> dict:
    cancelled = threading.Event()
    if kind == "codex":
        with JsonProcess(codex_command(executable), cwd, cancelled) as process:
            account = initialize_codex(process)
            models = process.request("model/list", {}).get("data", [])
            return {
                "ready": True,
                "authentication": account.get("type"),
                "models": [
                    {"id": m["model"], "name": m.get("displayName", m["model"])}
                    for m in models
                ],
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
                "无法读取 Claude Code 登录状态，请升级客户端并运行 claude auth login。"
            ) from None
        if result.returncode or not status.get("loggedIn"):
            raise ClientError("Claude Code 尚未登录，请先运行 claude auth login。")
        return {"ready": True, "authentication": status.get("authMethod"), "models": []}
    with JsonProcess([executable, "acp"], cwd, cancelled) as process:
        initialize_acp(process)
        session = process.request("session/new", {"cwd": str(cwd), "mcpServers": []})
        return {
            "ready": True,
            "authentication": "client",
            "models": session.get("models", {}).get("availableModels", []),
        }
