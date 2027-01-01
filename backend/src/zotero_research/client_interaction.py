"""Translate official clients' approval and question protocols for Zotero."""

import json
from .client_actions import command_preview, tool_action
from .workbuddy_reads import public_page
from .client_process import ClientError
from .client_native import Forward
from .client_permissions import (
    Ask,
    CHOICES,
    READ_TOOLS,
    TurnPermissions,
    refusal_arguments,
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
    if reply["option"] != "submit":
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
    message: dict,
    ask: Ask,
    items: dict,
    permissions: TurnPermissions | Forward | None = None,
) -> dict:
    policy = permissions or TurnPermissions()
    method, params = message.get("method", ""), message.get("params", {})
    if not isinstance(params, dict):
        return {"error": {"code": -32602, "message": "Invalid client request"}}
    if requires_review(message):
        params = {**params, "requiresHumanApproval": True}
    if policy.metadata_only:
        if (
            method == "mcpServer/elicitation/request"
            and params.get("serverName") != "agent_for_research"
        ):
            return {"result": {"action": "decline", "content": None, "_meta": None}}
        if method not in (
            "mcpServer/elicitation/request",
            "item/tool/requestUserInput",
        ):
            return {
                "error": {
                    "code": -32602,
                    "message": "Only OpenAlex metadata is enabled for this turn.",
                }
            }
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
        item_id = params.get("itemId")
        if item_id is not None and not isinstance(item_id, str):
            return {"error": {"code": -32602, "message": "Invalid item ID"}}
        previous = items.get(item_id, {})
        detail = {**previous, **params}
        if requires_review(previous) or any(
            k in previous and k in params and previous[k] != params[k]
            for k in ("command", "cwd", "environmentId", "threadId", "turnId")
        ):
            detail["requiresHumanApproval"] = True
        return {"result": action_approval(method, params, detail, policy, ask)}
    return {"error": {"code": -32601, "message": "Unsupported client request"}}


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _extra_server(record: dict) -> bool:
    # The supported protocols identify the server inside the MCP wrapper
    # (ACP) or a qualified tool name (Claude). A second target is ambiguous.
    return any(
        key in record
        for key in (
            "ServerName",
            "serverName",
            "server_name",
            "mcpServerName",
            "mcp_server_name",
        )
    )


def _operation(client: str, name: str, arguments) -> list:
    """Identity for a refusal only. Display text can change on a retry."""
    arguments = refusal_arguments(arguments)
    if client == "acp" and isinstance(name, str) and isinstance(arguments, dict):
        # The same ACP research call may arrive as an MCP wrapper or a
        # qualified title. Keep the actual server, tool and payload in both.
        if name == "call_mcp_tool" and set(arguments) == {
            "ServerName",
            "ToolName",
            "Arguments",
        }:
            return [
                client,
                "mcp",
                arguments["ServerName"],
                arguments["ToolName"],
                refusal_arguments(arguments["Arguments"]),
            ]
        if tool := literature_tool(name):
            return [client, "mcp", "agent_for_research", tool, arguments]
    if isinstance(arguments, dict) and name in (
        "bash",
        "Bash",
        "powershell",
        "PowerShell",
        "run_command",
    ):
        ignored = {
            "description",
            "toolSummary",
            "timeout",
            "timeoutMs",
            "WaitMsBeforeAsync",
        }
        arguments = {k: v for k, v in arguments.items() if k not in ignored}
    return [client, name, arguments]


def _claude_session_rule(request: dict, name: str) -> list[dict] | None:
    # Copy only an exact native suggestion for this read-only research tool.
    # A wildcard, a settings update or another rule could outlive this task.
    rule = {
        "type": "addRules",
        "destination": "session",
        "behavior": "allow",
        "rules": [{"toolName": name}],
    }
    if (
        name.startswith("mcp__agent_for_research__")
        and request.get("permission_suggestions") == [rule]
        and "permissionSuggestions" not in request
    ):
        return [rule]
    return None


