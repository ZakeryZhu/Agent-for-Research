"""Map Zotero conversations to official client sessions and shared chat events."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import threading

from fastapi import HTTPException
from thesis_research.workspace import ChatTurn

from .client_adapters import ClientTurn, RUNNERS, probe
from .client_native import Forward, selected
from uuid import NAMESPACE_URL, uuid4, uuid5
from .client_process import ClientCancelled, ClientError
from .client_settings import (
    PermissionChanged,
    CLIENTS,
    check_scope,
    executable,
    is_harness_runtime,
    missing_hint,
    permission_scope,
    read,
    validate_selection,
)
from .client_history import audit_client_result, bind
from .client_visibility import private_context
from .client_sessions import Sessions, session_key
from . import client_recovery
from .scopes import ScopedRAG


def check_client(directory: Path, kind: str) -> dict:
    if kind not in CLIENTS:
        raise ClientError("不支持的客户端。")
    cfg = read(directory)["clients"][kind]
    command = executable(kind, cfg["executable"])
    if not command:
        return {
            "ready": False,
            "installed": False,
            "message": missing_hint(kind, cfg["executable"])
            or "未找到客户端，请先安装或在高级设置中指定程序路径。",
        }
    cwd = directory / "client-workspaces/check"
    cwd.mkdir(parents=True, exist_ok=True)
    try:
        return {
            "installed": True,
            "executable": command,
            "message": (
                "DeepSeek CLI 已连接。请在 Harness 中配置账号或 API，实际费用取决于所选渠道。"
                if is_harness_runtime(kind, command)
                else "客户端已连接。"
            ),
            **probe(kind, command, cwd),
        }
    except ClientError as exc:
        return {"ready": False, "installed": True, "message": str(exc)}
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        return {
            "ready": False,
            "installed": True,
            "message": "客户端检查未完成，请检查版本、登录和网络状态。",
        }


def fingerprint(scope: dict) -> str:
    sources = sorted((r["source_id"], r["sha256"]) for r in scope["attachments"])
    return hashlib.sha256(
        json.dumps([scope["selection"], sources], sort_keys=True).encode()
    ).hexdigest()


def chat_title(store, conversation, question):
    with store.connect() as db:
        first = db.execute(
            "SELECT question FROM research_tasks WHERE conversation_id=? ORDER BY rowid LIMIT 1",
            (conversation,),
        ).fetchone()
    return "[Zotero] " + " ".join((first[0] if first else question).split())[:58]


def legacy_session(sessions, runtime, conversation, kind, command, expected):
    # Upgrade a pre-continuity session only when its original policy matches.
    with runtime.store.connect() as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='client_task_sessions'"
        ).fetchone():
            return None
        previous = db.execute(
            """SELECT s.task_id,s.session FROM client_task_sessions s
            JOIN research_tasks t ON t.task_id=s.task_id WHERE t.conversation_id=? AND s.client=?
            ORDER BY t.rowid DESC LIMIT 1""",
            (conversation, kind),
        ).fetchone()
    if previous:
        saved = runtime.registry.task_scope(previous[0])
        if saved:
            for extra in ([], ["openalex-metadata-v2"]):
                key = hashlib.sha256(
                    json.dumps([fingerprint(saved), command, expected, *extra]).encode()
                ).hexdigest()
                if sessions.get(conversation, kind, key) == previous[1]:
                    return previous[1]
    return None


def mcp_config(runtime, task_id: str) -> dict:
    interpreter = Path(sys.executable)
    # The backend runs with pythonw on Windows. MCP needs stdin/stdout, so use
    # its sibling console interpreter (the client spawns it without a window).
    if interpreter.name.lower() == "pythonw.exe":
        interpreter = interpreter.with_name("python.exe")
    if not interpreter.is_file():
        raise ClientError("科研工具运行程序缺失，请重新安装本地运行组件。")
    return {
        "command": str(interpreter),
        "args": [
            "-m",
            "zotero_research.cli",
            "--home",
            str(runtime.directory.parent.parent),
            "--profile",
            runtime.namespace,
            "--task",
            task_id,
            "mcp",
            "serve",
        ],
        "env": {
            "PYTHONUTF8": "1",
            "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
        },
    }


def task_detail(runtime, task: dict) -> dict:
    from .history_archive import archived_rag

    scope = runtime.registry.task_scope(task["task_id"]) or {
        "sources": [],
        "attachments": [],
        "selection": {"mode": "all"},
    }
    rag = ScopedRAG(
        archived_rag(runtime.base_rag(), runtime.directory, scope),
        scope,
        registry=runtime.registry,
    )
    refs = audit_client_result(
        task.get("result") or "", task["task_id"], rag, runtime.store
    )[1]
    return task | {
        "safety": {},
        "read_chunk_ids": runtime.store.read_ids(task["task_id"]),
        "references": refs,
        "evidence": [],
        "messages": [],
        "events": runtime.store.events(task["task_id"]),
    }


def start(workspace, conversation, request, *, plan=None) -> dict:
    runtime = workspace.runtime
    kind = request.agent_backend
    cfg = read(runtime.directory)["clients"][kind]
    model = cfg["model"] if request.model is None else request.model.strip()
    effort = (
        cfg["effort"]
        if request.reasoning_choice is None
        else request.reasoning_choice.strip()
    )
    if effort == "default":
        effort = ""
    validate_selection(model, effort)
    if not cfg["enabled"]:
        raise HTTPException(422, "请先在设置中启用此客户端。")
    command = executable(kind, cfg["executable"])
    if not command:
        raise HTTPException(
            422, "未找到客户端，请在设置的“客户端直连”中安装并检查连接。"
        )
    if not request.question.strip():
        raise HTTPException(422, "请输入问题")
    # Plugin browser/Tinyfish flags do not control the client's native web tools.
    scope = runtime.registry.snapshot(request.scope, allow_online_only=True)
    quote = workspace._quote_for_scope(conversation, request.quote, scope)
    try:
        tid, mid, created = workspace.store.prepare_chat_turn(
            conversation,
            request.question.strip(),
            model or CLIENTS[kind],
            request.request_id,
            quote,
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(
            404 if isinstance(exc, KeyError) else 409,
            "会话不存在" if isinstance(exc, KeyError) else str(exc),
        ) from None
    if not created:
        return {
            "conversation_id": conversation,
            "task_id": tid,
            "message_id": mid,
            "created": False,
            "scope": scope["coverage"],
        }
    scope["task_id"] = tid
    runtime.registry.save_scope(tid, scope)
    with workspace.store.connect() as db:
        db.execute(
            "UPDATE research_tasks SET route_reason=? WHERE task_id=?",
            ("client:" + kind, tid),
        )
    expected = permission_scope(cfg)
    # A native session may remember client-side rules. Never resume
    # across a revocation, even when the old mode is later restored.
    skill = getattr(request, "custom_skill", None)
    skill_prompt = skill.prompt() if skill else ""
    visible = cfg["show_thread"]
    # Never resume a non-persistent turn in the client's public store.
    # Codex archives and resumes in place, so its identity stays constant.
    isolated = kind != "codex" and not visible
    session_slot = kind + ":private" if isolated else kind
    scope_key = session_key(command, expected, skill_prompt)
    desktop = kind == "codex"
    desktop_openalex = runtime.settings.openalex_enabled() if desktop else None
    if desktop:
        # Explicit Codex mode changes keep the conversation. Revocation,
        # account/executable changes and visibility changes retire it.
        scope_key = session_key(
            command,
            [
                "codex-desktop-v1",
                cfg.get("desktop_epoch", 0),
                visible,
                cfg.get("permission_mode") == "follow",
                desktop_openalex,
            ],
            skill_prompt,
        )
    history_key = client_recovery.identity(kind, command, cfg, skill_prompt)
    client_recovery.register_turn(
        workspace.store, conversation, tid, history_key, scope_key
    )
    turn = ChatTurn(tid, mid, quote, workspace.store)
    with workspace.lock:
        workspace.jobs[tid] = turn

    def status(text):
        turn.flush()
        workspace.store.record_event(
            tid, "客户端", "客户端状态", {"text": text[:400], "client": kind}
        )

    def worker():
        try:

            def check_policy():
                check_scope(runtime.directory, kind, expected)

            check_policy()
            sessions = Sessions(runtime.directory)
            mcp = mcp_config(runtime, tid)
            openalex = (
                desktop_openalex if desktop else runtime.settings.openalex_enabled()
            )
            mcp["env"]["ZRA_DIRECT"] = "1"
            if openalex:
                mcp["env"]["ZRA_OPENALEX"] = "1"
            mode = selected(kind, cfg["permission_mode"])
            persistent = visible or kind in {"antigravity", "deepseek"}
            if desktop:
                # The server can keep its MCP process after a proxy goes away.
                # Its binding is usable only while pipe() holds this turn.
                mcp["env"]["ZRA_NATIVE_LINK"] = uuid5(
                    NAMESPACE_URL, f"{runtime.directory}/{conversation}/{scope_key}"
                ).hex
                persistent = True
            elif persistent:
                mcp["env"]["ZRA_NATIVE_LINK"] = uuid4().hex

            # The client remembers conversation context. Evidence receipts and the
            # MCP capability remain bound to the selection and the current task.
            evidence_key = hashlib.sha256(
                json.dumps([fingerprint(scope), scope_key]).encode()
            ).hexdigest()
            session = sessions.get(conversation, session_slot, scope_key)
            if kind == "deepseek":
                from . import deepseek_defaults as dsh, deepseek_session

                if dsh.supported(command):
                    # Desktop's default is for new sessions only. On resume the
                    # native log already owns the sandbox and approval policy.
                    if not session:
                        mode = dsh.current()[0]
                    else:
                        actual = deepseek_session.saved_mode(
                            deepseek_session.workspace(runtime.directory, conversation),
                            visible,
                            session,
                        )
                        mode = actual if actual in dsh.MODES_DSH else "follow"
            legacy = ""
            ephemeral = isolated and kind in {"workbuddy", "claude"}
            legacy += client_recovery.context(
                workspace.store,
                conversation,
                tid,
                history_key,
                scope_key,
                resumed=bool(session),
                ephemeral=ephemeral,
            )
            if ephemeral and session:
                legacy += private_context(workspace.store, conversation, kind, session)
            status(
                "正在连接 "
                + CLIENTS[kind]
                + ("，继续当前会话…" if session else "，创建客户端会话…")
            )
            workspace_key = hashlib.sha256((conversation + kind).encode()).hexdigest()[
                :32
            ]
            cwd = runtime.directory / "client-workspaces" / workspace_key
            cwd.mkdir(parents=True, exist_ok=True)
            from . import client_history

            anchor, inherited = None, ""
            if not session or ephemeral:
                anchor, inherited = client_history.branch_input(
                    workspace.store, conversation, history_key, scope_key, desktop
                )
            context = [inherited, legacy, skill_prompt]
            if quote:
                context.append(json.dumps({"quote": quote}, ensure_ascii=False))
            prompt = "\n".join(
                section for section in (*context, request.question) if section
            )

            def delta(text, *, replace=False):
                turn.on_delta(text, replace=replace)

            native_id = None

            def connected(value):
                nonlocal native_id
                native_id = value
                if getattr(client, "live_pipe", None) is not None:
                    client.live_pipe.afr_session = value
                sessions.save(conversation, session_slot, scope_key, value)
                bind(
                    workspace.store,
                    tid,
                    kind,
                    value,
                    scope_key=evidence_key,
                    resumed_from=session,
                    forked=bool(anchor),
                )

            last_run = None

            last_tokens = None

            def tokens(value):
                from .token_usage import count

                nonlocal last_tokens
                if value == last_tokens:
                    return
                last_tokens = value
                usage = value.get("usage", {})
                hits = value.get("cached_tokens")
                incoming = usage.get("input_tokens")
                cache = (
                    {"hit_tokens": hits, "miss_tokens": incoming - hits}
                    if count(hits) and count(incoming) and hits <= incoming
                    else None
                )
                workspace.store.record_event(
                    tid,
                    "客户端",
                    "客户端用量",
                    {
                        "session": value.get("session"),
                        "usage": usage,
                        "prompt_cache": cache,
                    },
                )

            def report(model_id, level):
                nonlocal last_run
                run = {
                    "client": kind,
                    "name": CLIENTS[kind],
                    "model": model_id,
                    "effort": level,
                    "permission_mode": mode,
                    "reused": bool(
                        getattr(getattr(client, "live_pipe", None), "afr_reused", False)
                    ),
                }
                if kind == "codex" and native_id and cfg.get("show_thread", True):
                    run["codex_thread"] = native_id
                if run == last_run:
                    return
                with workspace.store.connect() as db:
                    db.execute(
                        "UPDATE research_tasks SET client_run_json=?,model=? WHERE task_id=? AND status='running'",
                        (json.dumps(run), model_id or CLIENTS[kind], tid),
                    )
                last_run = run

            def cleanup_warning(text):
                status(text)
                run = dict(last_run or {"client": kind, "name": CLIENTS[kind]})
                run["cleanup_warning"] = text
                with workspace.store.connect() as db:
                    db.execute(
                        "UPDATE research_tasks SET client_run_json=? WHERE task_id=? AND status='running'",
                        (json.dumps(run), tid),
                    )

            client = ClientTurn(
                command,
                cwd,
                model,
                session,
                mcp,
                prompt,
                turn.cancelled,
                delta,
                connected,
                status,
                effort=effort,
                chat_title=chat_title(workspace.store, conversation, request.question),
                show_thread=visible,
                archived_by_plugin=bool(
                    kind == "codex"
                    and (
                        (session and sessions.is_archived(session))
                        or (not visible and anchor and sessions.is_archived(anchor[0]))
                    )
                ),
                on_archive=sessions.mark_archived,
                permissions=Forward(),
                on_usage=report,
                on_tokens=tokens,
                on_flush=turn.flush,
                on_replace=lambda text: delta(text, replace=True),
                on_cleanup_warning=cleanup_warning,
                check_policy=check_policy,
                on_request=lambda value: workspace.client_requests.ask(
                    tid,
                    turn.cancelled,
                    value | {"client": CLIENTS[kind]},
                    check=client.ensure_active,
                ),
            )
            if desktop:
                client.fork_from = anchor
                client.save_turn = lambda thread, turn_id: (
                    client_history.remember_codex_turn(
                        workspace.store, tid, thread, turn_id
                    )
                )
                client.account_usage = lambda thread, snapshot: (
                    client_history.usage_delta(workspace.store, thread, snapshot)
                )
                client.on_question = lambda value: workspace.client_requests.defer(
                    tid, turn.cancelled, value | {"client": CLIENTS[kind]}
                )
            client.native_mode = mode if mode is not None else "follow"
            client.current_task = tid
            if persistent:
                client.live_slot = (
                    runtime.directory,
                    kind,
                    (conversation, scope_key, model, effort, openalex, mode),
                )
            answer = RUNNERS[kind](client)
            if turn.cancelled.is_set():
                raise ClientCancelled()
            if not answer.strip():
                raise ClientError("客户端没有返回回答，请检查客户端状态后重试。")
            check_policy()

            current_scope = runtime.registry.task_scope(tid) or scope
            rag = ScopedRAG(
                runtime.base_rag(), current_scope, registry=runtime.registry
            )
            _, refs = audit_client_result(answer, tid, rag, workspace.store)
            workspace.store.finish_chat_turn(
                tid,
                mid,
                "completed",
                "completed",
                answer,
                "",
                [r["chunk_id"] for r in refs],
                answer,
            )
        except Exception as caught:
            exc: Exception = caught
            if turn.cancelled.is_set():
                workspace.store.finish_chat_turn(
                    tid, mid, "failed", "cancelled", turn.partial, "", [], ""
                )
                return
            # A transport may report an interrupted tool before its next
            # policy poll. Distinguish that race from a user pressing Stop.
            try:
                check_policy()
            except PermissionChanged as policy_error:
                exc = policy_error
            if isinstance(exc, ClientCancelled):
                workspace.store.finish_chat_turn(
                    tid, mid, "failed", "cancelled", turn.partial, "", [], ""
                )
                return
            changed = isinstance(exc, PermissionChanged)
            message = (
                str(exc)
                if isinstance(exc, ClientError)
                else "客户端任务未完成，请检查客户端连接和登录状态。"
            )
            status(message)
            workspace.store.finish_chat_turn(
                tid,
                mid,
                "failed",
                "client_permission_changed" if changed else "client_failed",
                turn.partial or message,
                "",
                [],
                "",
            )
        finally:
            with workspace.lock:
                workspace.jobs.pop(tid, None)

    threading.Thread(target=worker, name="zra-client-" + tid, daemon=True).start()
    return {
        "conversation_id": conversation,
        "task_id": tid,
        "message_id": mid,
        "created": True,
        "scope": scope["coverage"],
    }
