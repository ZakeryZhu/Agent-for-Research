"""Codex app-server approval envelopes. Never infer permission from a prompt."""

from .client_actions import codex_command_action, command_preview, origin_action
from .client_settings import BROWSER_APPS
from .client_native import Forward
from .client_permissions import (
    Ask,
    TurnPermissions,
    refusal_arguments,
    requires_review,
    summary,
    verified_read,
)

SESSION_NOTE = "本会话授权适用于同一工具的后续调用，参数可能改变，也可能涉及其他网站。"
ACCESS_NOTE = (
    "此授权由客户端管理，可能延续到其他网站。关闭客户端连接后可能需要重新授权。"
)
ONCE_NOTE = "客户端仅提供单次授权，后续访问可能需要再次确认。"
UNKNOWN_NOTE = "客户端未提供完整的授权范围，仅可确认本次请求。"
REVIEW_NOTE = "此操作需要单独确认，不能授予会话权限。"
LABELS = {
    "accept": ("allow", "允许本次"),
    "acceptForSession": ("session", "允许本会话"),
    "decline": ("reject", "拒绝"),
    "cancel": ("cancel", "取消"),
}


def _choices(session: bool) -> list[dict]:
    return [
        {"id": key, "label": label}
        for key, label in LABELS.values()
        if session or key != "session"
    ]


def _identity(name) -> bool:
    return (
        isinstance(name, str)
        and name.isprintable()
        and bool(name)
        and name == name.strip()
    )


def _restricted(*records: dict) -> bool:
    return requires_review(*records) or any(
        value.get(key) is not None
        for record in records
        for value in (record, record.get("_meta", {}))
        for key in ("permissions", "approvalId", "proposedExecpolicyAmendment")
    )


def _offers_session(persist) -> bool:
    return persist == "session" or (
        isinstance(persist, list)
        and all(isinstance(scope, str) for scope in persist)
        and persist.count("session") == 1
    )


def _computer_use_app(params: dict, meta: dict) -> str | None:
    """Codex Computer Use requests an app, without an MCP tool name."""
    args = meta.get("tool_params")
    persist = meta.get("persist")
    if (
        params.get("serverName") not in ("node_repl", "cua_repl")
        or params.get("environmentId") not in (None, "local")
        or meta.get("codex_approval_kind") != "mcp_tool_call"
        or meta.get("connector_id") != "computer-use"
        or meta.get("connector_name") != "Computer Use"
        or not all(
            _identity(v)
            for v in (params.get("threadId"), params.get("turnId"), meta.get("callId"))
        )
        or set(params)
        - {
            "serverName",
            "environmentId",
            "threadId",
            "turnId",
            "mode",
            "message",
            "requestedSchema",
            "_meta",
        }
        or set(meta)
        - {
            "callId",
            "codex_approval_kind",
            "connector_id",
            "connector_name",
            "persist",
            "riskLevel",
            "tool_params",
            "tool_params_display",
            "x-codex-turn-metadata",
        }
        or meta.get("riskLevel") not in ("high", "medium", "low", None)
        or set(params["requestedSchema"]) - {"type", "properties", "required"}
        or not isinstance(args, dict)
        or set(args) != {"app"}
        or not isinstance(args["app"], str)
        or args["app"] not in BROWSER_APPS
        or not isinstance(persist, list)
        or not persist
        or not all(scope in ("session", "always") for scope in persist)
        or len(persist) != len(set(persist))
        or requires_review(meta.get("x-codex-turn-metadata", {}))
    ):
        return None
    app = args["app"]
    name = BROWSER_APPS[app]
    # Reject conflicting display metadata, never use it to identify an app.
    if (
        meta.get("tool_params_display")
        != [{"display_name": "App", "name": "app", "value": name}]
        or params.get("message") != f"Allow Codex to use {name}?"
    ):
        return None
    return app


