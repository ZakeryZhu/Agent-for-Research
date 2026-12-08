"""Wire types and protocol selection, independent of capability adapters."""

from typing import TypedDict
from urllib.parse import urlsplit


class ChatOptions(TypedDict, total=False):
    use_responses_api: bool
    output_version: str
    store: bool
    use_previous_response_id: bool
    include: list[str]
    extra_body: dict[str, object]
    temperature: float
    reasoning_effort: str


PROTOCOLS = {"chat_completions", "responses"}
OUTPUT_PARAMETERS = {"max_tokens", "max_completion_tokens"}
REASONING_EFFORTS = {"none", "minimal", "low", "medium", "high", "xhigh", "max"}


def resolve_protocol(provider, base_url="", api_protocol=None):
    if api_protocol not in (None, "", "auto"):
        if api_protocol not in PROTOCOLS:
            raise ValueError("请选择 Chat Completions 或 Responses 接口协议")
        return api_protocol
    url = urlsplit(base_url)
    official = (
        url.scheme == "https"
        and url.hostname == "api.openai.com"
        and url.port in (None, 443)
        and url.path.rstrip("/") == "/v1"
    )
    return (
        "responses"
        if provider == "openai_compatible" and official
        else "chat_completions"
    )
