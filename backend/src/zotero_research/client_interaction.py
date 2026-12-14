"""Translate official clients' approval and question protocols for Zotero."""

import json
from .client_actions import command_preview, tool_action
from .client_process import ClientError
from .client_permissions import (
    Ask,
    CHOICES,
    READ_TOOLS,
    TurnPermissions,
    requires_review,
    summary,
    verified_read,
)
from .codex_approval import action_approval, tool_approval, question_approval


def literature_tool(name: str) -> str | None:
    for prefix in (
        "agent_for_research: ",
        "agent_for_research:",
        "agent_for_research/",
        "mcp__agent_for_research__",
    ):
        if name.startswith(prefix) and name[len(prefix) :] in READ_TOOLS:
            return name[len(prefix) :]
    return None


def question_form(questions: list[dict], *, claude=False) -> list[dict]:
    return [
        {
            "id": str(q.get("question") if claude else q.get("id", i)),
            "question": str(q.get("question", "")),
            "secret": bool(q.get("isSecret")),
            "multiple": bool(q.get("multiSelect")),
            "options": [
                {
                    "label": str(o.get("label", "")),
                    "description": str(o.get("description", "")),
                }
                for o in q.get("options") or []
            ],
        }
        for i, q in enumerate(questions)
    ]


def ask_questions(ask: Ask, questions: list[dict]) -> dict:
    return ask(
        {
            "title": "客户端需要补充信息",
            "questions": questions,
            "options": [
                {"id": "submit", "label": "提交回答"},
                {"id": "cancel", "label": "取消"},
            ],
        }
    )


def elicitation(ask: Ask, params: dict) -> dict:
    schema = params.get("requestedSchema") or {}
    fields = [
        {
            "id": key,
            "question": spec.get("title") or key,
            "description": spec.get("description", ""),
            "required": key in schema.get("required", []),
            "type": spec.get("type", "string"),
            "secret": spec.get("format") == "password",
            "strict_options": bool(spec.get("enum")),
            "options": [{"label": str(v)} for v in spec.get("enum", [])],
        }
        for key, spec in schema.get("properties", {}).items()
    ]
    reply = ask(
        {
            "title": params.get("message") or "客户端需要补充信息",
            "detail": params.get("url", ""),
            "questions": fields,
            "options": [
                {"id": "submit", "label": "提交回答"},
                {"id": "cancel", "label": "取消"},
            ],
        }
    )
    if reply["option"] == "cancel":
        return {"action": "cancel"}
    content = {}
    for field in fields:
        raw = reply.get("answers", {}).get(field["id"], "")
        if not raw and not field["required"]:
            continue
        kind = field["type"]
        try:
            content[field["id"]] = (
                int(raw)
                if kind == "integer"
                else float(raw)
                if kind == "number"
                else raw.lower() == "true"
                if kind == "boolean"
                else json.loads(raw)
                if kind in {"object", "array"}
                else raw
            )
        except (ValueError, TypeError):
            raise ClientError("客户端回答格式无效，请重试。") from None
    return {"action": "accept", "content": content}


def codex_request(
    message: dict, ask: Ask, items: dict, permissions: TurnPermissions | None = None
) -> dict:
    policy = permissions or TurnPermissions()
    method, params = message.get("method", ""), message.get("params", {})
    if method == "item/tool/requestUserInput":
        approval = question_approval(params, policy, ask)
        if approval is not None:
            return {"result": approval}
        questions = question_form(params.get("questions", []))
        reply = ask_questions(ask, questions)
        return {
            "result": {
                "answers": {
                    q["id"]: {"answers": [reply["answers"].get(q["id"], "")]}
                    for q in questions
                }
                if reply["option"] != "cancel"
                else {}
            }
        }
    if method == "mcpServer/elicitation/request":
        approval = tool_approval(params, policy, ask)
        return {
            "result": approval if approval is not None else elicitation(ask, params)
        }
    if method in {
        "item/commandExecution/requestApproval",
        "item/fileChange/requestApproval",
        "item/permissions/requestApproval",
        "execCommandApproval",
        "applyPatchApproval",
    }:
        detail = {**items.get(params.get("itemId"), {}), **params}
        return {"result": action_approval(method, params, detail, policy, ask)}
    return {"error": {"code": -32601, "message": "Unsupported client request"}}