def claude_request(
    message: dict,
    ask: Ask,
    permissions: TurnPermissions | Forward | None = None,
    *,
    workbuddy: bool = False,
) -> dict:
    policy = permissions or TurnPermissions()
    request = message.get("request", {})
    if not isinstance(request, dict):
        raise ClientError("客户端请求无效。")
    subtype = request.get("subtype")
    result = None
    if subtype == "can_use_tool":
        name, arguments = request.get("tool_name", ""), request.get("input", {})
        if not _text(name) or not isinstance(request.get("input"), dict):
            raise ClientError("客户端请求无效。")
        if name == "AskUserQuestion":
            questions = arguments.get("questions")
            if (
                not isinstance(questions, list)
                or not questions
                or not all(
                    isinstance(q, dict)
                    and _text(q.get("question"))
                    and isinstance(q.get("options", []), list)
                    and all(
                        isinstance(o, dict) and _text(o.get("label"))
                        for o in q.get("options", [])
                    )
                    for q in questions
                )
                or len({q["question"] for q in questions}) != len(questions)
            ):
                raise ClientError("客户端请求无效。")
            reply = ask_questions(ask, question_form(questions, claude=True))
            result = (
                {
                    "behavior": "allow",
                    "updatedInput": {**arguments, "answers": reply["answers"]},
                }
                if reply["option"] == "submit"
                else {
                    "behavior": "deny",
                    "message": "The user cancelled this question.",
                }
            )
        elif policy.mode == "forward":
            offered = request.get(
                "permission_suggestions", request.get("permissionSuggestions")
            )
            options = list(CHOICES)
            if (
                not workbuddy
                and isinstance(offered, list)
                and offered
                and all(isinstance(rule, dict) for rule in offered)
            ):
                options.insert(
                    1,
                    {
                        "id": "suggestion",
                        "label": "应用客户端建议的权限规则",
                        "target": summary(offered),
                    },
                )
            choice = ask(
                {
                    "title": name,
                    "action": request.get("description") or name,
                    "detail": summary(arguments),
                    "options": options,
                }
            )["option"]
            if choice in ("allow", "suggestion"):
                result = {"behavior": "allow", "updatedInput": arguments}
                if choice == "suggestion":
                    result["updatedPermissions"] = offered
            else:
                result = {
                    "behavior": "deny",
                    "message": "The user declined this action.",
                }
        else:
            tool = (
                literature_tool(name)
                if name.startswith("mcp__agent_for_research__")
                else None
            )
            command = arguments.get("command")
            restricted = (
                requires_review(message, request, arguments)
                or _extra_server(request)
                or any(
                    request.get(k)
                    for k in (
                        "blocked_path",
                        "agent_id",
                        "permission_mode_override",
                        "blockedPath",
                        "agentId",
                        "permissionModeOverride",
                    )
                )
                or request.get("name", name) != name
                or request.get("toolName", name) != name
                or any(key in request for key in ("args", "rawInput", "arguments"))
            )
            # WorkBuddy can defer an MCP call. Validate the exact inner target
            # and parameters, but return the original envelope to the client.
            target, params = name, arguments
            if (
                workbuddy
                and name == "DeferExecuteTool"
                and set(arguments) == {"toolName", "params"}
                and isinstance(arguments["toolName"], str)
                and arguments["toolName"].startswith("mcp__agent_for_research__")
                and isinstance(arguments["params"], dict)
            ):
                target, params = arguments["toolName"], arguments["params"]
                tool = literature_tool(target)
                restricted = (
                    restricted or requires_review(params) or _extra_server(params)
                )
            read = not restricted and verified_read(tool, params)
            action = (
                None
                if restricted
                else tool_action(
                    name,
                    arguments,
                    page_validator=public_page
                    if not workbuddy
                    and policy.mode == "full"
                    and not policy.metadata_only
                    else None,
                )
            )
            prompt = {
                "title": target,
                "_operation": _operation(
                    "workbuddy" if workbuddy else "claude", target, params
                ),
                "action": command_preview(command)
                or request.get("description")
                or request.get("title")
                or "",
                "detail": summary(arguments),
                "options": CHOICES,
            }
            session = (
                _claude_session_rule(request, name) if read and not workbuddy else None
            )
            if session:
                prompt["options"] = [
                    CHOICES[0],
                    {"id": "session", "label": "允许本会话"},
                    CHOICES[1],
                ]
                prompt["scope_note"] = "本会话内，客户端可重复使用所示权限。"
            elif restricted or not (action or read):
                prompt["scope_note"] = "此操作需要单独确认，不能授予会话权限。"
            choice = (
                "reject"
                if policy.metadata_only
                and not tool
                and name
                not in {
                    "ToolSearch",
                    "ToolSearchTool",
                    "DeferSearchTool",
                    "SearchTools",
                }
                else policy.choose(
                    ask,
                    prompt,
                    read_once="allow" if read else None,
                    native_read=True,
                    action=action,
                    once="allow" if action else None,
                    context=("claude", name, summary(arguments.get("workdir")))
                    if action
                    else (),
                )
            )
            if choice == "session" and session:
                result = {
                    "behavior": "allow",
                    "updatedInput": arguments,
                    "updatedPermissions": session,
                }
            elif choice == "allow":
                result = {"behavior": "allow", "updatedInput": arguments}
            else:
                result = {
                    "behavior": "deny",
                    "message": "The user declined this action.",
                }
    elif subtype == "elicitation":
        result = elicitation(ask, request)
    # WorkBuddy's stream client requires a boolean decision, unlike Claude.
    if workbuddy and subtype == "can_use_tool" and result is not None:
        if result.get("behavior") == "allow":
            result = {"allowed": True, "updatedInput": result["updatedInput"]}
        else:
            result = {
                "allowed": False,
                "reason": result.get("message", "Permission denied"),
            }
    envelope = {"request_id": message.get("request_id")}
    if result is None:
        envelope.update(subtype="error", error="Unsupported client request")
    else:
        envelope.update(subtype="success", response=result)
    return {"type": "control_response", "response": envelope}


