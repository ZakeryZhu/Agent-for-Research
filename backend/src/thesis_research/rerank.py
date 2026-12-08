"""SiliconFlow text reranking and exact-request score reuse."""

import hashlib
import json
import math
import time

import httpx

MODEL = "Qwen/Qwen3-VL-Reranker-8B"
URL = "https://api.siliconflow.cn/v1/rerank"
INPUT_VERSION = "title-abstract-matches-v2-native"
CACHE_SECONDS = 86400
MAX_BODY_BYTES = 96 * 1024


class RerankError(RuntimeError):
    def __init__(self, code, trace_id=None, retryable=False):
        super().__init__(code)
        self.code, self.trace_id, self.retryable = code, trace_id, retryable


def paper_text(paper):
    parts = [paper["title"]]
    if paper.get("discovery_excerpt"):
        parts.append(
            "Zotero 全文缓存命中片段（发现线索，待核查正文页码）："
            + paper["discovery_excerpt"]
        )
    parts.append(paper.get("abstract", ""))
    parts.extend(paper.get("matching_excerpts", [])[:2])
    return "\n".join(str(part).strip() for part in parts if part)[:1500]


def parse_scores(results, count):
    scores = {}
    for item in results:
        i, score = item["index"], item["relevance_score"]
        if type(i) is not int or not 0 <= i < count or i in scores:
            raise RerankError("invalid_result_index")
        if (
            type(score) not in (int, float)
            or not math.isfinite(score)
            or not 0 <= score <= 1
        ):
            raise RerankError("invalid_relevance_score")
        scores[i] = float(score)
    if len(scores) != count:
        raise RerankError("missing_result_index")
    return [scores[i] for i in range(count)]


def reported_usage(meta):
    tokens = meta.get("tokens")
    if isinstance(tokens, dict) and all(
        type(tokens.get(k)) is int and tokens[k] >= 0
        for k in ("input_tokens", "output_tokens")
    ):
        return {k: tokens[k] for k in ("input_tokens", "output_tokens")}
    return None


def request_bytes(query, documents, model=MODEL):
    body = dict(model=model, query=query, documents=documents, return_documents=False)
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()


class SiliconFlowReranker:
    def __init__(self, safety, post=None):
        self.safety = safety
        if post is None:
            from .cancellable_io import post
        self.post = post
        with safety.store.connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS rerank_request_cache(cache_key TEXT PRIMARY KEY, expires REAL, scores TEXT)"
            )

    def request(self, query, documents, deadline):
        cfg = self.safety.config
        if not cfg.rerank_api_key:
            raise RerankError("missing_credential")
        url = cfg.rerank_api_base.rstrip("/") + "/rerank"
        wire = request_bytes(query, documents, cfg.rerank_model)
        if len(wire) > MAX_BODY_BYTES:
            raise RerankError("request_too_large")
        key = hashlib.sha256(
            (url + "|" + INPUT_VERSION + "|" + cfg.rerank_cache_revision + "|").encode()
            + wire
        ).hexdigest()
        with self.safety.store.connect() as conn:
            row = conn.execute(
                "SELECT scores FROM rerank_request_cache WHERE cache_key=? AND expires>?",
                (key, time.time()),
            ).fetchone()
        if row:
            self.safety.store.record_event(
                self.safety.task_id,
                "检索",
                "精排缓存命中",
                {"document_count": len(documents)},
            )
            return json.loads(row[0])
        reserve = len(wire) + len(documents) * (len(query.encode()) + 256)
        for attempt in range(2):
            if time.monotonic() >= deadline:
                raise RerankError("library_deadline")
            remaining = self.safety.begin_request("rerank_api", reserve)
            started = time.monotonic()
            usage = billed = trace = error = None
            try:
                response = self.post(
                    url,
                    content=wire,
                    headers={
                        "Authorization": "Bearer " + cfg.rerank_api_key,
                        "Content-Type": "application/json",
                    },
                    timeout=min(20, remaining, max(0.1, deadline - started)),
                    follow_redirects=False,
                )
                trace = response.headers.get(
                    "x-siliconcloud-trace-id"
                ) or response.headers.get("x-trace-id")
                if response.status_code != 200:
                    raise RerankError(
                        f"http_{response.status_code}",
                        trace,
                        response.status_code in {429, 500, 502, 503, 504},
                    )
                data = response.json()
                meta = data.get("meta") or {}
                usage, billed = reported_usage(meta), meta.get("billed_units")
                scores = parse_scores(data["results"], len(documents))
            except httpx.TransportError as exc:
                error = RerankError(type(exc).__name__, trace, True)
            except RerankError as exc:
                error = RerankError(exc.code, exc.trace_id or trace, exc.retryable)
            except (ValueError, KeyError, TypeError, AttributeError):
                error = RerankError("invalid_response", trace)
            finally:
                self.safety.finish_request(
                    "rerank_api",
                    reserve,
                    usage,
                    time.monotonic() - started,
                    attempt=attempt + 1,
                    document_count=len(documents),
                    trace_id=trace,
                    billed_units=billed,
                    error_type=error.code if error else None,
                )
            if error is None:
                with self.safety.store.connect() as conn:
                    now = time.time()
                    conn.execute(
                        "DELETE FROM rerank_request_cache WHERE expires<=?", (now,)
                    )
                    conn.execute(
                        "INSERT OR REPLACE INTO rerank_request_cache VALUES(?,?,?)",
                        (key, now + CACHE_SECONDS, json.dumps(scores)),
                    )
                return scores
            if not error.retryable or attempt == 1:
                raise error
            if time.monotonic() + 0.5 < deadline:
                time.sleep(0.5)
        raise RerankError("library_deadline")

    def rank(self, query, papers, deadline):
        scores = {}
        n = self.safety.config.rerank_batch_size
        batch, documents = [], []

        def score_batch():
            values = self.request(query, documents, deadline)
            scores.update(zip(batch, values, strict=True))

        for p in papers:
            doc = paper_text(p)
            if batch and (
                len(batch) >= n
                or len(request_bytes(query, documents + [doc])) > MAX_BODY_BYTES
            ):
                score_batch()
                batch, documents = [], []
            batch.append(p["document_id"])
            documents.append(doc)
        if batch:
            score_batch()
        # Stable sort preserves input RRF order on ties, including unranked native additions.
        ranked = sorted(papers, key=lambda p: -scores[p["document_id"]])
        for rank, p in enumerate(ranked, 1):
            p.update(rerank_rank=rank, rerank_score=scores[p["document_id"]])
        return ranked
