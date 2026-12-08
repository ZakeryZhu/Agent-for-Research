from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

from .config import ResearchConfig
from .store import ResearchStore


def _terms(query: str) -> list[str]:
    parts = re.findall(r"[\u4e00-\u9fff]+|[A-Za-z0-9]{3,}", query.lower())
    terms: list[str] = []
    for part in parts:
        terms.extend(part[i : i + 3] for i in range(len(part) - 2)) if re.search(
            r"[\u4e00-\u9fff]", part
        ) else terms.append(part)
    return list(dict.fromkeys(terms))[:24]


def _cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        return -1.0
    norm = math.sqrt(sum(x * x for x in a) * sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b)) / norm if norm else -1.0


class HybridMemoryRetrieval:
    """Separate FTS5/BM25 and cached embedding indexes for chat and research memories."""

    def __init__(
        self,
        store: ResearchStore,
        config: ResearchConfig,
        *,
        embedding: Any | None = None,
    ) -> None:
        self.store, self.config, self.embedding = store, config, embedding

    def _candidates(
        self, conversation_id: str, exclude_task_id: str
    ) -> list[dict[str, Any]]:
        messages = [
            m
            for m in self.store.conversation_messages(conversation_id)
            if m["task_id"] != exclude_task_id
        ]
        by_task: dict[str, dict[str, Any]] = {}
        for message in messages:
            item = by_task.setdefault(
                message["task_id"] or f"legacy_{message['message_id']}", {}
            )
            item[message["role"]] = message
        result: list[dict[str, Any]] = []
        for pair in by_task.values():
            if "user" not in pair or "assistant" not in pair:
                continue
            user, answer = pair["user"], pair["assistant"]
            result.append(
                {
                    "memory_id": f"cm_{answer['message_id']}",
                    "kind": "conversation",
                    "text": f"用户：{user['content']}\n助手：{answer['content']}",
                    "source_chunk_ids": answer["source_chunk_ids"],
                    "message_ids": [user["message_id"], answer["message_id"]],
                    "task_id": answer["task_id"],
                }
            )
        for row in self.store.list_research_memories(self.config.memory_namespace):
            result.append(
                {
                    "memory_id": row["memory_id"],
                    "kind": "research",
                    "text": f"主题：{row['topic']}\n内容：{row['content']}\n性质：{row['claim_origin']}；状态：{row['status']}",
                    "source_chunk_ids": row["source_chunk_ids"],
                    "message_ids": row["source_message_ids"],
                    "task_id": row["source_task_id"],
                }
            )
        return result

    def _bm25(self, query: str, candidates: list[dict[str, Any]]) -> list[str]:
        terms = _terms(query)
        if not terms:
            return []
        expression = " OR ".join('"' + part.replace('"', '""') + '"' for part in terms)
        message_map = {
            str(mid): item["memory_id"]
            for item in candidates
            if item["kind"] == "conversation"
            for mid in item["message_ids"]
        }
        allowed = {item["memory_id"] for item in candidates}
        with self.store.connect() as conn:
            try:
                chat = conn.execute(
                    "SELECT message_id,bm25(conversation_memory_fts) FROM conversation_memory_fts WHERE conversation_memory_fts MATCH ? LIMIT 200",
                    (expression,),
                ).fetchall()
                research = conn.execute(
                    "SELECT memory_id,bm25(research_memory_fts) FROM research_memory_fts WHERE research_memory_fts MATCH ? LIMIT 200",
                    (expression,),
                ).fetchall()
            except Exception:
                return []
        chat_scores: dict[str, float] = {}
        research_scores: dict[str, float] = {}
        for mid, score in chat:
            key = message_map.get(str(mid))
            if key:
                chat_scores[key] = min(chat_scores.get(key, 0.0), float(score))
        for key, score in research:
            if key in allowed:
                research_scores[key] = float(score)
        # BM25 scores from separate FTS tables are not directly comparable.
        groups = [
            sorted(chat_scores, key=lambda key: (chat_scores[key], key)),
            sorted(research_scores, key=lambda key: (research_scores[key], key)),
        ]
        fused: dict[str, float] = {}
        for group in groups:
            for rank, key in enumerate(group, 1):
                fused[key] = fused.get(key, 0) + 1 / (60 + rank)
        return sorted(fused, key=lambda key: (-fused[key], key))

    def _semantic(self, query: str, candidates: list[dict[str, Any]]) -> list[str]:
        if self.embedding is None or not candidates:
            raise RuntimeError("memory_embedding_unavailable")
        model_id = getattr(
            self.embedding,
            "service_id",
            getattr(self.embedding, "model_name", "memory-embedding"),
        )
        cached = self.store.cached_memory_embeddings(
            [x["memory_id"] for x in candidates], model_id
        )
        vectors: dict[str, list[float]] = {}
        missing: list[dict[str, Any]] = []
        for item in candidates:
            key = item["memory_id"]
            digest = hashlib.sha256(item["text"].encode()).hexdigest()
            row = cached.get(key)
            if row and row["content_hash"] == digest:
                vectors[key] = json.loads(row["vector_json"])
            else:
                missing.append(item)
        for offset in range(0, len(missing), 16):
            batch = missing[offset : offset + 16]
            embedded = self.embedding.get_text_embedding_batch(
                [x["text"] for x in batch]
            )
            for item, vector in zip(batch, embedded):
                vector = list(vector)
                vectors[item["memory_id"]] = vector
                self.store.cache_memory_embedding(
                    item["memory_id"],
                    model_id,
                    hashlib.sha256(item["text"].encode()).hexdigest(),
                    vector,
                )
        qvec = list(self.embedding.get_query_embedding(query))
        return sorted(vectors, key=lambda key: (-_cosine(qvec, vectors[key]), key))

    def search(
        self, question: str, conversation_id: str, task_id: str
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        candidates = self._candidates(conversation_id, task_id)
        lexical = self._bm25(question, candidates)
        degraded = False
        try:
            semantic = self._semantic(question, candidates)
        except Exception as exc:
            semantic, degraded = [], True
            embedding_error_type = type(exc).__name__
        ranks: dict[str, float] = {}
        for sequence in (lexical, semantic):
            for rank, key in enumerate(sequence, 1):
                ranks[key] = ranks.get(key, 0) + 1 / (60 + rank)
        conversations = [item for item in candidates if item["kind"] == "conversation"]
        # A short follow-up may have no lexical overlap; the latest complete turn is still a candidate.
        if conversations:
            latest = conversations[-1]["memory_id"]
            if latest not in ranks:
                ranks[latest] = 1 / 61
        ordered = sorted(
            (item for item in candidates if item["memory_id"] in ranks),
            key=lambda item: (-ranks[item["memory_id"]], item["memory_id"]),
        )
        reserved = [
            next((item for item in ordered if item["kind"] == kind), None)
            for kind in ("conversation", "research")
        ]
        selected = [item for item in reserved if item is not None]
        selected += [item for item in ordered if item not in selected][
            : max(0, self.config.context_candidate_limit - len(selected))
        ]
        selected = selected[: self.config.context_candidate_limit]
        return selected, {
            "method": "bm25+embedding_rrf" if not degraded else "bm25_fallback",
            "embedding_degraded": degraded,
            "embedding_error_type": embedding_error_type if degraded else None,
            "conversation_candidates": sum(
                x["kind"] == "conversation" for x in selected
            ),
            "research_candidates": sum(x["kind"] == "research" for x in selected),
            "total_available": len(candidates),
        }