def _same_value(first, second) -> bool:
    # The wire types must match as well. Python otherwise treats True as 1.
    return json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def merge_acp_call(previous: dict, update: dict) -> dict:
    """A later tool_call_update may add details, never relax a pending review."""
    call = {**previous, **update}
    if (
        requires_review(previous, update)
        or _extra_server(previous)
        or _extra_server(update)
        or any(
            not _same_value(previous[key], update[key])
            for key in (
                "toolCallId",
                "sessionId",
                "name",
                "args",
                "rawInput",
                "title",
                "kind",
            )
            if key in previous and key in update
        )
        or (
            "args" in call
            and "rawInput" in call
            and not _same_value(call["args"], call["rawInput"])
        )
        or previous.get("status") in ("completed", "failed")
    ):
        call["requiresHumanApproval"] = True
    return call


def acp_literature_call(call: dict) -> bool:
    """Recognize only the scoped research server, never a generic MCP title."""
    title = call.get("title")
    args = call.get("args", call.get("rawInput"))
    if not isinstance(title, str) or not isinstance(args, dict):
        return False
    if call.get("name") != "call_mcp_tool":
        # Older ACP clients provide a fully qualified title without a wrapper.
        tool = literature_tool(title)
        if not tool or call.get("name") not in (None, title):
            return False
        return verified_read(tool, args)

    # Antigravity uses "MCP Tool <tool>" for every server. Check the actual
    # target and reject conflicting representations of the same invocation.
    if set(args) != {"ServerName", "ToolName", "Arguments"}:
        return False
    tool = args.get("ToolName")
    return (
        args.get("ServerName") == "agent_for_research"
        and title == f"MCP Tool {tool}"
        and verified_read(tool, args.get("Arguments"))
    )


def acp_choice(option: dict) -> dict:
    label = option.get("name") or option["optionId"]
    kind = option["kind"]
    labels = {
        "allow_once": "允许本次",
        "reject_once": "拒绝",
        "allow_always": "始终允许",
        "reject_always": "始终拒绝",
    }
    choice = {"id": option["optionId"], "label": labels[kind]}
    if kind.endswith("_always") or (
        option.get("name") and label not in ("Allow", "Allow once", "Deny", "Reject")
    ):
        choice["target"] = label
    return choice


def _acp_options(options) -> tuple[list[dict], bool]:
    """Validate the entire offer before considering any automatic choice."""
    if not isinstance(options, list):
        return [], False
    ids = [option.get("optionId") for option in options if isinstance(option, dict)]
    valid = [
        option
        for option in options
        if isinstance(option, dict)
        and _text(option.get("optionId"))
        and option["optionId"]
        not in ("cancel", "task_similar", "task_reads", "session")
        and ids.count(option["optionId"]) == 1
        and option.get("kind")
        in ("allow_once", "allow_always", "reject_once", "reject_always")
        and isinstance(option.get("name", ""), str)
        and not (
            option["kind"].startswith("allow")
            and option["optionId"] in ("deny", "reject")
        )
        and not (option["kind"].startswith("reject") and option["optionId"] == "allow")
    ]
    return valid, len(valid) == len(options) and not requires_review(*valid)