def claude_request(
    message: dict, ask: Ask, permissions: TurnPermissions | None = None
) -> dict:
    policy = permissions or TurnPermissions()
    request = message.get("request", {})
    subtype = request.get("subtype")
    result = None
    if subtype == "can_use_tool":
        name, arguments = request.get("tool_name", ""), request.get("input", {})
        if not isinstance(name, str):
            raise ClientError("客户端请求无效。")
        if name == "AskUserQuestion":
            reply = ask_questions(
                ask, question_form(arguments.get("questions", []), claude=True)
            )
            result = (
                {
                    "behavior": "allow",
                    "updatedInput": {**arguments, "answers": reply["answers"]},
                }
                if reply["option"] != "cancel"
                else {
                    "behavior": "deny",
                    "message": "The user cancelled this question.",
                }
            )
        else:
            tool = literature_tool(name)
            read = verified_read(tool, arguments)
            command = arguments.get("command") if isinstance(arguments, dict) else None
            action = tool_action(name, arguments)
            restricted = (
                not name
                or name in ("ExitPlanMode", "EnterPlanMode")
                or not isinstance(request.get("input"), dict)
                or requires_review(message, request)
                or any(
                    request.get(k)
                    for k in (
                        "blocked_path",
                        "agent_id",
                        "permission_mode_override",
                    )
                )
            )
            allowed = (
                policy.choose(
                    ask,
                    {
                        "title": name or "客户端请求操作确认",
                        "action": command_preview(command)
                        or request.get("description")
                        or request.get("title")
                        or "",
                        "detail": summary(arguments),
                        "options": CHOICES,
                    },
                    read_once="allow" if read and not restricted else None,
                    native_read=True,
                    action=action,
                    once="allow" if not restricted else None,
                    context=("claude", name, summary(arguments.get("workdir")))
                    if action
                    else (),
                )
                == "allow"
            )
            result = (
                {"behavior": "allow", "updatedInput": arguments}
                if allowed
                else {"behavior": "deny", "message": "The user declined this action."}
            )
    elif subtype == "elicitation":
        result = elicitation(ask, request)
    envelope = {"request_id": message.get("request_id")}
    if result is None:
        envelope.update(subtype="error", error="Unsupported client request")
    else:
        envelope.update(subtype="success", response=result)
    return {"type": "control_response", "response": envelope}


def acp_literature_call(call: dict, *, legacy_title: bool) -> bool:
    """Recognize only the scoped research server, never a generic MCP title."""
    title = call.get("title")
    if not isinstance(title, str):
        return False
    if call.get("name") != "call_mcp_tool":
        # Older ACP clients provide a fully qualified title without a wrapper.
        tool = literature_tool(title)
        if not tool or call.get("name") not in (None, title):
            return False
        if "args" not in call and "rawInput" not in call:
            return legacy_title
        args = call.get("args", call.get("rawInput"))
        return args == call.get("rawInput", args) and verified_read(tool, args)

    # Antigravity uses "MCP Tool <tool>" for every server. Check the actual
    # target and reject conflicting representations of the same invocation.
    args = call.get("args", call.get("rawInput"))
    if not isinstance(args, dict) or args != call.get("rawInput", args):
        return False
    tool = args.get("ToolName")
    return (
        args.get("ServerName") == "agent_for_research"
        and title == f"MCP Tool {tool}"
        and verified_read(tool, args.get("Arguments"))
    )


def acp_choice(option: dict) -> dict:
    label = option.get("name") or option["optionId"]
    if option.get("kind") == "allow_once" and label in ("Allow", "Allow once"):
        label = "允许本次"
    elif option.get("kind") == "reject_once" and label in ("Deny", "Reject"):
        label = "拒绝"
    elif option.get("kind") in ("allow_always", "reject_always"):
        return {
            "id": option["optionId"],
            "label": "始终允许" if option["kind"] == "allow_always" else "始终拒绝",
            "target": label,
        }
    return {"id": option["optionId"], "label": label}


