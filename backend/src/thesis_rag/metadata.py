from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator


SCHEMA = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;
CREATE TABLE IF NOT EXISTS documents (
  document_id TEXT PRIMARY KEY,
  document_name TEXT NOT NULL,
  source_path TEXT NOT NULL,
  source_sha256 TEXT NOT NULL,
  chunking_version TEXT NOT NULL,
  normalization_version TEXT NOT NULL,
  embedding_model TEXT NOT NULL,
  ingestion_fingerprint TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('ready','failed')),
  chunk_count INTEGER NOT NULL,
  error_message TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS chunks (
  chunk_id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL REFERENCES documents(document_id) ON DELETE CASCADE,
  chunk_index INTEGER NOT NULL,
  raw_text TEXT NOT NULL,
  normalized_text TEXT NOT NULL,
  embedding_text TEXT,
  token_count INTEGER NOT NULL,
  page_start INTEGER,
  page_end INTEGER,
  pages_json TEXT NOT NULL,
  bboxes_json TEXT NOT NULL,
  prev_chunk_id TEXT,
  next_chunk_id TEXT,
  element_ids_json TEXT NOT NULL,
  source_fragments_json TEXT NOT NULL,
  chunking_version TEXT NOT NULL,
  embedding_model TEXT NOT NULL,
  UNIQUE(document_id, chunk_index)
);
CREATE INDEX IF NOT EXISTS idx_chunks_document ON chunks(document_id, chunk_index);
CREATE TABLE IF NOT EXISTS document_tables (
  table_id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL REFERENCES documents(document_id) ON DELETE CASCADE,
  chunk_id TEXT,
  caption TEXT NOT NULL,
  pages_json TEXT NOT NULL,
  markdown TEXT NOT NULL,
  structure_json TEXT NOT NULL,
  docling_ref TEXT,
  raw_docling_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_document_tables_document ON document_tables(document_id);
CREATE TABLE IF NOT EXISTS document_images (
  image_id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL REFERENCES documents(document_id) ON DELETE CASCADE,
  chunk_id TEXT,
  caption TEXT NOT NULL,
  pages_json TEXT NOT NULL,
  bboxes_json TEXT NOT NULL,
  file_path TEXT,
  docling_ref TEXT,
  status TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_document_images_document ON document_images(document_id);
CREATE TABLE IF NOT EXISTS ingestion_jobs (
  job_id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL,
  ingestion_fingerprint TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('staging','complete','failed','deleting')),
  error_message TEXT,
  started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def ensure_fts(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS plugin_fts USING fts5(chunk_id UNINDEXED,document_id UNINDEXED,text)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS plugin_fts_commits(document_id TEXT PRIMARY KEY)"
    )


def encode_fragments(fragments):
    # Keep the normalized form directly accessible. Only exact duplicates can
    # be reconstructed; normalized spans and differing source text are evidence.
    packed = []
    for fragment in fragments:
        text = fragment.get("normalized_text")
        if isinstance(text, str) and text == fragment.get("raw_text") == fragment.get(
            "text"
        ):
            fragment = dict(fragment)
            del fragment["raw_text"], fragment["text"]
            fragment["_same_text_v1"] = True
        packed.append(fragment)
    return json.dumps(packed, ensure_ascii=False, separators=(",", ":"))


def decode_fragments(value):
    fragments = json.loads(value)
    for fragment in fragments:
        if fragment.pop("_same_text_v1", False):
            fragment["raw_text"] = fragment["text"] = fragment["normalized_text"]
    return fragments


class MetadataStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(chunks)")}
            if "embedding_text" not in columns:
                conn.execute("ALTER TABLE chunks ADD COLUMN embedding_text TEXT")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def get_document(self, document_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE document_id=?", (document_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_documents(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM documents ORDER BY created_at, document_id"
            ).fetchall()
        return [dict(row) for row in rows]

    def begin_job(
        self, job_id: str, document_id: str, fingerprint: str, status: str = "staging"
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO ingestion_jobs(job_id,document_id,ingestion_fingerprint,status,updated_at) VALUES(?,?,?,?,CURRENT_TIMESTAMP)",
                (job_id, document_id, fingerprint, status),
            )

    def finish_job(self, job_id: str, status: str, error: str | None = None) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE ingestion_jobs SET status=?,error_message=?,updated_at=CURRENT_TIMESTAMP WHERE job_id=?",
                (status, error, job_id),
            )

    def incomplete_jobs(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM ingestion_jobs WHERE status IN ('staging','deleting')"
            ).fetchall()
        return [dict(row) for row in rows]

    def replace_document(
        self,
        document: dict[str, Any],
        chunks: list[dict[str, Any]],
        tables: list[dict[str, Any]] | None = None,
        images: list[dict[str, Any]] | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "DELETE FROM documents WHERE document_id=?", (document["document_id"],)
            )
            conn.execute(
                """INSERT INTO documents(
                document_id,document_name,source_path,source_sha256,chunking_version,
                normalization_version,embedding_model,ingestion_fingerprint,status,chunk_count,error_message
                ) VALUES(?,?,?,?,?,?,?,?,?,?,NULL)""",
                (
                    document["document_id"],
                    document["document_name"],
                    document["source_path"],
                    document["source_sha256"],
                    document["chunking_version"],
                    document["normalization_version"],
                    document["embedding_model"],
                    document["ingestion_fingerprint"],
                    "ready",
                    len(chunks),
                ),
            )
            conn.executemany(
                """INSERT INTO chunks(
                chunk_id,document_id,chunk_index,raw_text,normalized_text,token_count,page_start,page_end,
                pages_json,bboxes_json,prev_chunk_id,next_chunk_id,element_ids_json,source_fragments_json,
                chunking_version,embedding_model,embedding_text) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                [
                    (
                        chunk["chunk_id"],
                        chunk["document_id"],
                        chunk["chunk_index"],
                        chunk["raw_text"],
                        chunk["normalized_text"],
                        chunk["token_count"],
                        chunk.get("page_start"),
                        chunk.get("page_end"),
                        json.dumps(chunk.get("pages", []), ensure_ascii=False),
                        json.dumps(chunk.get("bboxes", []), ensure_ascii=False),
                        chunk.get("prev_chunk_id"),
                        chunk.get("next_chunk_id"),
                        json.dumps(chunk.get("element_ids", []), ensure_ascii=False),
                        encode_fragments(chunk.get("source_fragments", [])),
                        chunk["chunking_version"],
                        document["embedding_model"],
                        chunk.get("embedding_text"),
                    )
                    for chunk in chunks
                ],
            )
            conn.executemany(
                "INSERT INTO document_tables(table_id,document_id,chunk_id,caption,pages_json,markdown,structure_json,docling_ref,raw_docling_json) VALUES(?,?,?,?,?,?,?,?,?)",
                [
                    (
                        t["table_id"],
                        t["document_id"],
                        t.get("chunk_id"),
                        t.get("caption", ""),
                        json.dumps(t.get("pages", []), ensure_ascii=False),
                        t.get("markdown", ""),
                        json.dumps(t.get("structure", {}), ensure_ascii=False),
                        t.get("docling_ref"),
                        json.dumps(t.get("raw_docling", {}), ensure_ascii=False),
                    )
                    for t in tables or []
                ],
            )
            conn.executemany(
                "INSERT INTO document_images(image_id,document_id,chunk_id,caption,pages_json,bboxes_json,file_path,docling_ref,status) VALUES(?,?,?,?,?,?,?,?,?)",
                [
                    (
                        i["image_id"],
                        i["document_id"],
                        i.get("chunk_id"),
                        i.get("caption", ""),
                        json.dumps(i.get("pages", []), ensure_ascii=False),
                        json.dumps(i.get("bboxes", []), ensure_ascii=False),
                        i.get("file_path"),
                        i.get("docling_ref"),
                        i.get("status", "image_unavailable"),
                    )
                    for i in images or []
                ],
            )

    def list_tables(self, document_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT t.* FROM document_tables t JOIN documents d USING(document_id) WHERE t.document_id=? AND d.status='ready' ORDER BY t.table_id",
                (document_id,),
            ).fetchall()
        return [self._decode_table(row) for row in rows]

    def get_table(self, table_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT t.*,d.document_name,d.source_path FROM document_tables t JOIN documents d USING(document_id) WHERE t.table_id=? AND d.status='ready'",
                (table_id,),
            ).fetchone()
        return self._decode_table(row) if row else None

    @staticmethod
    def _decode_table(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        for key in ("pages", "structure", "raw_docling"):
            item[key] = json.loads(item.pop(key + "_json"))
        return item

    def list_images(self, document_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT i.* FROM document_images i JOIN documents d USING(document_id) WHERE i.document_id=? AND d.status='ready' ORDER BY i.image_id",
                (document_id,),
            ).fetchall()
        return [self._decode_image(row) for row in rows]

    def get_image(self, image_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT i.*,d.document_name,d.source_path FROM document_images i JOIN documents d USING(document_id) WHERE i.image_id=? AND d.status='ready'",
                (image_id,),
            ).fetchone()
        return self._decode_image(row) if row else None

    @staticmethod
    def _decode_image(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        for key in ("pages", "bboxes"):
            item[key] = json.loads(item.pop(key + "_json"))
        return item

    def delete_document(self, document_id: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM documents WHERE document_id=?", (document_id,))

    def mark_document_failed(self, document_id: str, error: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE documents SET status='failed',error_message=?,updated_at=CURRENT_TIMESTAMP WHERE document_id=?",
                (error[:2000], document_id),
            )

    @staticmethod
    def _decode_chunk(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        item = dict(row)
        for field in (
            "pages_json",
            "bboxes_json",
            "element_ids_json",
        ):
            item[field.removesuffix("_json")] = json.loads(item.pop(field))
        item["source_fragments"] = decode_fragments(item.pop("source_fragments_json"))
        return item

    def get_chunk(self, chunk_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                """SELECT c.*,d.document_name,d.source_path,d.source_sha256,d.status,d.ingestion_fingerprint
                FROM chunks c JOIN documents d USING(document_id) WHERE c.chunk_id=? AND d.status='ready'""",
                (chunk_id,),
            ).fetchone()
        return self._decode_chunk(row)

    def get_document_chunks(self, document_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT c.*,d.document_name,d.source_path,d.source_sha256,d.status,d.ingestion_fingerprint
                FROM chunks c JOIN documents d USING(document_id)
                WHERE c.document_id=? AND d.status='ready' ORDER BY c.chunk_index""",
                (document_id,),
            ).fetchall()
        return [self._decode_chunk(row) for row in rows if row is not None]  # type: ignore[misc]

    def neighbors(self, chunk_id: str, before: int, after: int) -> list[dict[str, Any]]:
        current = self.get_chunk(chunk_id)
        if current is None:
            return []
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT c.*,d.document_name,d.source_path,d.source_sha256,d.status,d.ingestion_fingerprint
                FROM chunks c JOIN documents d USING(document_id)
                WHERE c.document_id=? AND c.chunk_index BETWEEN ? AND ? AND d.status='ready'
                ORDER BY c.chunk_index""",
                (
                    current["document_id"],
                    max(0, current["chunk_index"] - before),
                    current["chunk_index"] + after,
                ),
            ).fetchall()
        return [self._decode_chunk(row) for row in rows if row is not None]  # type: ignore[misc]
