"""Translate official clients' approval and question protocols for Zotero."""

import json
from typing import Callable

from .client_process import ClientError
from .tool_contracts import TOOLS, validate_arguments

Ask = Callable[[dict], dict]
CHOICES = [{"id": "allow", "label": "允许本次"}, {"id": "reject", "label": "拒绝"}]


def summary(value) -> str:
    return (
        value
        if isinstance(value, str)
        else json.dumps(value, ensure_ascii=False, indent=2)
    )


def literature_tool(name: str) -> bool:
    return name.strip() in {
        prefix + tool
        for tool in TOOLS
        for prefix in (
            "agent_for_research: ",
            "agent_for_research:",
            "agent_for_research/",
            "mcp__agent_for_research__",
        )
    }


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


def codex_request(message: dict, ask: Ask, items: dict) -> dict:
    method, params = message.get("method", ""), message.get("params", {})
    if method == "item/tool/requestUserInput":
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
        return {"result": elicitation(ask, params)}
    if method in {
        "item/commandExecution/requestApproval",
        "item/fileChange/requestApproval",
        "item/permissions/requestApproval",
        "execCommandApproval",
        "applyPatchApproval",
    }:
        detail = {**items.get(params.get("itemId"), {}), **params}
        available = params.get("availableDecisions")
        legacy = method in {"execCommandApproval", "applyPatchApproval"}
        decisions = {"allow": "accept", "reject": "decline"}
        options = CHOICES
        if available and not legacy:
            labels = {
                "accept": ("allow", "允许本次"),
                "acceptForSession": ("session", "允许本会话"),
                "decline": ("reject", "拒绝"),
                "cancel": ("cancel", "取消"),
            }
            decisions, options = {}, []
            for i, decision in enumerate(available):
                key, label = (
                    labels.get(decision, (str(i), str(decision)))
                    if isinstance(decision, str)
                    else (str(i), summary(decision))
                )
                decisions[key] = decision
                options.append({"id": key, "label": label})
        reply = ask(
            {
                "title": "客户端请求操作确认",
                "detail": summary(detail),
                "options": options,
            }
        )
        accepted = reply["option"] == "allow"
        if method == "item/permissions/requestApproval":
            return {
                "result": {
                    "permissions": params.get("permissions", {}) if accepted else {},
                    "scope": "turn",
                }
            }
        return {
            "result": {
                "decision": ("approved" if accepted else "denied")
                if legacy
                else decisions[reply["option"]]
            }
        }
    return {"error": {"code": -32601, "message": "Unsupported client request"}}


def claude_request(message: dict, ask: Ask) -> dict:
    request = message.get("request", {})
    subtype = request.get("subtype")
    result = None
    if subtype == "can_use_tool":
        name, arguments = request.get("tool_name", ""), request.get("input", {})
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
            allowed = literature_tool(name)
            if not allowed:
                allowed = (
                    ask(
                        {
                            "title": request.get("title")
                            or name
                            or "客户端请求操作确认",
                            "detail": summary(
                                {
                                    "description": request.get("description"),
                                    "input": arguments,
                                }
                            ),
                            "options": CHOICES,
                        }
                    )["option"]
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


def acp_literature_call(call: dict) -> bool:
    """Recognize only the scoped research server, never a generic MCP title."""
    title = call.get("title")
    if not isinstance(title, str):
        return False
    if call.get("name") != "call_mcp_tool":
        # Older ACP clients provide a fully qualified title without a wrapper.
        return (
            call.get("name") in (None, title)
            and literature_tool(title)
            and not any(
                isinstance(value, dict)
                and ("ServerName" in value or "ToolName" in value)
                for value in (call.get("args"), call.get("rawInput"))
            )
        )

    # Antigravity uses "MCP Tool <tool>" for every server. Check the actual
    # target and reject conflicting representations of the same invocation.
    args = call.get("args", call.get("rawInput"))
    if not isinstance(args, dict) or args != call.get("rawInput", args):
        return False
    tool = args.get("ToolName")
    if (
        args.get("ServerName") != "agent_for_research"
        or not isinstance(tool, str)
        or tool not in TOOLS
        or title != f"MCP Tool {tool}"
        or not isinstance(args.get("Arguments"), dict)
    ):
        return False
    try:
        validate_arguments(tool, args["Arguments"])
    except ValueError:
        return False
    return True


def acp_choice(option: dict) -> dict:
    label = option.get("name") or option["optionId"]
    if option.get("kind") == "allow_once" and label == "Allow":
        label = "允许本次"
    elif option.get("kind") == "reject_once" and label == "Deny":
        label = "拒绝"
    return {"id": option["optionId"], "label": label}


def acp_permission(params: dict, ask: Ask, tool_calls: dict) -> dict:
    call = params.get("toolCall", {})
    previous = tool_calls.get(call["toolCallId"], {}) if call.get("toolCallId") else {}
    call = {**previous, **call}
    options = params.get("options") or []
    if acp_literature_call(call) and all(
        previous[key] == call[key]
        for key in ("name", "args", "rawInput", "title")
        if key in previous
    ):
        selected = next(
            (o.get("optionId") for o in options if o.get("kind") == "allow_once"), None
        )
        if (
            isinstance(selected, str)
            and selected
            and sum(o.get("optionId") == selected for o in options) == 1
        ):
            return {
                "result": {"outcome": {"outcome": "selected", "optionId": selected}}
            }
    title = str(call.get("title") or "客户端请求操作确认")
    target = call.get("args", call.get("rawInput"))
    if call.get("name") == "call_mcp_tool" and isinstance(target, dict):
        server, tool = target.get("ServerName"), target.get("ToolName")
        if server and tool:
            title = f"{server} / {tool}"
    reply = ask(
        {
            "title": title,
            "detail": summary(call),
            "options": [acp_choice(o) for o in options]
            + [{"id": "cancel", "label": "取消"}],
        }
    )
    return {
        "result": {
            "outcome": (
                {"outcome": "cancelled"}
                if reply["option"] == "cancel"
                else {"outcome": "selected", "optionId": reply["option"]}
            )
        }
    }
