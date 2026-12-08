from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from thesis_rag.config import RAGConfig
from thesis_rag.embedding import SiliconFlowEmbedding
from thesis_rag.service import RAGService, chunks_to_nodes


class KeywordEmbedding:
    model_name = "test/keyword"

    @staticmethod
    def _vector(text: str) -> list[float]:
        return [
            float(text.count("内因果")),
            float(text.count("陌生化")),
            float(text.count("通感") + 0.01),
            float(text.count("机器学习")),
        ]

    def get_text_embedding_batch(
        self, texts: list[str], show_progress: bool = False
    ) -> list[list[float]]:
        return [self._vector(text) for text in texts]

    def get_query_embedding(self, query: str) -> list[float]:
        return self._vector(query)


def config(tmp_path: Path) -> RAGConfig:
    data = tmp_path / "data"
    return RAGConfig(
        data_dir=data,
        chroma_path=data / "chroma",
        sqlite_path=data / "meta.sqlite3",
        processed_dir=data / "processed",
        collection_name="test_chunks",
        embedding_model="test/keyword",
        api_base="https://example.invalid/v1",
        api_key=None,
    )


def sample_chunks() -> list[dict[str, object]]:
    base = {
        "document_id": "doc_test",
        "document_name": "test.pdf",
        "source_path": "C:/test.pdf",
        "source_sha256": "a" * 64,
        "chunking_version": "paragraph-first-v1",
        "bboxes": [],
        "element_ids": [],
        "source_fragments": [],
        "anomalies": [],
        "quality_flags": [],
        "tokenizer": "test",
        "tokenizer_version": "1",
        "overlap_tokens": 0,
    }
    texts = [
        "内因果理论强调作品内部建立的因果关系。",
        "神实主义包含语言层面的陌生化。",
        "译者保留了通感修辞。",
    ]
    rows = []
    for index, text in enumerate(texts):
        rows.append(
            dict(
                base,
                chunk_id=f"doc_test_chunk_{index:04d}",
                chunk_index=index,
                content=text,
                raw_text=text,
                normalized_text=text,
                token_count=20,
                page_start=index + 1,
                page_end=index + 1,
                pages=[index + 1],
                prev_chunk_id=f"doc_test_chunk_{index - 1:04d}" if index else None,
                next_chunk_id=f"doc_test_chunk_{index + 1:04d}"
                if index + 1 < len(texts)
                else None,
                element_types=["text"],
                heading_path=[],
            )
        )
    return rows


def write_chunks(path: Path) -> None:
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in sample_chunks())
        + "\n",
        encoding="utf-8",
    )


