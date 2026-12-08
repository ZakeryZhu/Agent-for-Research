"""Typed wire schema for record_findings, with legacy record semantics intact.

A JSON-schema args_schema advertises the supported shape without validating an
entire batch through Pydantic before ResearchRecords can accept/reject entries.
The strict wire format represents dynamic quote maps as typed pairs; the tool
boundary converts those pairs back to the unchanged internal map format.
"""

from copy import deepcopy


def _nullable(schema):
    return {"anyOf": [schema, {"type": "null"}]}


def _object(required, optional=None):
    properties = dict(required)
    properties.update(
        {key: _nullable(value) for key, value in (optional or {}).items()}
    )
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _string(*values):
    return {"type": "string", **({"enum": list(values)} if values else {})}


def _array(items):
    return {"type": "array", "items": items}


_QUOTES = _array(_object({"source_chunk_id": _string(), "text": _string()}))
_FINDING = _object(
    {
        "claim": _string(),
        "nature": _string("direct_author_statement", "agent_inference", "hypothesis"),
        "source_chunk_ids": _array(_string()),
    },
    {
        "quotes": _QUOTES,
        "finding_id": _string(),
        "status": _string("open", "supported", "revised", "rejected"),
        "gap": _string(),
        "revision_reason": _string(),
        "relevance": _string(),
    },
)
_REVIEW = _object(
    {
        "source_chunk_id": _string(),
        "outcome": _string("irrelevant", "insufficient", "reread"),
    }
)
_ISSUE = _object(
    {},
    {
        "question": _string(),
        "importance": _string("essential", "supplementary"),
        "affects": _string(),
        "kind": _string("evidence", "existence"),
        "issue_id": _string(),
        "finding_id": _string(),
        "status": _string("open", "resolved", "deferred"),
        "limitation": _string(),
        "new_direction": _string(),
        "document_id": _string(),
    },
)
_NOTE = _object(
    {
        "summary": _string(),
        "source_chunk_ids": _array(_string()),
    },
    {"quotes": _QUOTES},
)

RECORD_FINDINGS_SCHEMA = _object(
    {},
    {
        "findings": _array(_FINDING),
        "chunk_reviews": _array(_REVIEW),
        "issues": _array(_ISSUE),
        "reading_notes": _array(_NOTE),
    },
)


def _quote_map(value):
    """Normalize valid wire pairs, leaving malformed quotes for existing checks.

    Never silently discard malformed/duplicate pairs or let one pair reject the
    whole batch. Legacy mapping input is already in the internal format.
    """
    if not isinstance(value, list):
        return value
    result = {}
    for pair in value:
        if (
            not isinstance(pair, dict)
            or set(pair) != {"source_chunk_id", "text"}
            or not isinstance(pair["source_chunk_id"], str)
            or not isinstance(pair["text"], str)
            or pair["source_chunk_id"] in result
        ):
            return value
        result[pair["source_chunk_id"]] = pair["text"]
    return result


def record_items(items):
    """Normalize optional nulls/pairs only; keep per-entry domain validation.

    No saved input is mutated. Null optional fields mean omitted, so strict
    callers can update an issue without erasing its existing status or links.
    The former list[Any] schema accepted arbitrary entries but not scalar groups.
    """
    if items is None:
        return []
    if not isinstance(items, list):
        raise ValueError("记录分组须为数组或 null。")
    normalized = []
    for item in items:
        item = deepcopy(item)
        if isinstance(item, dict):
            item = {key: value for key, value in item.items() if value is not None}
            if "quotes" in item:
                item["quotes"] = _quote_map(item["quotes"])
        normalized.append(item)
    return normalized
