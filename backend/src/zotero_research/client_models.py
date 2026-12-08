"""Translate client-reported model menus into the Zotero settings contract."""

import json
import threading
import time

from .client_process import ClientError, JsonProcess


def clean(value) -> str:
    if not isinstance(value, str) or len(value) > 180 or not value.isprintable():
        return ""
    return value.strip()


def entry(model, name, efforts, default=None) -> dict:
    if isinstance(model, str) and model.startswith("["):
        try:
            route = json.loads(model)
            if len(route) == 2 and route[0] in {
                "deepseek-official",
                "deepseek-account",
            }:
                name = (name or route[1]) + (
                    " · API" if route[0] == "deepseek-official" else " · Account"
                )
        except (ValueError, TypeError, IndexError):
            pass
    return {
        "id": clean(model),
        "name": clean(name) or clean(model),
        "efforts": list(dict.fromkeys(clean(v) for v in efforts if clean(v))),
        "default_effort": clean(default),
    }


def codex_models(process: JsonProcess, cwd) -> dict:
    models = []
    fallback = ""
    cursor = None
    for _ in range(10):
        page = process.request("model/list", {"cursor": cursor} if cursor else {})
        for item in page.get("data", []):
            if item.get("hidden"):
                continue
            model = item["model"]
            if item.get("isDefault"):
                fallback = model
            models.append(
                entry(
                    model,
                    item.get("displayName"),
                    [
                        v.get("reasoningEffort")
                        for v in item.get("supportedReasoningEfforts", [])
                    ],
                    item.get("defaultReasoningEffort"),
                )
            )
        cursor = page.get("nextCursor")
        if not cursor:
            break
    try:
        config = process.request("config/read", {"cwd": str(cwd)})["config"]
    except (ClientError, KeyError):
        config = {}
    return {
        "models": models,
        "default_model": clean(config.get("model")) or fallback,
        "default_effort": clean(config.get("model_reasoning_effort")),
    }


def claude_control(process: JsonProcess, subtype: str) -> None:
    process.send(
        {
            "type": "control_request",
            "request_id": "zra-" + subtype,
            "request": {"subtype": subtype},
        }
    )


def claude_models(executable, cwd) -> dict:
    # Only control messages: no user prompt, saved conversation or model call.
    command = [
        executable,
        "--print",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--verbose",
        "--no-session-persistence",
        "--strict-mcp-config",
        "--tools",
        "",
        "--permission-mode",
        "dontAsk",
        "--setting-sources",
        "",
        "--settings",
        '{"disableAllHooks":true}',
    ]
    result: dict = {"models": []}
    try:
        with JsonProcess(command, cwd, threading.Event()) as process:
            deadline = time.monotonic() + 12
            for subtype in ("initialize", "get_settings"):
                claude_control(process, subtype)
                while True:
                    message = process.receive(deadline)
                    envelope = message.get("response", {})
                    if (
                        message.get("type") == "control_response"
                        and envelope.get("request_id") == "zra-" + subtype
                    ):
                        break
                data = envelope.get("response") or {}
                if subtype == "initialize":
                    result["models"] = [
                        entry(
                            m.get("value"),
                            m.get("displayName"),
                            m.get("supportedEffortLevels") or []
                            if m.get("supportsEffort", True)
                            else [],
                        )
                        for m in data.get("models", [])
                        if clean(m.get("value"))
                    ]
                else:
                    applied = data.get("applied") or {}
                    result.update(
                        default_model=clean(applied.get("model")),
                        default_effort=clean(applied.get("effort")),
                    )
    except (ClientError, OSError):
        # Older versions can authenticate even without a model discovery API.
        pass
    return result


def acp_option(session: dict, category: str) -> dict:
    keys = (
        {"model"}
        if category == "model"
        else {
            "thoughtlevel",
            "thinkinglevel",
            "reasoningeffort",
            "effort",
            "reasoninglevel",
        }
    )
    for option in session.get("configOptions") or []:
        for field in ("category", "id"):
            key = clean(option.get(field)).lower().replace("_", "").replace("-", "")
            if key in keys and option.get("type", "select") == "select":
                return option
    return {}


def acp_values(option: dict) -> list[dict]:
    return [
        v
        for group in option.get("options") or []
        for v in group.get("options", [group])
        if clean(v.get("value"))
    ]


def acp_models(session: dict) -> dict:
    model = acp_option(session, "model")
    effort = acp_option(session, "effort")
    legacy = session.get("models") or {}
    levels = [v["value"] for v in acp_values(effort)]
    current = clean(model.get("currentValue") or legacy.get("currentModelId"))
    choices = acp_values(model) or legacy.get("availableModels") or []
    return {
        "models": [
            entry(m.get("value") or m.get("modelId"), m.get("name"), levels)
            for m in choices
        ],
        "default_model": current,
        "default_effort": clean(effort.get("currentValue")),
        "efforts": levels,
    }
