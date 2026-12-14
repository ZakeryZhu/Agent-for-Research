"""Bounded teardown for a single client process and its active turn."""

from contextlib import suppress
import threading

from .client_models import claude_control
from .client_process import ClientError, JsonProcess, cancelled_request

DESKTOP_WARNING = "未能确认桌面控制已结束。请检查系统的屏幕共享指示器，若仍在采集，请从系统菜单停止共享。"
_CUA_PLUGIN = "unified-computer-use@openai-bundled"


def _finish(process: JsonProcess):
    # Keep the original cancellation token set for the caller. Only bounded
    # shutdown I/O may continue and late requests must never grant permission.
    process.cancelled = threading.Event()
    process.on_tick = None
    process.notification = lambda _: None
    process.server_request = cancelled_request


def finish_acp(process: JsonProcess, session: str, caps: dict, pending: bool):
    _finish(process)
    params = {"sessionId": session}
    if pending:
        with suppress(ClientError):
            process.notify("session/cancel", params)
            prompt = process.counter
            process.drain(lambda m: m.get("id") == prompt and "method" not in m)
    if "close" in (caps.get("sessionCapabilities") or {}):
        with suppress(ClientError):
            process.request("session/close", params, timeout=1.5)


def interrupt_claude(process: JsonProcess):
    _finish(process)
    with suppress(ClientError):
        claude_control(process, "interrupt")
        process.drain(
            lambda m: (
                m.get("type") == "result"
                or (
                    m.get("type") == "control_response"
                    and (m.get("response") or {}).get("request_id") == "zra-interrupt"
                )
            )
        )


def uses_desktop(item: dict) -> bool:
    return (
        item.get("type") == "mcpToolCall"
        and item.get("server") == "cua_repl"
        and item.get("tool") == "js"
        and item.get("environmentId") in (None, "local")
        and item.get("pluginId") in (None, _CUA_PLUGIN)
    )


def _release_desktop(
    process: JsonProcess, session: str, turn_id: str, event: str
) -> bool:
    # The native Stop hook can still be in flight at turn/completed. Its
    # idempotent turn_ended endpoint lets us wait before disconnecting stdio.
    # Never call a similarly named third-party or remote MCP server.
    scope = {"threadId": session, "environmentId": "local", "server": "cua_repl"}
    inventory = process.request(
        "mcpServerStatus/list",
        {"threadId": session, "serverName": "cua_repl", "detail": "toolsAndAuthOnly"},
        timeout=2,
    )
    matching = [
        s
        for s in inventory.get("data", [])
        if s.get("name") == scope["server"]
        and s.get("environmentId") == scope["environmentId"]
    ]
    if len(matching) != 1 or matching[0].get("pluginId") != _CUA_PLUGIN:
        return False
    names = {tool.get("name") for tool in matching[0]["tools"].values()}
    ended = {"hook_event_name": event, "session_id": session, "turn_id": turn_id}
    # Each turn has a dedicated app-server process. Reset only its own CUA
    # kernel, including on a failed Stop. Never stop a shared desktop service.
    success = True
    for name, arguments in (("turn_ended", ended), ("js_reset", {})):
        if name in names:
            try:
                result = process.request(
                    "mcpServer/tool/call",
                    {**scope, "tool": name, "arguments": arguments},
                    timeout=2,
                )
                if isinstance(result.get("content"), list) and not result.get(
                    "isError"
                ):
                    continue
            except ClientError:
                pass
        success = False
    return success


def finish_codex(
    process: JsonProcess,
    session: str,
    turn_id: str,
    status: str | None,
    desktop_used: bool,
) -> bool:
    """Interrupt unfinished work, then release this turn's Computer Use host."""
    _finish(process)
    params = {"threadId": session, "turnId": turn_id}

    def done(message):
        nonlocal desktop_used
        values = message.get("params") or {}
        if values.get("threadId") not in (None, session) or values.get(
            "turnId"
        ) not in (None, turn_id):
            return False
        if message.get("method") in ("item/started", "item/completed"):
            desktop_used |= uses_desktop(values.get("item") or {})
        return message.get("method") == "turn/completed" and (
            values.get("turn") or {}
        ).get("id") in (None, turn_id)

    if not status and turn_id:
        with suppress(ClientError):
            process.send(
                {
                    "jsonrpc": "2.0",
                    "id": 999999,
                    "method": "turn/interrupt",
                    "params": params,
                }
            )
            process.drain(done)
    if not desktop_used:
        return True
    if turn_id:
        # A duplicate Stop can acknowledge immediately while the original hook
        # is still handing off to the native helper. Keep the transport open
        # briefly, rejecting any outstanding approvals before resetting CUA.
        process.drain(lambda _: False, timeout=0.25)
        with suppress(ClientError, KeyError, TypeError, AttributeError):
            return _release_desktop(
                process,
                session,
                turn_id,
                "Stop" if status == "completed" else "Interrupt",
            )
    return False
