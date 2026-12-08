"""Explicit cache lifetime capabilities, scoped to endpoint/model/protocol.

Unknown services keep their own defaults. A compatible gateway can declare
documented support in advanced settings without inheriting OpenAI's catalog.
No history rewriting, background keep-alive, or automatic paid cache warming.
"""

import re
from urllib.parse import urlsplit

from .reasoning_capabilities import identity

REFERENCE = "https://developers.openai.com/api/docs/guides/prompt-caching"
MODERN = frozenset(
    {
        "gpt-5.6",
        "gpt-6-sol",
        "gpt-6-luna",
        "gpt-6-astra",
        "gpt-6.1-sol",
        "gpt-6.1-terra",
        "gpt-6.2-sol",
        "gpt-6.2-astra",
    }
)
EXTENDED = frozenset(
    {
        "gpt-5.5",
        "gpt-5.5-pro",
        "gpt-5.4",
        "gpt-5.2",
        "gpt-5.1-codex-max",
        "gpt-5.1",
        "gpt-5.1-codex",
        "gpt-5.1-codex-mini",
        "gpt-5.1-chat-latest",
        "gpt-5",
        "gpt-5-codex",
        "gpt-4.1",
    }
)
WIRES = {"prompt_cache_options", "prompt_cache_retention"}
TTL = re.compile(r"(?:[1-9][0-9]{0,4}[mhd]|in_memory)\Z")


def validate_capability(raw, protocol):
    if not isinstance(raw, dict) or raw.get("wire") not in WIRES:
        raise ValueError("请选择服务商文档支持的缓存保留参数")
    values = raw.get("values")
    if (
        not isinstance(values, list)
        or not 1 <= len(values) <= 12
        or any(not isinstance(x, str) or not TTL.fullmatch(x) for x in values)
        or len(set(values)) != len(values)
    ):
        raise ValueError(
            "缓存时长须为服务商明确支持的值，例如 30m、12h、24h 或 in_memory"
        )
    if raw["wire"] == "prompt_cache_options" and (
        protocol != "responses" or "in_memory" in values
    ):
        raise ValueError("prompt_cache_options.ttl 仅用于 Responses 时长配置")
    return {"wire": raw["wire"], "values": list(values)}


def resolve_capability(connection, choice):
    ident = identity(connection, choice["model"], choice.get("api_protocol"))
    override = choice.get("cache_override")
    if override is not None and choice.get("cache_for") == ident:
        return validate_capability(override, ident["api_protocol"]) | {
            "source": "manual",
            "note": "使用手动声明的服务商能力；计费及实际保留时间以该服务商为准。",
        }
    url = urlsplit(ident["base_url"])
    official = (
        ident["provider"] == "openai_compatible"
        and url.scheme == "https"
        and url.hostname == "api.openai.com"
        and url.port in (None, 443)
        and url.path.rstrip("/") == "/v1"
    )
    model = ident["model"]
    if official and model in MODERN and ident["api_protocol"] == "responses":
        return {
            "wire": "prompt_cache_options",
            "values": ["30m", "12h"],
            "source": "verified_documentation",
            "reference": REFERENCE,
            "note": "默认至少 30 分钟；可延长到至少 12 小时。缓存写入按普通输入价的 1.25 倍／2.5 倍计费，读取价不变。",
        }
    if official and model in EXTENDED:
        values = (
            ["24h"] if model in {"gpt-5.5", "gpt-5.5-pro"} else ["in_memory", "24h"]
        )
        return {
            "wire": "prompt_cache_retention",
            "values": values,
            "source": "verified_documentation",
            "reference": REFERENCE,
            "note": "24h 表示最长可保留 24 小时，并非最低保留保证；可用策略受服务商及账户设置影响。",
        }
    return {
        "wire": None,
        "values": [],
        "source": "unknown",
        "note": "尚未确认此接口可配置缓存时长；使用服务商默认策略，不额外发送参数。",
    }


def select_policy(capability, selected):
    if selected in (None, "", "default"):
        return None
    if not isinstance(selected, str) or selected not in capability["values"]:
        raise ValueError("当前模型或接口未确认支持此缓存时长，请重新选择")
    return {"wire": capability["wire"], "value": selected}


def wire_body(options, protocol):
    if options is None:
        return {}
    if not isinstance(options, dict):
        raise ValueError("缓存保留配置无效")
    validate_capability(
        {"wire": options.get("wire"), "values": [options.get("value")]}, protocol
    )
    if options["wire"] == "prompt_cache_options":
        return {"prompt_cache_options": {"mode": "implicit", "ttl": options["value"]}}
    return {"prompt_cache_retention": options["value"]}


def apply_settings(selected, item, connection, old_connection=None, old_choice=None):
    """Validate before any credential writes; old clients preserve saved choices."""
    ident = identity(connection, selected["model"], selected.get("api_protocol"))
    if (
        old_choice
        and old_connection
        and identity(
            old_connection, old_choice["model"], old_choice.get("api_protocol")
        )
        != ident
    ):
        for key in ("cache_retention", "cache_override", "cache_for"):
            selected.pop(key, None)
    if "cache_override" in item:
        selected.pop("cache_override", None)
        if item["cache_override"] is not None:
            if item.get("cache_for") != ident:
                raise ValueError("缓存能力声明与当前模型、服务或协议不匹配")
            selected["cache_override"] = validate_capability(
                item["cache_override"], ident["api_protocol"]
            )
            selected["cache_for"] = ident
    if "cache_retention" in item:
        value = item["cache_retention"] or "default"
        if value != "default" and item.get("cache_for") != ident:
            raise ValueError("缓存时长配置与当前模型、服务或协议不匹配")
        selected["cache_retention"] = value
    select_policy(
        resolve_capability(connection, selected), selected.get("cache_retention")
    )
    if selected.get("cache_retention") not in (None, "default") or selected.get(
        "cache_override"
    ):
        selected["cache_for"] = ident
    else:
        selected.pop("cache_for", None)