def _app_approval(
    app: str, meta: dict, request: dict, policy: TurnPermissions | Forward, ask: Ask
) -> dict:
    scopes = meta["persist"]
    store = policy.browser_access if "always" in scopes else None
    if store and not (policy.refused and policy.refused(request)) and store(app, False):
        return {"action": "accept"}
    options = _choices("session" in scopes)
    if store:
        options.insert(
            -2,
            {
                "id": "remember_browser",
                "label": "始终允许",
                "target": BROWSER_APPS[app],
            },
        )
    request.update(
        title="控制浏览器",
        action=BROWSER_APPS[app],
        detail=summary(meta["tool_params"]),
        options=options,
        scope_note="允许控制整个浏览器，包括已登录的页面。始终允许仅对本插件中的此客户端生效，可在「客户端直连」中撤销。"
        if store
        else "允许控制整个浏览器，包括已登录的页面。",
    )
    choice = policy.choose(ask, request)
    if choice == "remember_browser" and store:
        # Do not change global app access in Codex. Recheck locally on every request.
        store(app, True)
        return {"action": "accept"}
    if choice == "session":
        return {"action": "accept", "_meta": {"persist": "session"}}
    return {
        "action": {"allow": "accept", "reject": "decline", "cancel": "cancel"}[choice]
    }


def _local_read(params: dict, meta: dict) -> bool:
    return (
        params.get("serverName") == "agent_for_research"
        and params.get("environmentId") in (None, "local")
        and meta.get("codex_approval_kind") == "mcp_tool_call"
        and meta.get("connector_id") is None
        and meta.get("tool_annotations", {}).get("readOnlyHint") is True
        and verified_read(meta.get("tool_name"), meta.get("tool_params"))
    )


def _mcp_operation(params: dict, meta: dict, message) -> list:
    server, tool = params.get("serverName"), meta.get("tool_name")
    arguments = refusal_arguments(meta.get("tool_params"))
    if not (_identity(server) and _identity(tool) and isinstance(arguments, dict)):
        arguments = [
            message,
            meta.get("tool_params_display"),
            meta.get("origin"),
            arguments,
        ]
    return [
        "mcp",
        server,
        tool,
        meta.get("connector_id"),
        params.get("environmentId"),
        arguments,
    ]


