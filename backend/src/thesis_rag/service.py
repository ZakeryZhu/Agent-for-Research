from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path
from typing import Any, Callable

import chromadb
from chromadb.config import Settings as ChromaSettings
from llama_index.core.schema import TextNode
from llama_index.vector_stores.chroma import ChromaVectorStore

from rag_chunking.docling_parser import file_sha256, stable_document_id
from rag_chunking.pipeline import run_pipeline

from .config import RAGConfig
from .embedding import EmbeddingConfigurationError, SiliconFlowEmbedding
from .metadata import MetadataStore


def chunks_to_nodes(
    chunks: list[dict[str, Any]], embedding_model: str
) -> list[TextNode]:
    nodes: list[TextNode] = []
    for chunk in chunks:
        metadata = {
            "chunk_id": chunk["chunk_id"],
            "document_id": chunk["document_id"],
            "document_name": chunk["document_name"],
            "source_path": chunk["source_path"],
            "source_sha256": chunk["source_sha256"],
            "chunk_index": int(chunk["chunk_index"]),
            "page_start": int(chunk["page_start"])
            if chunk.get("page_start") is not None
            else -1,
            "page_end": int(chunk["page_end"])
            if chunk.get("page_end") is not None
            else -1,
            "prev_chunk_id": chunk.get("prev_chunk_id") or "",
            "next_chunk_id": chunk.get("next_chunk_id") or "",
            "chunking_version": chunk["chunking_version"],
            "embedding_model": embedding_model,
        }
        nodes.append(
            TextNode(
                id_=chunk["chunk_id"],
                text=chunk.get("embedding_text") or chunk["normalized_text"],
                metadata=metadata,
                excluded_embed_metadata_keys=list(metadata),
                excluded_llm_metadata_keys=[],
            )
        )
    return nodes


