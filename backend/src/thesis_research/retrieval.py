from __future__ import annotations

import re
import sqlite3
import threading
from pathlib import Path
from typing import Any

from thesis_rag.embedding import EmbeddingConfigurationError, EmbeddingServiceError
from thesis_rag.service import RAGService


def query_terms(query: str) -> list[str]:
    terms: list[str] = []
    for part in re.findall(r"[\u4e00-\u9fff]+|[A-Za-z0-9]{3,}", query.lower()):
        if re.fullmatch(r"[\u4e00-\u9fff]+", part):
            terms.extend(part[i : i + 2] for i in range(max(0, len(part) - 1)))
        else:
            terms.append(part)
    return list(dict.fromkeys(terms))[:30]


def query_terms_full(text: str) -> list[str]:
    terms = []
    for part in re.findall(r"[\u4e00-\u9fff]+|[A-Za-z0-9]+", text.lower()):
        terms.extend(part[i : i + 2] for i in range(len(part) - 1)) if re.search(
            r"[\u4e00-\u9fff]", part
        ) else terms.append(part)
    return terms


class LocalLexicalSearch:
    """In-memory FTS5 trigram/BM25 view of the existing SQLite chunks."""

    def __init__(self, rag: RAGService) -> None:
        self.rag = rag
        self.conn = sqlite3.connect(
            getattr(
                rag,
                "lexical_path",
                rag.metadata.path.parent / "literature_search_v2.sqlite3",
            ),
            check_same_thread=False,
            timeout=30,
        )
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS literature_fts USING fts5(chunk_id UNINDEXED, document_id UNINDEXED, text, tokenize='unicode61')"
        )
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS fingerprints(document_id TEXT PRIMARY KEY, fingerprint TEXT)"
        )
        self.conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS metadata_fts USING fts5(document_id UNINDEXED,title)"
        )
        self.signature = tuple(
            sorted(
                self.conn.execute(
                    "SELECT document_id,fingerprint FROM fingerprints"
                ).fetchall()
            )
        )
        self.lock = threading.Lock()

    def _signature(self) -> tuple[tuple[str, str], ...]:
        return tuple(
            sorted(
                (item["document_id"], item["ingestion_fingerprint"])
                for item in self.rag.list_documents()
                if item["status"] == "ready"
            )
        )

    def _refresh(self) -> None:
        signature = self._signature()
        if signature == self.signature:
            return
        old = dict(self.signature)
        new = dict(signature)
        changed = {d for d, fp in new.items() if old.get(d) != fp}
        docs = {d["document_id"]: d for d in self.rag.list_documents()}
        with self.conn:
            for d in set(old) - set(new) | changed:
                self.conn.execute(
                    "DELETE FROM literature_fts WHERE document_id=?", (d,)
                )
                self.conn.execute("DELETE FROM metadata_fts WHERE document_id=?", (d,))
                self.conn.execute("DELETE FROM fingerprints WHERE document_id=?", (d,))
            with self.rag.metadata.connect() as source:
                for d in changed:
                    rows = source.execute(
                        "SELECT chunk_id,document_id,normalized_text FROM chunks WHERE document_id=? ORDER BY chunk_index",
                        (d,),
                    ).fetchall()
                    self.conn.executemany(
                        "INSERT INTO literature_fts(chunk_id,document_id,text) VALUES(?,?,?)",
                        [
                            (
                                r["chunk_id"],
                                d,
                                " ".join(query_terms_full(r["normalized_text"])),
                            )
                            for r in rows
                        ],
                    )
                    self.conn.execute(
                        "INSERT INTO metadata_fts VALUES(?,?)",
                        (
                            d,
                            " ".join(
                                query_terms_full(
                                    docs[d].get("metadata_search_text")
                                    or docs[d]["document_name"]
                                )
                            ),
                        ),
                    )
                    self.conn.execute(
                        "INSERT INTO fingerprints VALUES(?,?)", (d, new[d])
                    )
        self.signature = signature

    def metadata_search(self, query, n):
        with self.lock:
            self._refresh()
            expression = " OR ".join('"' + x + '"' for x in query_terms(query))
            if not expression:
                return []
            rows = self.conn.execute(
                "SELECT document_id,bm25(metadata_fts) FROM metadata_fts WHERE metadata_fts MATCH ? ORDER BY bm25(metadata_fts) LIMIT ?",
                (expression, n),
            ).fetchall()
        docs = {d["document_id"]: d for d in self.rag.list_documents()}
        return [docs[d] | {"score": score} for d, score in rows if d in docs]

    def search(
        self, query: str, top_k: int = 5, document_id: str | None = None
    ) -> list[dict[str, Any]]:
        if top_k < 1 or not query.strip():
            raise ValueError("query must be non-empty and top_k positive")
        terms = query_terms(query)
        if not terms:
            return []
        match = " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)
        with self.lock:
            self._refresh()
            sql = "SELECT chunk_id,bm25(literature_fts) AS score FROM literature_fts WHERE literature_fts MATCH ?"
            params: list[Any] = [match]
            if document_id:
                sql += " AND document_id=?"
                params.append(document_id)
            sql += " ORDER BY score LIMIT ?"
            params.append(top_k)
            hits = self.conn.execute(sql, params).fetchall()
        results: list[dict[str, Any]] = []
        for chunk_id, score in hits:
            chunk = self.rag.get_chunk(chunk_id)
            if chunk is None:
                continue
            results.append(
                {
                    "chunk_id": chunk_id,
                    "document_id": chunk["document_id"],
                    "document_name": chunk["document_name"],
                    "text": chunk["normalized_text"],
                    "pages": chunk["pages"],
                    "page_start": chunk["page_start"],
                    "page_end": chunk["page_end"],
                    "score": float(score),
                    "score_semantics": "fts5_bm25_lower_is_better",
                    "source_path": chunk["source_path"],
                    "retrieval_method": "local_bm25",
                    "retrieval_warning": "SiliconFlow Embedding 暂不可用，改用本地词项检索；语义相关性可能降低。",
                }
            )
        return results


