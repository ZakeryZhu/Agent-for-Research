"""Use the same official App Server as Codex desktop, without owning its tools."""

from contextlib import contextmanager
from pathlib import Path
from threading import Lock
import uuid

from . import codex_host
from .client_cleanup import _finish
from .client_native import codex_options
from .client_process import ClientError


def command(executable, turn=None):
    socket, pid = codex_host.connect(executable, turn)
    return codex_host.spawn_args("proxy", executable, socket), pid


def verify_owner(process, owner):
    actual = process.request("server/diagnostics", {})["process"]["id"]
    if actual != owner:
        raise ClientError("桌面端服务已变更，请重新连接。")


def _workspace_policy(process, turn):
    config = process.request(
        "config/read",
        {"cwd": str(turn.cwd), "includeLayers": False, "excludeOrigins": True},
    )["config"]
    policy = config.get("sandbox_workspace_write") or {}
    return {
        "type": "workspaceWrite",
        "writableRoots": policy.get("writable_roots") or [],
        "networkAccess": bool(policy.get("network_access")),
        "excludeSlashTmp": bool(policy.get("exclude_slash_tmp")),
        "excludeTmpdirEnvVar": bool(policy.get("exclude_tmpdir_env_var")),
    }


def _settings(turn):
    opts = codex_options(turn.native_mode)
    settings = {}
    if opts:
        sandbox = opts.pop("sandbox")
        settings.update(opts)
        settings["sandboxPolicy"] = (
            {"type": "dangerFullAccess"}
            if sandbox == "danger-full-access"
            else turn.desktop_workspace_policy
        )
    if turn.model:
        settings["model"] = turn.model
    if turn.effort:
        settings["effort"] = turn.effort
    return settings


def turn_options(turn):
    return {**_settings(turn), "clientUserMessageId": str(uuid.uuid4())}


def _ensure_idle(process, turn):
    target = {"threadId": turn.session}
    info = process.request("thread/read", {**target, "includeTurns": False})["thread"]
    if info["id"] != turn.session or Path(info["cwd"]).resolve() != turn.cwd.resolve():
        raise ClientError("桌面聊天与当前 Zotero 会话不匹配。")
    status = info["status"]["type"]
    if (
        status not in ("idle", "notLoaded")
        or process.request("thread/queue/list", {**target, "limit": 1})["data"]
    ):
        raise ClientError(
            "这条 Codex 聊天还有进行中或待发送的问题。请等它完成后再发送。"
        )
    return status == "idle"


# A resume of the parent must not race a temporary restore for a fork.
# Hold this lock only for archive operations, never during generation.
_archive_lock = Lock()


@contextmanager
def _fork_source(process, turn, source):
    if not getattr(turn, "archived_by_plugin", False):
        yield
        return
    target = {"threadId": source}
    with _archive_lock:
        info = process.request("thread/read", {**target, "includeTurns": False})[
            "thread"
        ]
        if info["id"] != source:
            raise ClientError("无法核对 Codex 原会话。")
        # The owner may already have restored the chat in the native client.
        # Never archive an active or manually restored conversation.
        if Path(info.get("path") or "").parent.name != "archived_sessions":
            yield
            return
        if info["status"]["type"] != "notLoaded":
            raise ClientError("原会话仍在使用，请稍后重试分支。")
        turn.ensure_active()
        try:
            process.request("thread/unarchive", target, timeout=15)
            yield
        finally:
            # A stop or policy change can arrive after unarchive was sent.
            # Only allow bounded cleanup here, then restore the original pipe.
            saved = (
                process.cancelled,
                process.on_tick,
                process.notification,
                process.server_request,
            )
            _finish(process)
            try:
                process.request("thread/archive", target, timeout=15)
            except ClientError as exc:
                raise ClientError(
                    "未能确认 Codex 原会话已重新归档，请在客户端核对。"
                ) from exc
            finally:
                (
                    process.cancelled,
                    process.on_tick,
                    process.notification,
                    process.server_request,
                ) = saved
        turn.ensure_active()


