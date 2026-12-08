"""Normalize request totals once, never sum cumulative streaming snapshots."""

from collections.abc import Mapping


def request_usage(raw, metadata=None):
    if not isinstance(raw, Mapping) or not raw:
        raw = (metadata or {}).get("token_usage")
    if not isinstance(raw, Mapping) or not raw:
        return None, "missing"
    incoming = raw.get("input_tokens", raw.get("prompt_tokens"))
    outgoing = raw.get("output_tokens", raw.get("completion_tokens"))
    if any(type(n) is not int or n < 0 for n in (incoming, outgoing)):
        return None, "invalid"
    result = dict(
        input_tokens=incoming, output_tokens=outgoing, total_tokens=incoming + outgoing
    )
    details = raw.get("input_token_details")
    if not isinstance(details, Mapping):
        provider_details = raw.get("prompt_tokens_details")
        hit = raw.get(
            "prompt_cache_hit_tokens",
            provider_details.get("cached_tokens")
            if isinstance(provider_details, Mapping)
            else None,
        )
        details = (
            {"cache_read": hit} if type(hit) is int and 0 <= hit <= incoming else {}
        )
    valid_details = {
        k: v for k, v in details.items() if type(v) is int and 0 <= v <= incoming
    }
    if valid_details:
        result["input_token_details"] = valid_details
    return result, "reported"


def plausible_usage(usage, *, context_limit, reserve):
    """Reject impossible orders of magnitude; unknown usage keeps a budget reserve.

    This is a sanity bound, not a provider tokenizer estimate or billing repair.
    Rerank requests may charge the query per document, hence the reserve bound.
    """
    normalized, status = request_usage(usage)
    if normalized is None:
        return None, status
    maximum = max(context_limit * 2, reserve * 4)
    if normalized["input_tokens"] > maximum or normalized["output_tokens"] > maximum:
        return None, "implausible"
    return normalized, status
