from __future__ import annotations

import time
import math
from typing import Any

import httpx
from llama_index.core.embeddings import BaseEmbedding
from pydantic import PrivateAttr


class EmbeddingConfigurationError(RuntimeError):
    pass


class EmbeddingServiceError(RuntimeError):
    pass


class SiliconFlowEmbedding(BaseEmbedding):
    """Small, verified adapter for SiliconFlow's /v1/embeddings endpoint."""

    api_base: str = "https://api.siliconflow.cn/v1"
    timeout_seconds: float = 60.0
    max_retries: int = 3
    _api_key: str = PrivateAttr()
    _client: httpx.Client = PrivateAttr()
    _dimension: int | None = PrivateAttr(default=None)
    _custom_client: bool = PrivateAttr(default=False)

    def __init__(
        self, *, api_key: str, client: httpx.Client | None = None, **kwargs: Any
    ) -> None:
        if not api_key or not api_key.strip():
            raise EmbeddingConfigurationError("SILICONFLOW_API_KEY is not configured")
        super().__init__(**kwargs)
        self._api_key = api_key.strip()
        self._client = client or httpx.Client(timeout=self.timeout_seconds)
        self._custom_client = client is not None

    @property
    def service_id(self) -> str:
        return f"siliconflow:{self.model_name}@{self.api_base}/embeddings"

    @property
    def dimension(self) -> int | None:
        return self._dimension

    def _before_http(self):
        pass

    def _after_http(self, started, status, usage, count):
        pass

    def _request(self, texts: list[str]) -> list[list[float]]:
        if not texts or any(
            not isinstance(text, str) or not text.strip() for text in texts
        ):
            raise ValueError("Embedding input must contain non-empty strings")
        url = f"{self.api_base.rstrip('/')}/embeddings"
        last_error: Exception | None = None
        for attempt in range(self.max_retries):
            self._before_http()
            started = time.monotonic()
            status = "failed"
            usage = None
            try:
                post = self._client.post
                options = {}
                # Background indexing keeps its existing transport. A research
                # query must release its socket immediately when the user stops.
                from research_core.cancellation import active_turn

                if active_turn.get() is not None and not self._custom_client:
                    from research_core.http import post

                    options["timeout"] = self.timeout_seconds
                response = post(
                    url,
                    headers={
                        "Authorization": f"Bearer {self._api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": self.model_name,
                        "input": texts,
                        "encoding_format": "float",
                    },
                    **options,
                )
                if (
                    response.status_code in {429, 500, 502, 503, 504}
                    and attempt + 1 < self.max_retries
                ):
                    time.sleep(0.5 * (2**attempt))
                    continue
                response.raise_for_status()
                payload = response.json()
                usage = payload.get("usage")
                rows = payload.get("data", [])
                if sorted(row.get("index", -1) for row in rows) != list(
                    range(len(texts))
                ):
                    raise EmbeddingServiceError(
                        "Embedding response indexes do not match inputs"
                    )
                rows = sorted(rows, key=lambda row: row["index"])
                vectors = [row.get("embedding") for row in rows]
                if len(vectors) != len(texts) or any(
                    not isinstance(v, list) or not v for v in vectors
                ):
                    raise EmbeddingServiceError(
                        "Embedding response count or shape is invalid"
                    )
                dimension = len(vectors[0])
                if any(len(vector) != dimension for vector in vectors):
                    raise EmbeddingServiceError(
                        "Embedding response dimensions are inconsistent"
                    )
                if self._dimension is not None and dimension != self._dimension:
                    raise EmbeddingServiceError(
                        "Embedding dimension changed during this process"
                    )
                self._dimension = dimension
                values = [[float(value) for value in vector] for vector in vectors]
                if not all(math.isfinite(v) for vec in values for v in vec):
                    raise EmbeddingServiceError("Nonfinite vector")
                status = "complete"
                return values
            except (httpx.HTTPError, ValueError, EmbeddingServiceError) as exc:
                last_error = exc
                if attempt + 1 < self.max_retries and isinstance(
                    exc, httpx.TransportError
                ):
                    time.sleep(0.5 * (2**attempt))
                    continue
                break
            finally:
                self._after_http(started, status, usage, len(texts))
        raise EmbeddingServiceError(
            f"SiliconFlow embedding request failed: {last_error}"
        ) from last_error

    def _get_query_embedding(self, query: str) -> list[float]:
        return self._request([query])[0]

    async def _aget_query_embedding(self, query: str) -> list[float]:
        return self._get_query_embedding(query)

    def _get_text_embedding(self, text: str) -> list[float]:
        return self._request([text])[0]

    async def _aget_text_embedding(self, text: str) -> list[float]:
        return self._get_text_embedding(text)

    def _get_text_embeddings(self, texts: list[str]) -> list[list[float]]:
        return self._request(texts)

    async def _aget_text_embeddings(self, texts: list[str]) -> list[list[float]]:
        return self._get_text_embeddings(texts)