def open_thread(process, turn, params, owner):
    # Check the server before sending chat context or research tools.
    verify_owner(process, owner)
    process.afr_commands = {}
    if turn.native_mode in ("user", "auto_review"):
        turn.desktop_workspace_policy = _workspace_policy(process, turn)
    config = params.setdefault("config", {})
    config["mcp_servers"] = {
        "agent_for_research": {
            **turn.mcp,
            "enabled": True,
            "omit_tools_from": ["code_mode", "deferred"],
        }
    }
    if not turn.session:
        anchor = getattr(turn, "fork_from", None)
        if not anchor:
            return process.request("thread/start", params)
        source, through = anchor
        with _fork_source(process, turn, source):
            result = process.request(
                "thread/fork",
                {
                    **params,
                    "threadId": source,
                    "lastTurnId": through,
                    "excludeTurns": True,
                },
            )
        child = result["thread"]
        if (
            child["id"] == source
            or child.get("forkedFromId") != source
            or Path(child["cwd"]).resolve() != turn.cwd.resolve()
        ):
            raise ClientError("未能核对 Codex 分支，未发送问题。")
        # Older app servers can ignore unknown parameters. Check the actual
        # boundary before delivering the user's next question.
        turns = process.request(
            "thread/turns/list",
            {"threadId": child["id"], "limit": 1, "sortDirection": "desc"},
        )["data"]
        if not turns or turns[0]["id"] != through:
            raise ClientError("Codex 分支与所选回答不匹配，未发送问题。")
        return result
    target = {"threadId": turn.session}
    if turn.archived_by_plugin:
        with _archive_lock:
            process.request("thread/unarchive", target)
    loaded = _ensure_idle(process, turn)
    changes = _settings(turn)
    if loaded and changes:
        process.request("thread/settings/update", {**target, **changes})
    response = process.request(
        "thread/resume", {**target, **params, "excludeTurns": True}
    )
    if response["thread"]["id"] != turn.session:
        raise ClientError("Codex 未能继续原桌面聊天。")
    return response


def record_command(process, values, turn_id):
    item = values.get("item", {})
    if (
        turn_id
        and values.get("turnId") == turn_id
        and item.get("type") == "commandExecution"
        and item.get("id")
        and item.get("processId")
    ):
        process.afr_commands[item["id"]] = item["processId"]


def finish(process, turn, session, turn_id, terminal):
    # Interrupt only our turn. Never reset the shared desktop kernel.
    if terminal == "completed":
        return
    _finish(process)
    target = {"threadId": session}
    try:
        if not turn_id:
            # A Stop can arrive while the server is assigning a turn ID.
            # Drain only the response to this exact turn/start request.
            request_id = process.counter

            def accepted(message):
                nonlocal turn_id
                if message.get("id") != request_id or "method" in message:
                    return False
                turn_id = ((message.get("result") or {}).get("turn") or {}).get("id")
                return True

            if not process.drain(accepted, timeout=4):
                raise ClientError("没有收到回合编号。")
            if not turn_id:
                return
        if not terminal:
            ended = False

            def ended_notice(message):
                nonlocal ended
                v = message.get("params") or {}
                if v.get("threadId") != session:
                    return
                if message.get("method") in ("item/started", "item/completed"):
                    record_command(process, v, turn_id)
                if (
                    message.get("method") == "turn/completed"
                    and (v.get("turn") or {}).get("id") == turn_id
                ):
                    ended = True

            process.notification = ended_notice
            process.request("turn/interrupt", {**target, "turnId": turn_id}, timeout=5)
            if not ended:
                process.drain(lambda m: (ended_notice(m), ended)[1], timeout=3)
            if not ended:
                raise ClientError("桌面端没有确认停止。")
        if not process.afr_commands:
            return

        def matches():
            data = process.request(
                "thread/backgroundTerminals/list", {**target, "limit": 100}, timeout=4
            )
            return [
                t["processId"]
                for t in data["data"]
                if t.get("processId")
                and process.afr_commands.get(t.get("itemId")) == t["processId"]
            ]

        for pid in matches():
            process.request(
                "thread/backgroundTerminals/terminate",
                {**target, "processId": pid},
                timeout=4,
            )
        if matches():
            raise ClientError("命令仍在运行。")
    except (ClientError, KeyError, TypeError):
        if turn.on_cleanup_warning:
            turn.on_cleanup_warning("尚未确认该回合已停止，请在 Codex 桌面端核实。")
