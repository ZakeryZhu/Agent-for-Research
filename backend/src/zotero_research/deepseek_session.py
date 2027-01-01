"""Keep the Zotero chat picker on the permission of its own native DSH session.

ACP has no set_mode request in this Harness version. A one-shot Cordis plugin
calls the native preset service on the target session. It never runs during
inference or submits a chat prompt. Only DSH writes session events.
"""

import hashlib
import io
import os
import json
from functools import lru_cache
from pathlib import Path
import tempfile
import threading
import uuid

import zstandard

from . import deepseek_defaults as defaults
from .client_process import ClientError, JsonProcess, client_environment
from .client_settings import executable, permission_scope, read
from .client_harness import command as harness
from .client_visibility import harness_patch
from .client_links import release

# The session/created event is raised after DSH restores the session's own
# permission facts. Match the exact session and prior value before changing it.
_SWITCH = """export const inject = ['sessions', 'permissionPresets'];
export function apply(ctx) {
  const service = ctx.permissionPresets;
  const target = process.env.AFR_PRESET_SESSION;
  const expected = process.env.AFR_PRESET_EXPECTED;
  const desired = process.env.AFR_PRESET_VALUE;
  let used = false;
  ctx.on('session/created', session => {
    if (used || (target && target !== session.id)) return;
    used = true;
    if (target && service.current(session) !== expected) return;
    if (service.names.includes(desired)) service.set(session, desired);
  });
}
"""


def workspace(directory, cid):
    return (
        directory
        / "client-workspaces"
        / hashlib.sha256((cid + "deepseek").encode()).hexdigest()[:32]
    )


def store_root(cwd, visible):
    if visible:
        return defaults.home() / "sessions"
    return cwd.parent.parent / "private-client-history/deepseek/sessions"


def _locate(cwd, visible, session):
    if not isinstance(session, str) or str(uuid.UUID(session)) != session:
        raise ValueError("Invalid DSH session ID")
    root = store_root(cwd, visible)
    if os.name == "nt":
        absolute = str(root.resolve())
        if not absolute.startswith("\\\\"):
            root = Path("\\\\?\\" + absolute)
    # Desktop keys the workspace by the physical path; use the exact
    # session UUID, then validate the header's workspace before decoding.
    for folder in root.glob("*" + cwd.name + "*"):
        for filename in ("session.v4.jsonl.zstd", "session.v4.jsonl"):
            f = folder / session / filename
            if f.is_file() and f.resolve().is_relative_to(root.resolve()):
                return f
    return None


@lru_cache(maxsize=96)
def _project(path, cwd, session, signature):
    from contextlib import ExitStack

    with ExitStack() as stack:
        file = stack.enter_context(path.open("rb"))
        if path.suffix == ".zstd":
            reader = zstandard.ZstdDecompressor().stream_reader(
                file, read_across_frames=True
            )
            file = stack.enter_context(io.BufferedReader(reader))
        head = json.loads(next(file))
        if head.get("id") != session or Path(head["cwd"]).resolve() != cwd.resolve():
            raise ValueError("Workspace mismatch")
        sandbox = policy = selected = None
        # Never return or cache any text, tool input, or answer.
        for row in file:
            if not row.startswith(
                (
                    b'{"type":"permission/preset"',
                    b'{"type":"sandbox/mode"',
                    b'{"type":"approval/policy"',
                )
            ):
                continue
            event = json.loads(row)
            if event["type"] == "permission/preset":
                selected = event["data"]["preset"]
            if event["type"] == "sandbox/mode":
                sandbox = event["data"]["mode"]
            if event["type"] == "approval/policy":
                policy = event["data"]["policy"]
    if selected == "auto" and sandbox == "danger-full-access" and policy == "ask":
        return "auto"
    if sandbox in defaults.MODES_DSH and policy == (
        "never" if sandbox == "danger-full-access" else "ask"
    ):
        return sandbox
    return "custom"


