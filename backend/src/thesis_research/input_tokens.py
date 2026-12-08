"""Verify a threshold crossing with an official counting endpoint when available.

No generation, no user-visible output, no hypothetical cache-hit metric. The
same SDK serializer builds both the count input and the eventual model request.
Unsupported providers keep their explicitly configured/calibrated estimator.
"""

import hashlib
import json
from urllib.parse import urlsplit


class InputTokenCounter:
    def __init__(self):
        self.results = {}
        self.unavailable = set()

    def count(self, model, messages, *, timeout=15):
        from langchain_openai import ChatOpenAI

        bound = getattr(model, "bound", model)
        if not isinstance(bound, ChatOpenAI) or not bound.use_responses_api:
            return None, {"status": "unsupported"}
        url = urlsplit(str(bound.root_client.base_url))
        if (
            url.scheme != "https"
            or url.hostname != "api.openai.com"
            or url.port not in (None, 443)
            or url.path.rstrip("/") != "/v1"
        ):
            return None, {"status": "unsupported"}
        identity = (str(bound.root_client.base_url), bound.model_name)
        if identity in self.unavailable:
            return None, {"status": "unavailable"}
        payload = bound._get_request_payload(messages, **getattr(model, "kwargs", {}))
        fields = {
            "input",
            "instructions",
            "model",
            "parallel_tool_calls",
            "reasoning",
            "text",
            "tool_choice",
            "tools",
        }
        request = {k: v for k, v in payload.items() if k in fields}
        if (
            "input" not in request
            or payload.get("previous_response_id")
            or payload.get("conversation")
        ):
            return None, {"status": "unsupported_stateful_request"}
        key = hashlib.sha256(
            json.dumps(request, sort_keys=True, default=str).encode()
        ).hexdigest()
        if key in self.results:
            return self.results[key], {
                "status": "counted",
                "source": "openai_input_tokens",
                "reused": True,
            }
        try:
            result = bound.root_client.with_options(
                max_retries=0
            ).responses.input_tokens.count(**request, timeout=timeout)
            count = result.input_tokens
            if type(count) is not int or not 0 < count < 100_000_000:
                raise ValueError("invalid input count")
        except Exception as exc:
            self.unavailable.add(identity)
            # Exception strings can contain full input or credentials.
            return None, {
                "status": "unavailable",
                "error_type": type(exc).__name__,
                "http_status": getattr(exc, "status_code", None),
            }
        if len(self.results) >= 16:
            self.results.pop(next(iter(self.results)))
        self.results[key] = count
        return count, {
            "status": "counted",
            "source": "openai_input_tokens",
            "reused": False,
        }