def tool_approval(
    params: dict, policy: TurnPermissions | Forward, ask: Ask
) -> dict | None:
    """Only tagged empty forms are approvals. Leave questions and URL flows alone."""
    meta = params.get("_meta")
    schema = params.get("requestedSchema")
    if (
        params.get("mode") != "form"
        or not isinstance(meta, dict)
        or meta.get("codex_approval_kind") not in ("mcp_tool_call", "browser_auth")
        or not isinstance(schema, dict)
        or schema.get("type") != "object"
        or schema.get("properties") != {}
        or schema.get("required", []) != []
        or params.get("url") is not None
    ):
        return None
    server, tool = params.get("serverName"), meta.get("tool_name")
    if policy.mode == "forward":
        scopes = meta.get("persist", [])
        if isinstance(scopes, str):
            scopes = [scopes]
        if not isinstance(scopes, list):
            scopes = []
        choices = _choices("session" in scopes)
        website = server == "cua_repl" and tool == "access_browser_origin"
        if "always" in scopes:
            choices.insert(
                -2,
                {
                    "id": "always",
                    "label": "始终允许",
                    "target": ""
                    if website
                    else str(meta.get("tool_params_display") or tool or server),
                },
            )
        choice = ask(
            {
                "title": "网站访问"
                if website
                else f"{server} / {tool}"
                if tool
                else "Codex",
                "action": summary(params.get("message", "")),
                "detail": summary(
                    meta.get("tool_params") or meta.get("tool_params_display") or {}
                ),
                "options": choices,
                "access_request": True,
            }
        )["option"]
        if choice in ("session", "always") and choice in scopes:
            return {"action": "accept", "_meta": {"persist": choice}}
        return {
            "action": {"allow": "accept", "reject": "decline", "cancel": "cancel"}[
                choice
            ]
        }
    browser = meta["codex_approval_kind"] == "browser_auth"
    arguments = meta.get("tool_params")
    origin = (
        arguments.get("origin") if isinstance(arguments, dict) else None
    ) or meta.get("origin")
    # A display title, tool_params_display or origin in free text is not an
    # identity. In particular, do not invent a "Browser" tool for browser_auth.
    named = _identity(server) and _identity(tool)
    complete = named and isinstance(arguments, dict)
    restricted = _restricted(params, arguments if isinstance(arguments, dict) else {})
    eligible = (
        complete and not restricted and params.get("environmentId") in (None, "local")
    )
    access = (
        origin_action(server, tool, meta)
        if eligible and isinstance(server, str) and isinstance(tool, str)
        else None
    )
    read = eligible and _local_read(params, meta)
    # A native tool-wide grant can cover different parameters. Keep scripts,
    # arbitrary connectors and unknown app controls out even when offered.
    session = bool(read or (browser and access)) and _offers_session(
        meta.get("persist")
    )
    group_reads = read and policy.mode == "task" and session
    group_origin = eligible and access and policy.mode == "task"
    request = {
        "title": f"{server} / {tool}" if named else "客户端请求操作确认",
        "action": summary(params.get("message", "")),
        "detail": summary(
            arguments if arguments is not None else meta.get("tool_params_display", {})
        ),
        "options": _choices(session and not group_reads and not group_origin),
        "access_request": True,
        "_operation": _mcp_operation(params, meta, params.get("message")),
    }
    if not restricted and (app := _computer_use_app(params, meta)):
        return _app_approval(app, meta, request, policy, ask)
    if isinstance(origin, str) and origin:
        request["action"] = origin + "\n" + request["action"]
    if restricted:
        request["scope_note"] = REVIEW_NOTE
    elif not eligible or (browser and not access):
        request["scope_note"] = UNKNOWN_NOTE
    elif not read and not (browser and access):
        request["scope_note"] = REVIEW_NOTE
    elif session:
        request["scope_note"] = ACCESS_NOTE if access else SESSION_NOTE
    else:
        request["scope_note"] = ONCE_NOTE
    choice = policy.choose(
        ask,
        request,
        read_once="allow"
        if group_reads or (read and policy.mode in ("full", "auto"))
        else None,
        action=access,
        once="allow" if access else None,
        context=(
            "codex-mcp",
            summary(params.get("threadId")),
            summary(params.get("turnId")),
            summary(params.get("environmentId")),
            summary(meta.get("connector_id")),
        ),
    )
    if choice == "session":
        return {"action": "accept", "_meta": {"persist": "session"}}
    return {
        "action": {"allow": "accept", "reject": "decline", "cancel": "cancel"}[choice]
    }


def question_approval(
    params: dict, policy: TurnPermissions | Forward, ask: Ask
) -> dict | None:
    """Older Codex clients send fixed MCP decisions as a single input question."""
    questions = params.get("questions") or []
    if (
        not isinstance(questions, list)
        or len(questions) != 1
        or not isinstance(questions[0], dict)
    ):
        return None
    q = questions[0]
    options = q.get("options")
    if (
        not _identity(q.get("id"))
        or not q["id"].startswith("mcp_tool_call_approval_")
        or q.get("header") != "Approve app tool call?"
        or q.get("isOther")
        or q.get("isSecret")
        or not isinstance(options, list)
        or not all(isinstance(o, dict) and _identity(o.get("label")) for o in options)
    ):
        return None
    labels = [o["label"] for o in options]
    if labels.count("Allow") != 1 or labels.count("Cancel") != 1:
        return None
    # A legacy question can name a session decision without identifying its
    # scope. The label alone is never sufficient, including in full mode.
    meta = params["_meta"] if isinstance(params.get("_meta"), dict) else {}
    args = meta.get("tool_params")
    restricted = _restricted(
        params, q, *options, args if isinstance(args, dict) else {}
    )
    read = not restricted and _local_read(params, meta)
    session = (
        read
        and _identity(q.get("question"))
        and len(labels) == 3
        and "Allow for this session" in labels
    )
    request = {
        "title": f"agent_for_research / {meta['tool_name']}"
        if read
        else "客户端请求操作确认",
        "action": q.get("question", ""),
        "options": [o for o in _choices(session) if o["id"] != "reject"],
        "access_request": True,
        "_operation": _mcp_operation(params, meta, q.get("question")),
    }
    if restricted:
        request["scope_note"] = REVIEW_NOTE
    elif not read:
        request["scope_note"] = UNKNOWN_NOTE
    else:
        request["scope_note"] = SESSION_NOTE if session else ONCE_NOTE
    choice = policy.choose(ask, request)
    label = {"allow": "Allow", "session": "Allow for this session", "cancel": "Cancel"}[
        choice
    ]
    return {"answers": {q["id"]: {"answers": [label]}}}


