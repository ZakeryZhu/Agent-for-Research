from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .config import RAGConfig


def _print(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="博士论文文献 RAG 命令行")
    parser.add_argument("--env-file", type=Path, default=None)
    sub = parser.add_subparsers(dest="command", required=True)

    ingest = sub.add_parser("ingest", help="解析并导入 PDF")
    ingest.add_argument("pdf", type=Path)
    pre = sub.add_parser("ingest-chunks", help="导入已经验证的 chunks.jsonl")
    pre.add_argument("chunks", type=Path)
    search = sub.add_parser("search", help="语义检索")
    search.add_argument("query")
    search.add_argument("--top-k", type=int, default=5)
    search.add_argument("--document-id")
    chunk = sub.add_parser("chunk", help="按 Chunk ID 查看完整记录")
    chunk.add_argument("chunk_id")
    neighbors = sub.add_parser("neighbors", help="查看前后文")
    neighbors.add_argument("chunk_id")
    neighbors.add_argument("--before", type=int, default=1)
    neighbors.add_argument("--after", type=int, default=1)
    document = sub.add_parser("document", help="查看文献全部 Chunk")
    document.add_argument("document_id")
    delete = sub.add_parser("delete", help="删除文献索引，不删除 PDF")
    delete.add_argument("document_id")
    sub.add_parser("list", help="列出知识库文献")
    sub.add_parser("status", help="查看本地配置与数据库状态（不显示密钥）")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        from .service import RAGService

        config = RAGConfig.from_env(args.env_file)
        service = RAGService(config)
        if args.command == "ingest":
            _print(service.ingest_document(args.pdf))
        elif args.command == "ingest-chunks":
            _print(service.ingest_prechunked(args.chunks))
        elif args.command == "search":
            _print(service.search(args.query, args.top_k, args.document_id))
        elif args.command == "chunk":
            _print(service.get_chunk(args.chunk_id))
        elif args.command == "neighbors":
            _print(service.get_neighbors(args.chunk_id, args.before, args.after))
        elif args.command == "document":
            _print(service.get_document_chunks(args.document_id))
        elif args.command == "delete":
            _print(service.delete_document(args.document_id))
        elif args.command == "list":
            _print(service.list_documents())
        elif args.command == "status":
            _print(
                {
                    "api_key_configured": bool(config.api_key),
                    "embedding_model": config.embedding_model,
                    "api_base": config.api_base,
                    "chroma_path": str(config.chroma_path),
                    "sqlite_path": str(config.sqlite_path),
                    "collection_count": service.collection.count(),
                    "documents": service.list_documents(),
                }
            )
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
