"""Provider/model/protocol capabilities, never inferred from a model-name prefix.

Discovery and explicit user declarations take precedence over reviewed profiles.
An unknown model has no invented effort choices. Wire adapters are independent
of the catalog, so a compatible service can declare new models without code edits.
"""

from copy import deepcopy
import hashlib
import json
import re
from urllib.parse import urlsplit

from .protocol_types import ChatOptions, resolve_protocol

LEVEL = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
WIRES = {"effort", "thinking", "enable_thinking"}


def identity(connection, model, protocol=None):
    return {
        "provider": connection["provider"],
        "base_url": connection["base_url"].rstrip("/"),
        "model": model,
        "api_protocol": resolve_protocol(
            connection["provider"],
            connection["base_url"],
            protocol or connection.get("api_protocol"),
        ),
    }


def identity_key(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def validate_capability(raw):
    if not isinstance(raw, dict) or raw.get("mode") not in {
        "effort",
        "toggle",
        "budget",
        "none",
        "unknown",
    }:
        raise ValueError("请选择有效的推理控制方式")
    mode = raw["mode"]
    wire = raw.get("wire", "effort")
    if wire not in WIRES:
        raise ValueError("不支持此推理参数格式")
    levels = raw.get("levels", [])
    if (
        not isinstance(levels, list)
        or len(levels) > 12
        or any(
            not isinstance(x, str)
            or not LEVEL.fullmatch(x)
            or x in {"default", "enabled", "budget"}
            for x in levels
        )
        or len(set(levels)) != len(levels)
    ):
        raise ValueError("推理档位必须是互不重复的服务商参数值")
    toggle = raw.get("toggle", False)
    if type(toggle) is not bool or (mode == "effort" and not levels):
        raise ValueError("请填写模型实际支持的推理档位")
    if mode in {"toggle", "budget"} and wire == "effort":
        raise ValueError("思考开关或预算需要选择服务商对应的参数格式")
    if toggle and mode not in {"none", "unknown"} and wire == "effort":
        raise ValueError("思考开关需要选择服务商对应的参数格式")
    value = {
        "mode": mode,
        "wire": wire,
        "levels": levels if mode == "effort" else [],
        "toggle": toggle if mode not in {"none", "unknown"} else False,
    }
    if raw.get("default") is not None:
        if raw["default"] not in levels:
            raise ValueError("默认推理档位必须位于支持列表中")
        value["default"] = raw["default"]
    if mode == "budget":
        lo, hi = raw.get("budget_min"), raw.get("budget_max")
        if (
            type(lo) is not int
            or type(hi) is not int
            or not 1 <= lo <= hi <= 10_000_000
            or wire != "enable_thinking"
        ):
            raise ValueError("请填写服务商明确支持的思考 Token 预算范围")
        value.update(budget_min=lo, budget_max=hi)
    for key in ("source", "reference"):
        if isinstance(raw.get(key), str):
            value[key] = raw[key][:500]
    return value


def documented_capability(conn, model, protocol):
    """Exact reviewed aliases; no propagation to arbitrary gateways or dates."""
    url = urlsplit(conn["base_url"])
    host = url.hostname
    if url.scheme != "https" or url.port not in (None, 443):
        return None
    cap = None
    if host == "api.openai.com" and url.path.rstrip("/") == "/v1":
        groups = [
            (
                ["gpt-6-astra", "gpt-6.1-sol", "gpt-6.2-astra", "gpt-6.2-sol"],
                ["low", "medium", "high", "xhigh", "max"],
            ),
            (
                ["gpt-6-sol", "gpt-6-luna"],
                ["none", "low", "medium", "high", "xhigh", "max"],
            ),
            (["gpt-5.2"], ["none", "low", "medium", "high", "xhigh"]),
            (["gpt-5.2-codex"], ["low", "medium", "high", "xhigh"]),
            (["gpt-5.1"], ["none", "low", "medium", "high"]),
            (
                ["gpt-5", "gpt-5-mini", "gpt-5-nano"],
                ["minimal", "low", "medium", "high"],
            ),
            (["o3", "o3-mini", "o4-mini"], ["low", "medium", "high"]),
            (["gpt-5-pro"], ["high"]),
        ]
        for names, levels in groups:
            if model in names:
                # Function tools on these models require Responses reasoning.
                if model in groups[0][0] and protocol != "responses":
                    return None
                if model in groups[1][0] and protocol != "responses":
                    levels = ["none"]
                cap = dict(
                    mode="effort",
                    levels=levels,
                    wire="effort",
                    toggle=False,
                    reference="https://developers.openai.com/api/docs/models/" + model,
                )
                break
        if model in {
            "gpt-4.1",
            "gpt-4.1-mini",
            "gpt-4.1-nano",
            "gpt-4o",
            "gpt-4o-mini",
        }:
            cap = dict(
                mode="none",
                wire="effort",
                reference="https://developers.openai.com/api/docs/models/" + model,
            )
    elif host == "api.deepseek.com" and url.path.rstrip("/") in {"", "/v1"}:
        if model in {"deepseek-flash", "deepseek-v4-pro"}:
            cap = dict(
                mode="effort",
                levels=["low", "high", "max"],
                default="high",
                toggle=True,
                wire="thinking",
                reference="https://api-docs.deepseek.com/guides/thinking_mode/",
            )
    elif (
        host in {"api.siliconflow.cn", "api.siliconflow.com"}
        and url.path.rstrip("/") == "/v1"
        and protocol == "chat_completions"
    ):
        if model in {
            "Pro/deepseek-ai/DeepSeek-V4",
            "deepseek-ai/DeepSeek-V4-Flash",
            "Pro/zai-org/GLM-5.2",
        }:
            cap = dict(
                mode="effort",
                levels=["high", "max"],
                default="high",
                toggle=True,
                wire="enable_thinking",
                reference="https://docs.siliconflow.cn/docs/api/chat-completions-post",
            )
        if model in {
            "Qwen/Qwen3-8B",
            "Qwen/Qwen3-14B",
            "Qwen/Qwen3-32B",
            "Qwen/Qwen3-30B-A3B",
            "Qwen/Qwen3-235B-A22B",
        }:
            cap = dict(
                mode="budget",
                budget_min=128,
                budget_max=32768,
                toggle=True,
                wire="enable_thinking",
                reference="https://docs.siliconflow.cn/docs/userguide/capabilities/reasoning",
            )
    if cap:
        return validate_capability(cap | {"source": "verified_documentation"})
    return None


def discovered_capability(row, conn, protocol):
    """Read only explicitly declared capabilities, with a documented wire schema."""
    wire = {"deepseek": "thinking", "siliconflow": "enable_thinking"}.get(
        conn["provider"], "effort"
    )
    effort = row.get("effort")
    raw = None
    if (
        isinstance(effort, dict)
        and isinstance(effort.get("supported_levels"), list)
        and effort["supported_levels"]
    ):
        raw = {"mode": "effort", "levels": effort["supported_levels"], "wire": wire}
        if effort.get("default_level"):
            raw["default"] = effort["default_level"]
    reasoning = row.get("reasoning")
    if isinstance(reasoning, dict):
        if reasoning.get("supported") is False:
            raw = {"mode": "none", "wire": wire}
        elif (
            isinstance(reasoning.get("supported_efforts"), list)
            and reasoning["supported_efforts"]
        ):
            raw = {
                "mode": "effort",
                "levels": reasoning["supported_efforts"],
                "wire": wire,
            }
        elif reasoning.get("mode") in {"effort", "toggle", "budget", "none"}:
            raw = reasoning | {"wire": reasoning.get("wire", wire)}
        if raw and type(reasoning.get("toggle")) is bool:
            raw["toggle"] = reasoning["toggle"]
    if raw is None:
        return None
    known = documented_capability(conn, row.get("id"), protocol)
    if known and "toggle" not in raw:
        raw["toggle"] = known["toggle"]
    try:
        return validate_capability(raw | {"source": "provider"})
    except ValueError:
        return None


def resolve_capability(conn, choice, discovered=None):
    ident = identity(conn, choice["model"], choice.get("api_protocol"))
    manual = choice.get("reasoning_override")
    if manual and choice.get("reasoning_for") == ident:
        cap = validate_capability(manual) | {"source": "manual"}
    elif discovered:
        try:
            cap = validate_capability(discovered)
        except ValueError:
            cap = documented_capability(conn, choice["model"], ident["api_protocol"])
    else:
        cap = documented_capability(conn, choice["model"], ident["api_protocol"])
    cap = cap or {
        "mode": "unknown",
        "wire": "effort",
        "levels": [],
        "toggle": False,
        "source": "unknown",
    }
    # Budget parameters currently belong to Chat Completions only.
    if ident["api_protocol"] == "responses" and cap["mode"] in {"toggle", "budget"}:
        cap = {
            "mode": "unknown",
            "wire": "effort",
            "levels": [],
            "toggle": False,
            "source": "unknown",
        }
    return deepcopy(cap) | {"identity": ident, "choices": choices_for(cap)}


def choices_for(cap):
    values = ["default"]
    if cap.get("toggle") and "none" not in cap.get("levels", []):
        values.append("none")
    if cap["mode"] == "effort":
        values.extend(cap["levels"])
    elif cap["mode"] in {"toggle", "budget"}:
        values.append("enabled")
    return values


def select_reasoning(cap, selected):
    selected = selected or "default"
    budget = None
    if (
        isinstance(selected, str)
        and selected.startswith("budget:")
        and cap["mode"] == "budget"
    ):
        try:
            budget = int(selected[7:])
        except ValueError:
            pass
        if (
            type(budget) is not int
            or not cap["budget_min"] <= budget <= cap["budget_max"]
        ):
            raise ValueError("思考 Token 预算不在此模型支持的范围内")
    elif selected not in cap["choices"]:
        raise ValueError("当前服务商和模型不支持所选推理强度，请刷新后重新选择")
    return {"choice": selected, "wire": cap["wire"], "budget_tokens": budget}


def wire_options(options, protocol) -> ChatOptions | None:
    """Return SDK effort plus vendor body, with enable/disable and effort aligned."""
    if options is None:
        return None  # old task snapshots retain the pre-upgrade behavior
    selected, wire = options.get("choice", "default"), options.get("wire", "effort")
    if selected == "default":
        return {}
    if protocol == "responses" or wire == "effort":
        return {"reasoning_effort": selected}
    body: dict[str, object] = (
        {"thinking": {"type": "disabled" if selected == "none" else "enabled"}}
        if wire == "thinking"
        else {"enable_thinking": selected != "none"}
    )
    result: ChatOptions = {"extra_body": body}
    if options.get("budget_tokens") is not None:
        body["thinking_budget"] = options["budget_tokens"]
    elif selected not in {"none", "enabled"}:
        result["reasoning_effort"] = selected
    return result
