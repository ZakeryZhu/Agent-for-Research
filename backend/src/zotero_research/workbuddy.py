"""WorkBuddy desktop's bundled client. Only the client handles sign-in data."""

from pathlib import Path
import re
import shutil
import sys
import threading
import time
from urllib.parse import urlsplit
import webbrowser

from .client_models import clean, entry
from .client_visibility import stream_args
from .client_process import (
    ClientError,
    ClientCancelled,
    JsonProcess,
    client_environment,
)
from .paths import default_home
from .workbuddy_install import MISSING, bundle, _versions

SIGN_IN = "请点击“登录 WorkBuddy”完成直连授权，桌面端登录不会自动同步。"


def launch(executable: str):
    script = bundle(Path(executable))
    if not script:
        raise ClientError(MISSING)
    node_name = "node.exe" if sys.platform == "win32" else "node"
    paths = _versions(Path.home() / ".workbuddy/binaries/node/versions")
    node = next(
        (
            str(p)
            for d in paths
            for p in (d / node_name, d / "bin" / node_name)
            if p.is_file()
        ),
        None,
    ) or shutil.which("node")
    if not node:
        raise ClientError("请先启动一次 WorkBuddy 以安装运行组件，或安装 Node.js 22。")
    # Keep WorkBuddy's own profile separate from desktop, CodeBuddy and API settings.
    profile = default_home() / "client-accounts/workbuddy"
    profile.mkdir(mode=0o700, parents=True, exist_ok=True)
    env = {
        k: v
        for k, v in client_environment().items()
        if not k.upper().startswith(
            (
                "CODEBUDDY_",
                "WORKBUDDY_",
                "ACC_PRODUCT_CONFIG",
                "CLIENT_INFO_",
                "NODE_OPTIONS",
                "NODE_PATH",
            )
        )
    }
    env.update(
        CODEBUDDY_CONFIG_DIR=str(profile),
        WORKBUDDY_CONFIG_DIR=str(profile),
        ACC_PRODUCT_CONFIG_PATH=str(script.parents[1] / "product.json"),
        DISABLE_AUTOUPDATER="1",
        CODEBUDDY_DISABLE_PRODUCT_CACHE="1",
        CODEBUDDY_SKIP_GIT_BASH_CHECK="1",
    )
    version = script.parents[4].name
    if re.fullmatch(r"\d+\.\d+\.\d+", version):
        env["CLIENT_INFO_PRODUCT_VERSION"] = version
    return [
        node,
        str(script),
        "-p",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--verbose",
        "--include-partial-messages",
    ], env


def control(proc: JsonProcess, subtype: str, **kwargs):
    proc.send(
        {
            "type": "control_request",
            "request_id": "afr-" + subtype,
            "request": {"subtype": subtype, **kwargs},
        }
    )
    deadline = time.monotonic() + 25
    while True:
        event = proc.receive(deadline)
        if event.get("type") != "control_response":
            if event.get("type") in {"control_request", "result"}:
                raise ClientError("WorkBuddy 未能初始化，请重新连接。")
            continue
        reply = event.get("response") or {}
        if reply.get("request_id") != "afr-" + subtype:
            continue
        if reply.get("subtype") != "success":
            raise ClientError("WorkBuddy 未能初始化，请重新连接。")
        return reply.get("response") or {}


def probe(executable, cwd):
    args, env = launch(executable)
    with JsonProcess(args, cwd, threading.Event(), env=env) as proc:
        init = control(proc, "initialize")
        if not init.get("account"):
            return {"ready": False, "message": SIGN_IN, "models": []}
        available = control(proc, "get_available_models")
        models = [
            entry(m.get("modelId"), m.get("name"), [])
            for m in available.get("availableModels", [])
            if clean(m.get("modelId"))
        ]
        return {
            "ready": True,
            "models": models,
            "default_model": clean(init.get("currentModelId")),
            "default_effort": "",
        }


def authorize(executable, cwd, cancelled):
    args, env = launch(executable)
    with JsonProcess(args, cwd, cancelled, env=env) as proc:
        if control(proc, "initialize").get("account"):
            return True
        methods = control(proc, "get_auth_methods").get("authMethods", [])
        if not any(m.get("id") == "workbuddy-desktop" for m in methods):
            return False
        proc.send(
            {
                "type": "control_request",
                "request_id": "afr-login",
                "request": {"subtype": "authenticate", "methodId": "workbuddy-desktop"},
            }
        )
        deadline = time.monotonic() + 295
        opened = False
        while True:
            event = proc.receive(deadline)
            if event.get("type") == "control_response":
                result = event.get("response", {})
                if result.get("request_id") == "afr-login":
                    return (result.get("response") or {}).get("success") is True
                continue
            req = event.get("request") or {}
            if req.get("subtype") == "auth_result_callback":
                return req.get("success") is True
            if req.get("subtype") == "auth_url_callback" and not opened:
                url = (req.get("authState") or {}).get("authUrl", "")
                target = urlsplit(url)
                if (
                    target.scheme != "https"
                    or target.netloc not in ("www.workbuddy.cn", "www.workbuddy.ai")
                    or target.path != "/login"
                    or cancelled.is_set()
                ):
                    return False
                if not webbrowser.open(url):
                    return False
                opened = True