class RetrievalAdapter:
    def __init__(self, rag: RAGService) -> None:
        self.rag = rag
        self.lexical: LocalLexicalSearch | None = None

    def match_named_documents(self, question: str) -> list[dict[str, Any]]:
        """Match complete filenames or filename titles against the live catalogue."""
        list_documents = getattr(self.rag, "list_documents", None)
        if list_documents is None:
            return []

        def normalize(value: str) -> str:
            return re.sub(r"\s+", "", value).casefold()

        query = normalize(question)
        quoted_titles = set(re.findall(r"《([^《》]+)》", query))
        matches = []
        for document in list_documents():
            if document["status"] not in ("ready", "metadata_ready"):
                continue
            stem = normalize(Path(document["document_name"]).stem)
            # Imported files often end in _作者.pdf.
            names = {stem, stem.rsplit("_", 1)[0]} - {""}
            lengths = [
                len(name)
                for name in names
                if name in quoted_titles
                or name == query
                or (len(name) >= 8 and name in query)
            ]
            if lengths:
                matches.append((max(lengths), document))
        return [
            document for _, document in sorted(matches, key=lambda match: -match[0])[:5]
        ]

    def search(
        self, query: str, top_k: int = 5, document_id: str | None = None
    ) -> list[dict[str, Any]]:
        if not hasattr(self.rag, "metadata"):
            return [
                row | {"retrieval_method": "semantic"}
                for row in self.rag.search(query, top_k, document_id)
            ]
        if document_id and hasattr(self.rag, "quick_hits"):
            quick = getattr(self.rag, "quick_hits")(document_id, query, top_k)
            if quick is not None:
                self.last_method = "pdf_text"
                return quick
        if self.lexical is None:
            self.lexical = (
                getattr(self.rag, "lexical_search")()
                if hasattr(self.rag, "lexical_search")
                else LocalLexicalSearch(self.rag)
            )
        assert self.lexical is not None, (
            "Lexical search factory did not return a search service"
        )
        lexical = self.lexical.search(query, max(30, top_k * 8), document_id)
        try:
            semantic = self.rag.search(query, max(30, top_k * 8), document_id)
        except (EmbeddingServiceError, EmbeddingConfigurationError):
            self.last_method = "local_bm25"
            return self._with_direct_fallback(
                lexical[:top_k], query, top_k, document_id
            )
        self.last_method = "hybrid_rrf"
        scores = {}
        rows = {}
        ranks = {}
        for channel, hits in [("bm25", lexical), ("chroma", semantic)]:
            for rank, row in enumerate(hits, 1):
                key = row["chunk_id"]
                rows[key] = row
                scores[key] = scores.get(key, 0) + 1 / (60 + rank)
                ranks.setdefault(key, {})[channel] = {
                    "rank": rank,
                    "score": row["score"],
                    "semantics": row["score_semantics"],
                }
        result = [
            rows[k]
            | {
                "retrieval_method": "hybrid_rrf",
                "score": scores[k],
                "score_semantics": "rrf_higher_is_better",
                "channel_ranks": ranks[k],
            }
            for k in sorted(scores, key=lambda k: (-scores[k], k))[:top_k]
        ]
        return self._with_direct_fallback(result, query, top_k, document_id)

    def _with_direct_fallback(self, rows, query, top_k, document_id):
        if document_id or not hasattr(self.rag, "read_matching_candidates"):
            return rows
        if rows and getattr(self.rag, "has_literal_evidence")(rows, query):
            return rows
        direct = getattr(self.rag, "read_matching_candidates")(query, top_k)
        if not direct:
            return rows
        if not rows:
            self.last_method = "pdf_text"
            return direct
        # Keep a page-verified literal match when unrelated semantic or partial
        # keyword matches would fill the list. Preserve the other results' order.
        first = direct[0]
        return [first, *[row for row in rows if row["chunk_id"] != first["chunk_id"]]][
            :top_k
        ]