class RAGService:
    def __init__(
        self, config: RAGConfig | None = None, *, embedding: Any | None = None
    ) -> None:
        self.config = config or RAGConfig.from_env()
        self.config.ensure_directories()
        self.metadata = MetadataStore(self.config.sqlite_path)
        self.chroma = chromadb.PersistentClient(
            path=self.config.chroma_path,
            settings=ChromaSettings(anonymized_telemetry=False),
        )
        self.collection = self.chroma.get_or_create_collection(
            name=self.config.collection_name,
            embedding_function=None,
            metadata={
                "hnsw:space": "cosine",
                "embedding_model": self.config.embedding_model,
            },
        )
        self.vector_store = ChromaVectorStore(chroma_collection=self.collection)
        stored_model = (self.collection.metadata or {}).get("embedding_model")
        if self.collection.count() and stored_model != self.config.embedding_model:
            raise RuntimeError(
                f"Collection uses embedding model {stored_model!r}, configured model is {self.config.embedding_model!r}"
            )
        self.embedding = embedding
        if self.embedding is None and self.config.api_key:
            self.embedding = SiliconFlowEmbedding(
                api_key=self.config.api_key,
                api_base=self.config.api_base,
                model_name=self.config.embedding_model,
                embed_batch_size=32,
            )
        self.recover_incomplete_jobs()

    def _require_embedding(self) -> Any:
        if self.embedding is None:
            raise EmbeddingConfigurationError(
                "文献向量模型尚未配置，请检查所选模型及其服务连接。"
            )
        return self.embedding

    @staticmethod
    def _load_chunks(path: Path) -> list[dict[str, Any]]:
        chunks = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if not chunks:
            raise ValueError(f"No chunks found in {path}")
        required = {
            "chunk_id",
            "document_id",
            "normalized_text",
            "raw_text",
            "source_sha256",
            "chunking_version",
        }
        for chunk in chunks:
            missing = required - set(chunk)
            if missing:
                raise ValueError(
                    f"Chunk {chunk.get('chunk_id')} is missing {sorted(missing)}"
                )
        document_ids = {chunk["document_id"] for chunk in chunks}
        if len(document_ids) != 1:
            raise ValueError("A chunks file must contain exactly one document")
        return chunks

    def _fingerprint(self, chunks: list[dict[str, Any]]) -> str:
        digest = hashlib.sha256()
        first = chunks[0]
        for value in (
            first["source_sha256"],
            first["chunking_version"],
            self.config.embedding_model,
            "safe-normalization-v1",
        ):
            digest.update(str(value).encode("utf-8"))
            digest.update(b"\0")
        for chunk in chunks:
            digest.update(chunk["chunk_id"].encode("utf-8"))
            digest.update(b"\0")
            digest.update(chunk["normalized_text"].encode("utf-8"))
            digest.update(b"\0")
        return digest.hexdigest()

    def _vector_count(self, document_id: str, fingerprint: str | None = None) -> int:
        where: dict[str, Any] = {"document_id": document_id}
        if fingerprint:
            where = {
                "$and": [
                    {"document_id": document_id},
                    {"ingestion_fingerprint": fingerprint},
                ]
            }
        result = self.collection.get(where=where, include=["metadatas"])
        return len(result["ids"])

    def recover_incomplete_jobs(self) -> None:
        for job in self.metadata.incomplete_jobs():
            existing = self.metadata.get_document(job["document_id"])
            if (
                job["status"] == "staging"
                and existing
                and existing["status"] == "ready"
                and existing["ingestion_fingerprint"] != job["ingestion_fingerprint"]
                and self._vector_count(
                    job["document_id"], existing["ingestion_fingerprint"]
                )
                == existing["chunk_count"]
            ):
                self.metadata.finish_job(
                    job["job_id"], "failed", "Interrupted before replacing ready index"
                )
                continue
            self.collection.delete(where={"document_id": job["document_id"]})
            if job["status"] == "deleting":
                self.metadata.delete_document(job["document_id"])
                self.metadata.finish_job(job["job_id"], "complete")
            else:
                self.metadata.mark_document_failed(
                    job["document_id"], "Recovered incomplete ingestion"
                )
                self.metadata.finish_job(
                    job["job_id"], "failed", "Recovered incomplete ingestion"
                )

    def ingest_prechunked(
        self, chunks_path: Path, *, progress: Callable[[str], None] | None = None
    ) -> dict[str, Any]:
        chunks = self._load_chunks(chunks_path.resolve())
        first = chunks[0]

        def read_extras(name: str) -> list[dict[str, Any]]:
            path = chunks_path.parent / name
            return (
                [
                    json.loads(line)
                    for line in path.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
                if path.exists()
                else []
            )

        tables, images = read_extras("tables.jsonl"), read_extras("images.jsonl")
        document_id = first["document_id"]
        fingerprint = self._fingerprint(chunks)
        existing = self.metadata.get_document(document_id)
        if (
            existing
            and existing["status"] == "ready"
            and existing["ingestion_fingerprint"] == fingerprint
            and existing["chunk_count"] == len(chunks)
            and self._vector_count(document_id, fingerprint) == len(chunks)
        ):
            return {
                "status": "unchanged",
                "document_id": document_id,
                "chunk_count": len(chunks),
                "table_count": len(self.metadata.list_tables(document_id)),
                "image_count": len(self.metadata.list_images(document_id)),
            }

        nodes = chunks_to_nodes(chunks, self.config.embedding_model)
        embedder = self._require_embedding()
        job_id = f"ingest_{uuid.uuid4().hex}"
        self.metadata.begin_job(job_id, document_id, fingerprint)
        try:
            if progress:
                progress(f"正在向量化：{len(nodes)} 个 Chunk")
            vectors = embedder.get_text_embedding_batch(
                [node.text for node in nodes], show_progress=False
            )
            if len(vectors) != len(nodes):
                raise RuntimeError("Embedding count does not match node count")
            if progress:
                progress("正在写入 Chroma 与 SQLite")
            self.collection.delete(where={"document_id": document_id})
            for start in range(0, len(nodes), 100):
                batch_nodes = nodes[start : start + 100]
                batch_vectors = vectors[start : start + 100]
                metadatas = []
                for node in batch_nodes:
                    metadata = dict(node.metadata)
                    metadata["ingestion_fingerprint"] = fingerprint
                    metadatas.append(metadata)
                self.collection.upsert(
                    ids=[node.node_id for node in batch_nodes],
                    embeddings=batch_vectors,
                    documents=[node.text for node in batch_nodes],
                    metadatas=metadatas,
                )
            if self._vector_count(document_id, fingerprint) != len(chunks):
                raise RuntimeError("Chroma record count mismatch after upsert")
            document = {
                "document_id": document_id,
                "document_name": first["document_name"],
                "source_path": first["source_path"],
                "source_sha256": first["source_sha256"],
                "chunking_version": first["chunking_version"],
                "normalization_version": "safe-normalization-v1",
                "embedding_model": self.config.embedding_model,
                "ingestion_fingerprint": fingerprint,
            }
            self.metadata.replace_document(document, chunks, tables, images)
            self.metadata.finish_job(job_id, "complete")
            return {
                "status": "indexed",
                "document_id": document_id,
                "chunk_count": len(chunks),
                "table_count": len(tables),
                "image_count": len(images),
                "fingerprint": fingerprint,
            }
        except Exception as exc:
            if (
                existing is None
                or existing["status"] != "ready"
                or self._vector_count(document_id, existing["ingestion_fingerprint"])
                != existing["chunk_count"]
            ):
                self.collection.delete(where={"document_id": document_id})
                self.metadata.mark_document_failed(document_id, str(exc))
            self.metadata.finish_job(job_id, "failed", str(exc))
            raise

    def ingest_document(
        self, pdf_path: Path, *, progress: Callable[[str], None] | None = None
    ) -> dict[str, Any]:
        pdf_path = pdf_path.resolve()
        if not pdf_path.is_file():
            raise FileNotFoundError(pdf_path)
        document_id = stable_document_id(file_sha256(pdf_path))
        existing = self.metadata.get_document(document_id)
        if (
            existing
            and existing["status"] == "ready"
            and self._vector_count(document_id, existing["ingestion_fingerprint"])
            == existing["chunk_count"]
        ):
            return {
                "status": "unchanged",
                "document_id": document_id,
                "chunk_count": existing["chunk_count"],
                "table_count": len(self.metadata.list_tables(document_id)),
                "image_count": len(self.metadata.list_images(document_id)),
            }
        output_dir = self.config.processed_dir / document_id
        if progress:
            progress("正在解析 PDF、识别表格和图片并切分正文")
        run_pipeline(
            pdf_path, output_dir, max_tokens=500, enable_ocr=True, num_threads=8
        )
        if progress:
            progress("解析与切分完成")
        return self.ingest_prechunked(output_dir / "chunks.jsonl", progress=progress)

    @staticmethod
    def _content_role(chunk: dict[str, Any]) -> str:
        element_types = {
            fragment.get("element_type")
            for fragment in chunk.get("source_fragments", [])
        }
        if element_types and element_types <= {"footnote"}:
            return "footnote"
        if element_types and element_types <= {
            "section_header",
            "page_header",
            "page_footer",
        }:
            return "structural"
        return "body"

    def _media_ids(self, chunk: dict[str, Any]) -> dict[str, str]:
        text = chunk["normalized_text"]
        for table in self.metadata.list_tables(chunk["document_id"]):
            if table.get("chunk_id") == chunk["chunk_id"] or (
                table.get("caption") and table["caption"] in text
            ):
                return {"table_id": table["table_id"]}
        for image in self.metadata.list_images(chunk["document_id"]):
            if image.get("chunk_id") == chunk["chunk_id"] or (
                image.get("caption") and image["caption"] in text
            ):
                return {"image_id": image["image_id"]}
        return {}

    def search_mentions(
        self, term: str, top_k: int = 5, document_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Find literal mentions in indexed text; zero matches must remain zero."""
        term = term.strip()
        if not term or top_k < 1:
            raise ValueError("term must be non-empty and top_k must be positive")
        sql = (
            "SELECT c.chunk_id FROM chunks c JOIN documents d USING(document_id) "
            "WHERE d.status='ready' AND instr(lower(c.normalized_text),lower(?))>0"
        )
        params: list[Any] = [term]
        if document_id:
            sql += " AND c.document_id=?"
            params.append(document_id)
        with self.metadata.connect() as conn:
            ids = [row[0] for row in conn.execute(sql, params).fetchall()]
        candidates = [self.metadata.get_chunk(chunk_id) for chunk_id in ids]
        ranked = sorted(
            (chunk for chunk in candidates if chunk is not None),
            key=lambda chunk: (
                {"body": 0, "structural": 1, "footnote": 2}[self._content_role(chunk)],
                -chunk["normalized_text"].casefold().count(term.casefold()),
                -chunk["token_count"],
                chunk["chunk_id"],
            ),
        )
        return [
            {
                "chunk_id": chunk["chunk_id"],
                "document_id": chunk["document_id"],
                "document_name": chunk["document_name"],
                "text": chunk.get("embedding_text") or chunk["normalized_text"],
                "pages": chunk["pages"],
                "page_start": chunk["page_start"],
                "page_end": chunk["page_end"],
                "score": float(
                    chunk["normalized_text"].casefold().count(term.casefold())
                ),
                "score_semantics": "literal_mention_count_higher_is_better",
                "source_path": chunk["source_path"],
                "content_role": self._content_role(chunk),
                "ranking_policy": "body_first_then_mention_count",
                "retrieval_method": "exact_phrase",
                **self._media_ids(chunk),
            }
            for chunk in ranked[:top_k]
        ]

    def search(
        self, query: str, top_k: int = 5, document_id: str | None = None
    ) -> list[dict[str, Any]]:
        if not query.strip() or top_k < 1:
            raise ValueError("query must be non-empty and top_k must be positive")
        vector = self._require_embedding().get_query_embedding(query)
        kwargs: dict[str, Any] = {
            "query_embeddings": [vector],
            "n_results": max(top_k * 8, 30),
            "include": ["metadatas", "documents", "distances"],
        }
        if document_id:
            kwargs["where"] = {"document_id": document_id}
        result = self.collection.query(**kwargs)
        rows: list[dict[str, Any]] = []
        distances = result["distances"]
        if distances is None:
            raise RuntimeError("Vector query did not return requested distances")
        for chunk_id, distance in zip(result["ids"][0], distances[0]):
            chunk = self.metadata.get_chunk(chunk_id)
            if chunk is None:
                continue
            content_role = self._content_role(chunk)
            rows.append(
                {
                    "chunk_id": chunk_id,
                    "document_id": chunk["document_id"],
                    "document_name": chunk["document_name"],
                    "text": chunk.get("embedding_text") or chunk["normalized_text"],
                    "pages": chunk["pages"],
                    "page_start": chunk["page_start"],
                    "page_end": chunk["page_end"],
                    "score": float(distance),
                    "score_semantics": "cosine_distance_lower_is_better",
                    "source_path": chunk["source_path"],
                    "content_role": content_role,
                    **self._media_ids(chunk),
                }
            )
        reference_intent = bool(
            re.search(r"脚注|注释|参考文献|文献表|书目|引文出处|引文来源|引用", query)
        )
        rows = [row for row in rows if row["score"] <= self.config.max_cosine_distance]
        if not reference_intent:
            rows.sort(
                key=lambda row: (
                    {"body": 0, "structural": 1, "footnote": 2}[row["content_role"]],
                    row["score"],
                )
            )
        policy = (
            "vector_distance" if reference_intent else "body_first_then_vector_distance"
        )
        return [
            row
            | {
                "ranking_policy": policy,
                "distance_cutoff": self.config.max_cosine_distance,
            }
            for row in rows[:top_k]
        ]

    def get_chunk(self, chunk_id: str) -> dict[str, Any] | None:
        return self.metadata.get_chunk(chunk_id)

    def get_neighbors(
        self, chunk_id: str, before: int = 1, after: int = 1
    ) -> list[dict[str, Any]]:
        if before < 0 or after < 0:
            raise ValueError("before and after must be non-negative")
        return self.metadata.neighbors(chunk_id, before, after)

    def get_document_chunks(self, document_id: str) -> list[dict[str, Any]]:
        return self.metadata.get_document_chunks(document_id)

    def list_documents(self) -> list[dict[str, Any]]:
        return self.metadata.list_documents()

    def list_tables(self, document_id: str) -> list[dict[str, Any]]:
        return self.metadata.list_tables(document_id)

    def get_table(self, table_id: str) -> dict[str, Any] | None:
        return self.metadata.get_table(table_id)

    def list_images(self, document_id: str) -> list[dict[str, Any]]:
        return self.metadata.list_images(document_id)

    def get_image(self, image_id: str) -> dict[str, Any] | None:
        return self.metadata.get_image(image_id)

    def delete_document(self, document_id: str) -> dict[str, Any]:
        existing = self.metadata.get_document(document_id)
        if existing is None:
            return {"status": "not_found", "document_id": document_id}
        job_id = f"delete_{uuid.uuid4().hex}"
        self.metadata.begin_job(
            job_id, document_id, existing["ingestion_fingerprint"], status="deleting"
        )
        self.collection.delete(where={"document_id": document_id})
        self.metadata.delete_document(document_id)
        self.metadata.finish_job(job_id, "complete")
        return {
            "status": "deleted",
            "document_id": document_id,
            "source_file_preserved": Path(existing["source_path"]).exists(),
        }
