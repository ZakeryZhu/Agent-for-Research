"""Codex app-server approval envelopes. Never infer permission from a prompt."""

from .client_actions import codex_command_action, command_preview, origin_action
from .client_permissions import (
    Ask,
    TurnPermissions,
    requires_review,
    summary,
    verified_read,
)

SESSION_NOTE = "本会话授权适用于同一工具的后续调用，参数可能改变，也可能涉及其他网站。"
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


def tool_approval(params: dict, policy: TurnPermissions, ask: Ask) -> dict | None:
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
        or schema.get("required")
    ):
        return None
    server, tool = params.get("serverName"), meta.get("tool_name")
    browser = meta["codex_approval_kind"] == "browser_auth"
    arguments = meta.get("tool_params")
    origin = (
        arguments.get("origin") if isinstance(arguments, dict) else None
    ) or meta.get("origin")
    if browser and not tool:
        tool = "Browser"
    persist = meta.get("persist")
    hints = meta.get("tool_annotations") or {}
    eligible = (
        isinstance(server, str)
        and bool(server)
        and isinstance(tool, str)
        and bool(tool)
        and not requires_review(params)
        and isinstance(hints, dict)
        and not hints.get("destructiveHint")
    )
    session = (
        eligible
        and policy.mode in ("native", "task")
        and (persist == "session" or isinstance(persist, list) and "session" in persist)
    )
    access = (
        origin_action(server, tool, meta)
        if eligible
        and policy.mode == "task"
        and isinstance(server, str)
        and isinstance(tool, str)
        else None
    )
    delegated = eligible and not browser and isinstance(arguments, dict)
    read = (
        delegated
        and (policy.mode == "auto" or (policy.mode == "task" and session))
        and server == "agent_for_research"
        and params.get("environmentId") is None
        and not meta.get("connector_id")
        and hints.get("readOnlyHint") is True
        and verified_read(tool, arguments)
    )
    request = {
        "title": f"{server} / {tool}" if server and tool else "客户端请求操作确认",
        "action": params.get("message", ""),
        "detail": summary(
            arguments if arguments is not None else meta.get("tool_params_display", {})
        ),
        "options": _choices(session and not read and not access),
    }
    if isinstance(origin, str) and origin:
        request["action"] = origin + "\n" + request["action"]
    if session:
        request["scope_note"] = SESSION_NOTE
    choice = policy.choose(
        ask,
        request,
        read_once="allow" if read else None,
        action=access,
        once="allow" if delegated or access else None,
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


def question_approval(params: dict, policy: TurnPermissions, ask: Ask) -> dict | None:
    """Older Codex clients send fixed MCP decisions as a single input question."""
    questions = params.get("questions") or []
    if len(questions) != 1:
        return None
    q = questions[0]
    if (
        not str(q.get("id", "")).startswith("mcp_tool_call_approval_")
        or q.get("header") != "Approve app tool call?"
        or q.get("isOther")
        or q.get("isSecret")
    ):
        return None
    labels = [o.get("label") for o in q.get("options") or []]
    if "Allow" not in labels or "Cancel" not in labels:
        return None
    session = policy.mode in ("native", "task") and "Allow for this session" in labels
    request = {
        "title": "客户端请求操作确认",
        "action": q.get("question", ""),
        "options": [o for o in _choices(session) if o["id"] != "reject"],
    }
    if session:
        request["scope_note"] = SESSION_NOTE
    choice = policy.choose(ask, request)
    label = {"allow": "Allow", "session": "Allow for this session", "cancel": "Cancel"}[
        choice
    ]
    return {"answers": {q["id"]: {"answers": [label]}}}


def action_approval(
    method: str, params: dict, detail: dict, policy: TurnPermissions, ask: Ask
) -> dict:
    extra = method == "item/permissions/requestApproval"
    legacy = method in {"execCommandApproval", "applyPatchApproval"}
    file_change = method in {"item/fileChange/requestApproval", "applyPatchApproval"}
    available = params.get("availableDecisions")
    if legacy:
        available = ["accept", "decline"]
    elif available is None:
        available = ["accept", "decline", "cancel"]
        if extra or file_change:
            available.insert(1, "acceptForSession")
    decisions, options = {}, []
    for i, decision in enumerate(available):
        if isinstance(decision, str) and decision in LABELS:
            key, label = LABELS[decision]
            if key == "session" and (
                policy.mode not in ("native", "task")
                or params.get("kind") in ("humanCommand", "writeStdin")
            ):
                continue
            if extra and key == "allow":
                label = "允许本轮"
            if extra and key == "cancel":
                continue
        elif (
            isinstance(decision, dict)
            and policy.mode == "native"
            and method == "item/commandExecution/requestApproval"
            and params.get("kind", "command") == "command"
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
    delegated = (
        not extra
        and not params.get("grantRoot")
        and params.get("kind", "command") == "command"
        and not params.get("additionalPermissions")
        and not params.get("networkApprovalContext")
        and not params.get("approvalId")
        and not params.get("proposedNetworkPolicyAmendments")
        and not requires_review(detail)
        and "allow" in decisions
        and (file_change or bool(params.get("command")))
    )
    group = None
    if delegated and method == "item/commandExecution/requestApproval":
        group = codex_command_action(params.get("command", ""))
    if policy.mode == "task" and group:
        options = [o for o in options if o["id"] != "session"]
    request = {
        "title": "申请额外权限" if extra else "修改文件" if file_change else "执行命令",
        "action": command_preview(action)
        if isinstance(action, str) and not file_change
        else summary(action),
        "detail": summary(detail),
        "options": options,
    }
    if "session" in decisions:
        request["scope_note"] = "本会话内，客户端可重复使用所示权限。"
    choice = policy.choose(
        ask,
        request,
        action=group,
        once="allow" if delegated else None,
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
            "permissions": params.get("permissions", {})
            if choice in ("allow", "session")
            else {},
            "scope": "session" if choice == "session" else "turn",
        }
    if legacy:
        return {"decision": "approved" if choice == "allow" else "denied"}
    return {"decision": decisions[choice]}