class SignIn:
    """Asynchronous login compatible with the existing cancel and expiry flow."""

    def __init__(self, executable, cwd):
        self.cancelled = threading.Event()
        self.code: int | None = None
        self.thread = threading.Thread(
            target=self._run, args=(executable, cwd), daemon=True
        )
        self.thread.start()

    def _run(self, executable, cwd):
        try:
            ok = authorize(executable, cwd, self.cancelled)
        except (ClientError, ClientCancelled, OSError, ValueError, webbrowser.Error):
            ok = False
        self.code = 0 if ok else 1

    def poll(self):
        return self.code

    def terminate(self):
        self.cancelled.set()

    def kill(self):
        self.terminate()

    def wait(self, timeout=None):
        self.thread.join(timeout)
        return self.code


def run(turn):
    """Use WorkBuddy's native stream protocol and the per-task literature MCP."""
    import json
    import uuid

    from .client_cleanup import interrupt_claude
    from .client_interaction import claude_request
    from .client_native import stream_flags
    from .client_links import pipe
    from .workbuddy_plugins import desktop_plugins, native_browser

    args, env = launch(turn.executable)
    packages = desktop_plugins(Path.home() / ".workbuddy")
    servers = {"agent_for_research": turn.mcp, **native_browser(packages, env)}
    if packages:
        args.extend(["--plugin-dir", *(str(p) for p in packages.values())])
    args.extend(stream_flags("workbuddy", turn.native_mode))
    from . import workbuddy_sandbox

    center = workbuddy_sandbox.prepare(args, env, turn.native_mode)
    session = turn.session or str(uuid.uuid4())
    args.extend(
        [
            *stream_args(session, resume=bool(turn.session), visible=turn.show_thread),
            "--mcp-config",
            json.dumps({"mcpServers": servers}),
        ]
    )
    if turn.model:
        args.extend(["--model", turn.model])
    if turn.effort:
        args.extend(["--effort", turn.effort])
    with pipe(turn, JsonProcess, args, env=env) as proc:
        turn.attach(proc)
        if not getattr(proc, "afr_reused", False):
            init = control(proc, "initialize")
            account = init.get("account")
            if not account:
                raise ClientError(SIGN_IN)
            if center:
                proc.afr_sandbox = workbuddy_sandbox.start(center, env, account)
            proc.afr_model = clean(init.get("currentModelId"))
        if center and proc.afr_sandbox.poll() is not None:
            raise ClientError("WorkBuddy 原生沙箱已断开。")
        turn.report(proc.afr_model or turn.model, turn.effort)
        turn.ensure_active()
        proc.send(
            {
                "type": "user",
                "session_id": session,
                "parent_tool_use_id": None,
                "message": {"role": "user", "content": turn.prompt},
            }
        )
        deadline = time.monotonic() + 1800
        done = False
        pieces = []
        try:
            while True:
                msg = proc.receive(deadline)
                kind = msg.get("type")
                # WorkBuddy replays a transcript on resume. Its historical
                # frames have timestamps but no live turn metadata. Never
                # treat an empty historical result as this turn's answer.
                if (
                    turn.session
                    and "__timestamp" in msg
                    and not msg.get("_meta")
                    and (
                        kind in {"assistant", "user", "stream_event"}
                        or (
                            kind == "result"
                            and not msg.get("result")
                            and not msg.get("is_error")
                            and "modelUsage" not in msg
                        )
                    )
                ):
                    continue
                if kind == "control_request":
                    turn.ensure_active()
                    reply = claude_request(
                        msg, turn.ask, turn.permissions, workbuddy=True
                    )
                    turn.ensure_active()
                    proc.send(reply)
                elif kind == "system" and msg.get("subtype") == "init":
                    if any(
                        "agent_for_research" in str(e)
                        for e in (msg.get("mcp_server_errors") or [])
                    ):
                        turn.on_status("科研工具未能连接，WorkBuddy 仍可继续回答。")
                    turn.on_session(msg.get("session_id") or session)
                    if model := clean(msg.get("model")):
                        turn.report(model, turn.effort)
                elif kind == "stream_event" and not msg.get("parent_tool_use_id"):
                    event = msg.get("event") or {}
                    delta = event.get("delta") or {}
                    if delta.get("type") == "text_delta" and isinstance(
                        delta.get("text"), str
                    ):
                        pieces.append(delta["text"])
                        turn.text(delta["text"])
                    if event.get("type") in {"content_block_stop", "message_stop"}:
                        turn.on_flush(True)
                elif kind == "assistant" and not msg.get("parent_tool_use_id"):
                    envelope = msg.get("message") or {}
                    if model := clean(envelope.get("model")):
                        turn.report(model, turn.effort)
                    for block in envelope.get("content") or []:
                        if isinstance(block, dict) and block.get("type") == "tool_use":
                            name = block.get("name")
                            params = block.get("input")
                            if name == "DeferExecuteTool" and isinstance(params, dict):
                                name = params.get("toolName")
                            if name in ("WebSearch", "WebFetch"):
                                turn.tool_status("客户端正在联网检索…")
                            elif str(name).startswith(
                                ("mcp__browser__", "mcp__plugin_browser_use_browser__")
                            ):
                                turn.tool_status("WorkBuddy 正在操作浏览器…")
                            else:
                                turn.tool_status("客户端正在调用工具…")
                elif kind == "result":
                    done = True
                    if msg.get("is_error") or msg.get("subtype") != "success":
                        if any(
                            w in str(msg.get("result", "")).lower()
                            for w in (
                                "authentication required",
                                "not logged in",
                                "/login",
                            )
                        ):
                            raise ClientError(SIGN_IN)
                        raise ClientError(
                            "WorkBuddy 本轮未完成，请检查客户端登录、用量或模型。"
                        )
                    turn.on_session(msg.get("session_id") or session)
                    return str(msg.get("result") or "".join(pieces))
        finally:
            if not done:
                interrupt_claude(proc)
            turn.on_flush(True)
