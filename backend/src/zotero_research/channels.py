"""Search only published channels and apply scope restrictions before ranking."""

import hashlib
import sqlite3
from thesis_research.retrieval import query_terms, query_terms_full


def catalogue_id(row):
    return (
        row.get("text_id")
        or row.get("document_id")
        or "doc_"
        + hashlib.sha256(("attachment:" + row["source_id"]).encode()).hexdigest()[:16]
    )


class ChannelSearch:
    def __init__(self, rag):
        self.rag = rag

    def metadata_search(self, query, n):
        terms = query_terms(query)
        if not terms:
            return []
        docs = {r["document_id"]: r for r in self.rag.list_documents()}
        db = sqlite3.connect(":memory:")
        try:
            db.execute("CREATE VIRTUAL TABLE m USING fts5(id UNINDEXED,content)")
            db.executemany(
                "INSERT INTO m VALUES(?,?)",
                [
                    (k, " ".join(query_terms_full(v["metadata_search_text"])))
                    for k, v in docs.items()
                ],
            )
            hits = db.execute(
                "SELECT id,bm25(m) FROM m WHERE m MATCH ? ORDER BY bm25(m),id LIMIT ?",
                (" OR ".join('"' + t + '"' for t in terms), n),
            )
            return [docs[k] | {"score": v} for k, v in hits]
        finally:
            db.close()

    def search(self, query, top_k=5, document_id=None):
        if not query.strip() or top_k < 1:
            raise ValueError("invalid query")
        if document_id:
            document_id = self.rag.resolve_document(document_id)
        ids = self.rag.channel_ids("lexical")
        if document_id:
            ids &= {document_id}
        terms = query_terms(query)
        if not ids or not terms:
            return []
        marks = ",".join("?" for _ in ids)
        with self.rag.metadata.connect() as db:
            hits = db.execute(
                "SELECT chunk_id,bm25(plugin_fts) FROM plugin_fts WHERE plugin_fts MATCH ? AND document_id IN ("
                + marks
                + ") ORDER BY bm25(plugin_fts),chunk_id LIMIT ?",
                (" OR ".join('"' + t + '"' for t in terms), *sorted(ids), top_k),
            ).fetchall()
        rows = []
        for cid, score in hits:
            c = self.rag.get_chunk(cid)
            if c:
                rows.append(
                    c
                    | {
                        "text": c.get("embedding_text") or c["normalized_text"],
                        "score": score,
                        "score_semantics": "fts5_bm25_lower_is_better",
                        "retrieval_method": "local_bm25",
                    }
                )
        return rows