def action_approval(
    method: str, params: dict, detail: dict, policy: TurnPermissions | Forward, ask: Ask
) -> dict:
    extra = method == "item/permissions/requestApproval"
    legacy = method in {"execCommandApproval", "applyPatchApproval"}
    file_change = method in {"item/fileChange/requestApproval", "applyPatchApproval"}
    available = params.get("availableDecisions")
    command = params.get("command")
    restricted = (
        _restricted(params, detail)
        or params.get("kind", "command") != "command"
        or params.get("environmentId") not in (None, "local")
    )
    if legacy:
        available = ["accept", "decline"]
    elif available is None:
        available = ["accept", "decline", "cancel"]
    elif not isinstance(available, list):
        available = []
    # Never synthesize a session or reuse an ambiguous one-shot decision.
    delegated = (
        not restricted
        and method == "item/commandExecution/requestApproval"
        and isinstance(command, str)
        and bool(command.strip())
        and available.count("accept") == 1
    )
    group = (
        codex_command_action(command)
        if delegated and isinstance(command, str)
        else None
    )
    session = (
        bool(group)
        and policy.mode != "task"
        and available.count("acceptForSession") == 1
    )
    if policy.mode == "forward":
        session = available.count("acceptForSession") == 1
    decisions, options = {}, []
    for i, decision in enumerate(available):
        if isinstance(decision, str) and decision in LABELS:
            key, label = LABELS[decision]
            if key in decisions or key == "session" and not session:
                continue
            if extra and key == "allow":
                label = "允许本轮"
            if extra and key == "cancel":
                continue
        elif (
            isinstance(decision, dict)
            and (policy.mode == "forward" or (policy.mode == "native" and group))
            and list(decision)
            in (["acceptWithExecpolicyAmendment"], ["applyNetworkPolicyAmendment"])
        ):
            key, label = str(i), "保存客户端规则"
        else:
            continue
        decisions[key] = decision
        option = {"id": key, "label": label}
        if isinstance(decision, dict):
            rule = decision.get("acceptWithExecpolicyAmendment", {})
            network = decision.get("applyNetworkPolicyAmendment", {})
            if not isinstance(rule, dict) or not isinstance(network, dict):
                continue
            option["target"] = summary(
                rule.get("execpolicy_amendment")
                or network.get("network_policy_amendment")
                or decision
            )
        options.append(option)
    if not any(key in decisions for key in ("reject", "cancel")):
        decisions["reject"] = "decline"
        options.append({"id": "reject", "label": "拒绝"})
    action = (
        params.get("permissions", {})
        if extra
        else params.get("grantRoot")
        or detail.get("command")
        or detail.get("reason")
        or ""
    )
    request = {
        "title": "申请额外权限" if extra else "修改文件" if file_change else "执行命令",
        "action": command_preview(action)
        if isinstance(action, str) and not file_change
        else summary(action),
        "detail": summary(detail),
        "options": options,
        "_operation": [
            method,
            detail.get("cwd"),
            detail.get("environmentId"),
            (detail.get("changes") or params.get("itemId"))
            if file_change
            else command or action,
        ],
    }
    if session:
        request["scope_note"] = "本会话内，客户端可重复使用所示权限。"
    elif restricted or extra or file_change:
        request["scope_note"] = REVIEW_NOTE
    choice = policy.choose(
        ask,
        request,
        action=group,
        once="allow" if group else None,
        context=(
            "codex-exec",
            *(
                summary(params.get(k))
                for k in ("threadId", "turnId", "environmentId", "cwd")
            ),
        ),
    )
    if extra:
        return {
            "permissions": params.get("permissions", {}) if choice == "allow" else {},
            "scope": "turn",
        }
    if legacy:
        return {"decision": "approved" if choice == "allow" else "denied"}
    return {"decision": decisions[choice]}