def acp_permission(
    params: dict,
    ask: Ask,
    tool_calls: dict,
    permissions: TurnPermissions | Forward | None = None,
) -> dict:
    policy = permissions or TurnPermissions()
    call = params.get("toolCall")
    if not isinstance(call, dict) or (
        "toolCallId" in call and not _text(call["toolCallId"])
    ):
        return {"result": {"outcome": {"outcome": "cancelled"}}}
    previous = tool_calls.get(call["toolCallId"], {}) if "toolCallId" in call else {}
    call = merge_acp_call(previous, call)
    target = call.get("args", call.get("rawInput"))
    if policy.mode == "forward":
        offered = params.get("options")
        if (
            not isinstance(offered, list)
            or not offered
            or any(
                not isinstance(o, dict)
                or not _text(o.get("optionId"))
                or o.get("kind")
                not in ("allow_once", "allow_always", "reject_once", "reject_always")
                for o in offered
            )
            or len({o["optionId"] for o in offered}) != len(offered)
        ):
            return {"result": {"outcome": {"outcome": "cancelled"}}}
        choices = {f"acp-{i}": o for i, o in enumerate(offered)}
        options = [{**acp_choice(v), "id": k} for k, v in choices.items()]
        options.append({"id": "cancel", "label": "取消"})
        title = str(call.get("title") or call.get("name") or "客户端请求确认")
        choice = ask(
            {
                "title": title,
                "action": title,
                "detail": summary(target or call),
                "options": options,
            }
        )["option"]
        outcome = (
            {"outcome": "selected", "optionId": choices[choice]["optionId"]}
            if choice in choices
            else {"outcome": "cancelled"}
        )
        return {"result": {"outcome": outcome}}
    valid, safe_offer = _acp_options(params.get("options"))
    once = [o["optionId"] for o in valid if o.get("kind") == "allow_once"]
    consistent = (
        safe_offer
        and isinstance(target, dict)
        and not requires_review(call, params, target)
        and call.get("status") in (None, "pending", "in_progress")
        and not _extra_server(params)
        and not any(
            key in call for key in ("input", "arguments", "toolName", "tool_name")
        )
        and not any(key in params for key in ("input", "arguments", "args", "rawInput"))
        and params.get("toolCallId", call.get("toolCallId")) == call.get("toolCallId")
        and ("sessionId" not in call or call["sessionId"] == params.get("sessionId"))
        and ("name" not in call or _text(call["name"]))
        and ("title" not in call or _text(call["title"]))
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
    verified = inspectable and acp_literature_call(call)
    if policy.metadata_only and not acp_literature_call(call):
        return {"result": {"outcome": {"outcome": "cancelled"}}}
    read = verified and len(once) == 1
    title = str(call.get("title") or "客户端请求操作确认")
    # DSH sends title + rawInput on the preceding tool_call, then just the ID.
    # Antigravity sends a tool name and often uses the whole command as title.
    name = call.get("name") or (
        title
        if call.get("kind") == "other"
        and "rawInput" in call
        and title in ("bash", "powershell", "pwsh", "web_search", "web_fetch")
        else ""
    )
    # Generic ACP titles cannot turn MCP calls into built-in web tools.
    action = (
        tool_action(
            name,
            target,
            page_validator=public_page
            if policy.mode == "full" and not policy.metadata_only
            else None,
        )
        if inspectable
        and len(once) == 1
        and isinstance(target, dict)
        and not title.startswith("MCP Tool ")
        and not literature_tool(title)
        and (
            call.get("kind") in (None, "other", "execute")
            or call.get("kind") == "search"
            and name in ("WebSearch", "web_search", "search_web")
            or call.get("kind") in ("read", "fetch")
            and name in ("WebFetch", "web_fetch", "read_url_content")
        )
        else None
    )
    # ACP defines once and always. Never infer a session grant from an ID or
    # display name, or turn an always option into an automatic decision.
    valid = [
        o
        for o in valid
        if o["kind"] in ("allow_once", "reject_once")
        or policy.mode == "native"
        and (verified or action)
    ]
    if not valid:
        return {"result": {"outcome": {"outcome": "cancelled"}}}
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
        "_operation": _operation("acp", name or str(call.get("title") or ""), target),
        "action": preview,
        "detail": summary(detail),
        "denial_ids": [o["optionId"] for o in valid if o["kind"].startswith("reject")],
        "options": [acp_choice(o) for o in valid] + [{"id": "cancel", "label": "取消"}],
    }
    if any(o.get("kind") in {"allow_always", "reject_always"} for o in valid):
        request["scope_note"] = "始终允许或始终拒绝可能影响以后的任务，由客户端保存。"
    elif not (read or action):
        request["scope_note"] = "此操作需要单独确认，不能授予会话权限。"
    choice = policy.choose(
        ask,
        request,
        read_once=once[0] if read else None,
        native_read=True,
        action=action,
        once=once[0] if action else None,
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
