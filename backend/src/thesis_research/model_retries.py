"""Bounded transport recovery and diagnostics without request/credential data."""

import math
import re
import time
from datetime import timezone
from email.utils import parsedate_to_datetime
import httpx
from openai import APIConnectionError, InternalServerError


# Five retries in addition to the initial request. The SDK keeps max_retries=0
# so each physical attempt is visible to the task's time/call/usage accounting.
CONNECTION_RETRY_DELAYS = (1, 2, 4, 8, 16)
SERVER_RETRY_DELAYS = (1, 2, 4)
HTTP_TRANSPORT_ERRORS = (
    httpx.NetworkError,
    httpx.TimeoutException,
    httpx.RemoteProtocolError,
)
CONNECTION_ERRORS = (
    APIConnectionError,
    ConnectionError,
    TimeoutError,
    *HTTP_TRANSPORT_ERRORS,
)
RATE_LIMIT_RETRY_DELAYS = (5, 10, 20, 40, 60)


def server_diagnostics(error):
    # LangChain's OpenAIAPIError also inherits InternalServerError. Never
    # include raw provider payloads, prompt text or HTTP headers in events.
    if not isinstance(error, InternalServerError):
        return {}
    status = error.status_code
    return {
        "http_status": status,
        "server_error": True,
        "retryable": status in {500, 502, 503, 504, 507, 520, 521, 522, 523, 524, 529},
    }


def model_failure_label(details):
    if details.get("server_error") or details.get("error_type") == "OpenAIAPIError":
        return "模型服务暂时不可用"
    if details.get("http_status") in (401, 403):
        return "模型访问被拒绝，请检查 API Key 和模型权限"
    if details.get("http_status") in (400, 404, 422):
        return "模型服务未接受请求，请检查模型和接口设置"
    return "模型请求未完成"


def safe_provider_message(value):
    """Persist the error field only, never the request, headers or raw response."""
    text = " ".join(str(value or "").split())[:1200]
    text = re.sub(r"https?://\S+|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[redacted]", text)
    text = re.sub(
        r"(?i)(?:bearer\s+|(?:api[_ -]?key|authorization|token|secret)\s*[=:]\s*)[\w.\-/+]+",
        "[redacted]",
        text,
    )
    text = re.sub(r"\b(?:sk-|key-)[\w-]+|\b[A-Za-z0-9_/-]{40,}\b", "[redacted]", text)
    return text.replace("<", "").replace(">", "")[:400]


def rate_limit_diagnostics(error):
    body = getattr(error, "body", None)
    body = body.get("error", body) if isinstance(body, dict) else {}
    body = body if isinstance(body, dict) else {}
    code = safe_provider_message(body.get("code") or body.get("type"))[:100]
    message = safe_provider_message(
        body.get("message") or getattr(error, "message", "")
    )
    reason = (code + " " + message).casefold()
    # A depleted account is not fixed by resending the same request. Unknown
    # 429s remain retryable; do not guess the account's limit from token usage.
    quota = bool(
        re.search(
            r"insufficient[_ ]quota|billing[_ ]hard[_ ]limit|(?:insufficient|exhausted|depleted)[\s_]*(?:balance|credits?|funds)|(?:balance|credits?)[\s_]*(?:insufficient|exhausted|depleted)|余额不足|额度已用完|欠费",
            reason,
        )
    )
    kind = (
        "quota"
        if quota
        else "tokens"
        if re.search(r"\btpm\b|tokens? per minute|token rate|每分钟.*token", reason)
        else "requests"
        if re.search(r"\brpm\b|requests? per minute|request rate|每分钟.*请求", reason)
        else "concurrency"
        if re.search(r"concurrent|concurrency|并发", reason)
        else "unknown"
    )
    response = getattr(error, "response", None)
    headers = response.headers if response is not None else {}
    request_id = str(headers.get("x-request-id") or headers.get("request-id") or "")
    return {
        "http_status": 429,
        "provider_code": code,
        "provider_message": message,
        "rate_limit_kind": kind,
        "retryable": not quota,
        "request_id": request_id[:100]
        if re.fullmatch(r"[\w.:-]{1,100}", request_id)
        else "",
    }


def retry_after_seconds(error, now=None):
    response = getattr(error, "response", None)
    if response is None:
        return None
    headers = response.headers
    for name, scale in [("retry-after-ms", 0.001), ("retry-after", 1)]:
        value = headers.get(name)
        if value is None:
            continue
        try:
            delay = float(value) * scale
        except (ValueError, TypeError):
            if name != "retry-after":
                continue
            try:
                stamp = parsedate_to_datetime(value)
                stamp = stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
                delay = stamp.timestamp() - (time.time() if now is None else now)
            except (ValueError, TypeError, OverflowError):
                continue
        if math.isfinite(delay) and delay >= 0:
            return max(0.1, delay)
    return None


def rate_limit_text(details):
    label = {
        "quota": "模型账户额度不足",
        "tokens": "模型服务商限制了每分钟 Token 用量",
        "requests": "模型服务商限制了请求频率",
        "concurrency": "模型服务商限制了并发请求",
    }.get(details.get("rate_limit_kind"), "模型服务商返回限流或配额限制")
    detail = details.get("provider_message") or details.get("provider_code")
    return (
        label
        + "（HTTP 429）"
        + (f"：{detail}" if detail else "；服务商未提供更具体的原因")
    )


def connection_diagnostics(error):
    """Keep causal types and numeric OS codes, never exception text or URLs."""
    chain, seen = [], set()
    current = error
    while current is not None and id(current) not in seen and len(chain) < 6:
        seen.add(id(current))
        entry: dict[str, str | int] = {"type": type(current).__name__[:80]}
        for field in ("errno", "winerror"):
            value = getattr(current, field, None)
            if type(value) is int:
                entry[field] = value
        chain.append(entry)
        current = current.__cause__ or (
            None if current.__suppress_context__ else current.__context__
        )
    return {"connection_error_chain": chain}