def acp_permission(
    params: dict, ask: Ask, tool_calls: dict, permissions: TurnPermissions | None = None
) -> dict:
    policy = permissions or TurnPermissions()
    call = params.get("toolCall", {})
    previous = tool_calls.get(call["toolCallId"], {}) if call.get("toolCallId") else {}
    call = {**previous, **call}
    options = params.get("options") or []
    ids = [o.get("optionId") for o in options]
    valid = [
        o
        for o in options
        if isinstance(o.get("optionId"), str)
        and o["optionId"]
        and o["optionId"] not in ("cancel", "task_similar", "task_reads")
        and ids.count(o["optionId"]) == 1
        and (policy.mode == "native" or o.get("kind") in {"allow_once", "reject_once"})
    ]
    once = [o["optionId"] for o in valid if o.get("kind") == "allow_once"]
    consistent = (
        len(once) == 1
        and not requires_review(previous, call, params)
        and all(
            previous[key] == call[key]
            for key in ("name", "args", "rawInput", "title", "kind")
            if key in previous
        )
        and call.get("args", call.get("rawInput"))
        == call.get("rawInput", call.get("args"))
    )
    # Antigravity also classifies read-only MCP calls as "execute".
    inspectable = consistent and call.get("kind") in (
        None,
        "execute",
        "other",
        "read",
        "search",
        "fetch",
    )
    read = inspectable and acp_literature_call(
        call, legacy_title=policy.mode == "native"
    )
    title = str(call.get("title") or "客户端请求操作确认")
    target = call.get("args", call.get("rawInput"))
    # DSH sends title + rawInput on the preceding tool_call, then just the ID.
    # Antigravity sends a tool name and often uses the whole command as title.
    name = call.get("name") or (
        title if call.get("kind") == "other" and "rawInput" in call else ""
    )
    delegated = (
        consistent
        and isinstance(target, dict)
        and isinstance(name, str)
        and (bool(name) or bool(call.get("title")))
        and (inspectable or call.get("kind") in ("edit", "delete", "move"))
    )
    action = (
        tool_action(name, target)
        if inspectable and not read and isinstance(target, dict)
        else None
    )
    preview = ""
    detail = dict(call)
    if isinstance(target, dict):
        command = target.get("CommandLine", target.get("command"))
        if isinstance(command, str):
            title = "执行命令"
            preview = command_preview(command)
            if detail.get("title") == command:
                detail.pop("title")
            if "args" in detail and detail.get("rawInput") == target:
                detail.pop("rawInput")
        elif read:
            preview = str(target.get("ToolName") or "")
        elif not action:
            preview = str(target.get("toolSummary") or target.get("description") or "")[
                :140
            ]
    if call.get("name") == "call_mcp_tool" and isinstance(target, dict):
        server, tool = target.get("ServerName"), target.get("ToolName")
        if server and tool:
            title = f"{server} / {tool}"
    request = {
        "title": command_preview(title),
        "action": preview,
        "detail": summary(detail),
        "options": [acp_choice(o) for o in valid] + [{"id": "cancel", "label": "取消"}],
    }
    if any(o.get("kind") in {"allow_always", "reject_always"} for o in valid):
        request["scope_note"] = "始终允许或始终拒绝可能影响以后的任务，由客户端保存。"
    choice = policy.choose(
        ask,
        request,
        read_once=once[0] if read else None,
        native_read=True,
        action=action,
        once=once[0] if delegated else None,
        context=(
            "acp",
            str(params.get("sessionId")),
            name,
            summary(target.get("Cwd")),
            summary(target.get("workdir")),
        )
        if action and isinstance(target, dict)
        else (),
    )
    return {
        "result": {
            "outcome": (
                {"outcome": "cancelled"}
                if choice == "cancel"
                else {"outcome": "selected", "optionId": choice}
            )
        }
    }