def test_structured_table_and_image_metadata_survive_restart(tmp_path: Path) -> None:
    cfg = config(tmp_path)
    chunks_path = tmp_path / "chunks.jsonl"
    write_chunks(chunks_path)
    document_id = "doc_test"
    table = {
        "table_id": "doc_test_table_0001",
        "document_id": document_id,
        "chunk_id": "doc_test_chunk_0001",
        "caption": "统计表",
        "pages": [2],
        "markdown": "| 项目 | 值 |\n|甲|1|",
        "structure": {
            "num_rows": 2,
            "num_cols": 2,
            "table_cells": [{"text": "甲", "start_row_offset_idx": 1}],
        },
        "docling_ref": "#/tables/0",
        "raw_docling": {"self_ref": "#/tables/0"},
    }
    image_path = tmp_path / "chart.png"
    image_path.write_bytes(b"\x89PNG\r\n\x1a\n")
    picture = {
        "image_id": "doc_test_image_0001",
        "document_id": document_id,
        "chunk_id": "doc_test_chunk_0002",
        "caption": "统计图",
        "pages": [3],
        "bboxes": [{"l": 1}],
        "file_path": str(image_path),
        "docling_ref": "#/pictures/0",
        "status": "saved",
    }
    (tmp_path / "tables.jsonl").write_text(
        json.dumps(table, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (tmp_path / "images.jsonl").write_text(
        json.dumps(picture, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    service = RAGService(cfg, embedding=KeywordEmbedding())
    assert service.ingest_prechunked(chunks_path)["status"] == "indexed"
    restarted = RAGService(cfg, embedding=KeywordEmbedding())
    assert restarted.get_table(table["table_id"])["structure"]["num_rows"] == 2
    assert restarted.get_image(picture["image_id"])["pages"] == [3]
    assert restarted.ingest_prechunked(chunks_path)["status"] == "unchanged"


def test_embedding_failure_records_failed_job_and_retry_succeeds(
    tmp_path: Path,
) -> None:
    class FailingEmbedding(KeywordEmbedding):
        def get_text_embedding_batch(self, texts, show_progress=False):
            raise TimeoutError("simulated embedding timeout")

    path = tmp_path / "chunks.jsonl"
    write_chunks(path)
    cfg = config(tmp_path)
    service = RAGService(cfg, embedding=FailingEmbedding())
    with pytest.raises(TimeoutError):
        service.ingest_prechunked(path)
    assert service.collection.count() == 0
    assert service.list_documents() == []
    with service.metadata.connect() as conn:
        assert (
            conn.execute("SELECT status FROM ingestion_jobs").fetchone()[0] == "failed"
        )
    retry = RAGService(cfg, embedding=KeywordEmbedding())
    assert retry.ingest_prechunked(path)["status"] == "indexed"


def test_siliconflow_adapter_validates_real_response_shape() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers.get("Authorization")
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": 1, "embedding": [0.0, 1.0]},
                    {"index": 0, "embedding": [1.0, 0.0]},
                ]
            },
        )

    model = SiliconFlowEmbedding(
        api_key="secret-test-key",
        model_name="BAAI/bge-m3",
        api_base="https://api.siliconflow.cn/v1",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    assert model.get_text_embedding_batch(["甲", "乙"]) == [[1.0, 0.0], [0.0, 1.0]]
    assert seen["url"] == "https://api.siliconflow.cn/v1/embeddings"
    assert seen["authorization"] == "Bearer secret-test-key"
    assert model.dimension == 2


def test_chunks_become_llamaindex_nodes_without_resplitting() -> None:
    chunks = sample_chunks()
    nodes = chunks_to_nodes(chunks, "BAAI/bge-m3")
    assert [node.node_id for node in nodes] == [row["chunk_id"] for row in chunks]
    assert [node.text for node in nodes] == [row["normalized_text"] for row in chunks]
    assert all(node.metadata["document_id"] == "doc_test" for node in nodes)


def test_ingest_search_trace_neighbors_persistence_duplicate_and_delete(
    tmp_path: Path,
) -> None:
    chunks_path = tmp_path / "chunks.jsonl"
    write_chunks(chunks_path)
    cfg = config(tmp_path)
    service = RAGService(cfg, embedding=KeywordEmbedding())
    first = service.ingest_prechunked(chunks_path)
    assert first["status"] == "indexed"
    assert service.collection.count() == 3
    duplicate = service.ingest_prechunked(chunks_path)
    assert duplicate["status"] == "unchanged"
    assert service.collection.count() == 3

    results = service.search("什么是内因果？", top_k=1)
    assert results[0]["chunk_id"] == "doc_test_chunk_0000"
    assert results[0]["document_name"] == "test.pdf"
    assert results[0]["pages"] == [1]
    assert results[0]["score_semantics"] == "cosine_distance_lower_is_better"
    assert service.search("什么是机器学习？", top_k=5) == []
    assert service.search_mentions("机器学习") == []
    mentions = service.search_mentions("内因果")
    assert [row["chunk_id"] for row in mentions] == ["doc_test_chunk_0000"]
    assert mentions[0]["score_semantics"] == "literal_mention_count_higher_is_better"
    assert service.get_chunk(results[0]["chunk_id"])["source_path"] == "C:/test.pdf"
    assert [
        row["chunk_index"] for row in service.get_neighbors("doc_test_chunk_0001", 1, 1)
    ] == [0, 1, 2]
    assert len(service.get_document_chunks("doc_test")) == 3

    restarted = RAGService(cfg, embedding=KeywordEmbedding())
    assert restarted.collection.count() == 3
    assert restarted.search("内因果", 1)[0]["chunk_id"] == "doc_test_chunk_0000"
    deleted = restarted.delete_document("doc_test")
    assert deleted["status"] == "deleted"
    assert restarted.collection.count() == 0
    assert restarted.get_chunk("doc_test_chunk_0000") is None


def test_body_passage_precedes_footnote_unless_query_asks_for_citations(
    tmp_path: Path,
) -> None:
    rows = sample_chunks()[:2]
    rows[0]["normalized_text"] = rows[0]["raw_text"] = "内因果内因果"
    rows[0]["source_fragments"] = [{"element_type": "footnote"}]
    rows[1]["normalized_text"] = rows[1]["raw_text"] = "内因果陌生化"
    rows[1]["source_fragments"] = [{"element_type": "text"}]
    path = tmp_path / "chunks.jsonl"
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows), encoding="utf-8"
    )
    service = RAGService(config(tmp_path), embedding=KeywordEmbedding())
    service.ingest_prechunked(path)
    general = service.search("内因果", top_k=2)
    assert [row["content_role"] for row in general] == ["body", "footnote"]
    assert (
        general[0]["score"] > general[1]["score"]
    )  # Scores remain raw cosine distances.
    assert general[0]["ranking_policy"] == "body_first_then_vector_distance"
    citations = service.search("脚注引用内因果", top_k=2)
    assert [row["content_role"] for row in citations] == ["footnote", "body"]
    assert citations[0]["ranking_policy"] == "vector_distance"


def test_missing_key_never_falls_back_to_fake_vectors(tmp_path: Path) -> None:
    chunks_path = tmp_path / "chunks.jsonl"
    write_chunks(chunks_path)
    service = RAGService(config(tmp_path))
    with pytest.raises(RuntimeError, match="文献向量模型尚未配置"):
        service.ingest_prechunked(chunks_path)
    assert service.collection.count() == 0
    assert service.list_documents() == []
