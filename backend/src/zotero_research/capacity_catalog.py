"""Reviewed manufacturer capacity defaults, shared across hosting platforms.

The bundled data is reference material, not a replacement for saved settings or
live provider metadata. Missing fields remain missing. No network or disk writes
occur when resolving a request, so existing conversation budgets stay stable.
"""

from __future__ import annotations

import copy
from functools import lru_cache
import json
from pathlib import Path

FIELDS = ("context_window", "max_output_tokens")
CATALOG_PATH = Path(__file__).with_name("model_capacity_catalog.json")


@lru_cache(maxsize=1)
def _entries():
    try:
        data = json.loads(CATALOG_PATH.read_text("utf-8"))
        if data.get("schema_version") != 1:
            return ()
        rows = data["models"]
        if not isinstance(rows, list):
            return ()
        return tuple(rows)
    except (OSError, ValueError, KeyError, AttributeError):
        return ()


def defaults_for(connection, model):
    """Return manufacturer metadata for explicit model IDs and listed aliases."""
    # Settings validates the connection separately. A documented model keeps
    # the same default on HTTPS relays and local OpenAI-compatible gateways.
    if not isinstance(model, str):
        return {}
    for row in _entries():
        if not isinstance(row, dict) or row.get("auto_apply") is not True:
            continue
        if model.strip() not in [row.get("model"), *row.get("aliases", [])]:
            continue
        values = {
            field: row[field]
            for field in FIELDS
            if type(row.get(field)) is int and 0 < row[field] <= 100_000_000
        }
        if not values:
            return {}
        return {
            "values": values,
            "platform": row["platform"],
            "verified_on": row["verified_on"],
            "source_urls": list(row["source_urls"]),
            "published_context": row["published_context"],
            "published_output": row["published_output"],
            "note": row.get("note", ""),
        }
    return {}


def with_defaults(connection, choice):
    """Fill absent request values on a copy; never persist or replace overrides."""
    result = copy.deepcopy(choice)
    defaults = defaults_for(connection, choice.get("model"))
    filled = []
    for field, value in defaults.get("values", {}).items():
        if result.get(field) in (None, ""):
            result[field] = value
            filled.append(field)
    if filled:
        # Retain the provenance of an explicit/previously discovered setting.
        if all(choice.get(field) in (None, "") for field in FIELDS):
            result["capabilities_source"] = "verified_documentation"
        if not result.get("capabilities_note"):
            result["capabilities_note"] = (
                "自动补齐："
                + "、".join(
                    {"context_window": "上下文窗口", "max_output_tokens": "最大输出"}[
                        field
                    ]
                    for field in filled
                )
                + "；官方资料核对 "
                + defaults["verified_on"]
                + "。"
                + defaults["note"]
            )[:500]
    return result