def saved_mode(cwd, visible, session):
    if not session:
        return None
    try:
        f = _locate(cwd, visible, session)
        if not f:
            return None
        stat = f.stat()
        return _project(f, cwd, session, (stat.st_mtime_ns, stat.st_size, stat.st_ino))
    except (
        OSError,
        StopIteration,
        KeyError,
        ValueError,
        TypeError,
        RuntimeError,
        zstandard.ZstdError,
    ):
        return None


def _switch(cmd, cwd, visible, sid, expected, mode):
    from .client_adapters import initialize_acp

    cwd.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="dsh-mode-", dir=cwd.parent.parent) as tmp:
        hook = Path(tmp) / "session-permission.mjs"
        hook.write_text(_SWITCH, "utf8")
        config = Path(tmp) / "permission.yml"
        entries = (
            [] if visible else json.loads(Path(harness_patch(cwd)).read_text("utf8"))
        )
        entries.append(
            {"insert": [{"id": "afr-session-permission", "name": hook.as_posix()}]}
        )
        config.write_text(json.dumps(entries), "utf8")
        args = harness(cmd, "acp", "--patch", str(config))
        env = client_environment(args[0])
        env.update(
            AFR_PRESET_SESSION=sid or "",
            AFR_PRESET_EXPECTED=expected,
            AFR_PRESET_VALUE=mode,
        )
        if not sid:
            env["DSH_PERMISSION_MODE"] = mode
        with JsonProcess(args, cwd, threading.Event(), env=env) as p:
            initialize_acp(p)
            body = {"cwd": str(cwd), "mcpServers": []}
            if sid:
                p.request("session/resume", dict(body, sessionId=sid))
            else:
                sid = p.request("session/new", body)["sessionId"]
            p.request("session/close", {"sessionId": sid})
    if saved_mode(cwd, visible, sid) != mode:
        raise ClientError("DeepSeek 没有确认这次切换，请刷新当前对话的权限。")
    return sid


def access(rt, cid, skill="", change=None):
    from .client_sessions import Sessions, session_key
    from fastapi import HTTPException

    if not rt.store.get_conversation(cid):
        raise HTTPException(404, "会话不存在。")
    with rt.settings.lock:
        cfg = read(rt.directory)["clients"]["deepseek"]
        cmd = executable("deepseek", cfg["executable"])
        if not defaults.supported(cmd):
            raise ClientError("未连接到 DeepSeek Harness 桌面端。")
        key = session_key(cmd, permission_scope(cfg), skill)
        visible = cfg["show_thread"]
        slot = "deepseek" if visible else "deepseek:private"
        sessions = Sessions(rt.directory)
        sid = sessions.get(cid, slot, key)
        cwd = workspace(rt.directory, cid)

        def state():
            default, revision = defaults.current()
            mode = saved_mode(cwd, visible, sid) if sid else default
            if mode is None:
                raise ClientError("暂时读不到此 DeepSeek 会话的权限。")
            version = hashlib.sha256(
                json.dumps(
                    [cid, slot, key, sid, mode, None if sid else revision]
                ).encode()
            ).hexdigest()
            return {
                "mode": mode,
                "default": default,
                "revision": version,
                "bound": bool(sid),
            }

        initial = state()
        if change is None:
            return initial
        if initial["revision"] != change.get("revision"):
            raise ClientError(defaults.STALE)
        mode = change.get("mode")
        if mode not in defaults.MODES_DSH:
            raise ClientError("请选择 DeepSeek 的原生权限。")
        if initial["mode"] == mode:
            return initial
        if (
            mode == "danger-full-access"
            and change.get("confirm_full_access") is not True
        ):
            raise ClientError("请先确认当前对话的完全权限。")
        with rt.store.connect() as db:
            if db.execute(
                "SELECT 1 FROM research_tasks WHERE conversation_id=? AND status IN ('running','pending','queued') LIMIT 1",
                (cid,),
            ).fetchone():
                raise ClientError("请在当前回答结束后切换权限。")
        release(rt.directory, "deepseek", conversation=cid)
        sid = _switch(cmd, cwd, visible, sid, initial["mode"], mode)
        sessions.save(cid, slot, key, sid)
        return state()
