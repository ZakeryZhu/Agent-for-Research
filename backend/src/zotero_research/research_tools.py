"""Expose existing authorized, published literature without starting an agent."""

from typing import TYPE_CHECKING

from .channels import catalogue_id
from .scopes import ScopedRAG
from .tool_contracts import validate_arguments

if TYPE_CHECKING:
    from .runtime import ProfileRuntime


def source_info(row: dict) -> dict:
    meta = row["metadata"]
    return {
        "source_id": row["source_id"],
        "document_id": catalogue_id(row),
        "library_id": row["library_id"],
        "item_key": row["item_key"],
        "attachment_key": row["attachment_key"],
        "title": str(meta.get("title") or row["attachment_key"])[:1000],
        "authors": meta.get("authors", []),
        "year": meta.get("year", ""),
        "status": row["status"],
        "text_ready": row.get("text_ready", False),
        "lexical_ready": row.get("lexical_ready", False),
    }


def evidence(row: dict, offset: int = 0, max_chars: int = 6000) -> dict:
    text = row["normalized_text"]
    end = min(len(text), offset + max_chars)
    return {
        "chunk_id": row["chunk_id"],
        "document_id": row["document_id"],
        "pages": row["pages"],
        "physical_pages_one_based": True,
        "text": text[offset:end],
        "offset": offset,
        "next_offset": end if end < len(text) else None,
        "total_chars": len(text),
        "evidence_type": "cached_fulltext",
    }


class ResearchTools:
    def __init__(self, runtime: "ProfileRuntime"):
        self.runtime = runtime

    def call(self, name: str, arguments: dict) -> dict:
        args = validate_arguments(name, arguments)
        rt = self.runtime
        # Refresh authorization and publication state for every invocation.
        snapshot = rt.registry.snapshot({"mode": "all"})
        rows = [
            row
            for row in snapshot["attachments"]
            if rt.registry.visible(row, snapshot["selection"])
        ]
        document_id = args.get("document_id")
        if document_id:
            rows = [row for row in rows if catalogue_id(row) == document_id]
            if not rows:
                raise ValueError("document_not_found_or_not_authorized")
        source_ids = {row["source_id"] for row in rows}
        snapshot["attachments"] = rows
        snapshot["sources"] = [
            r for r in snapshot["sources"] if r["source_id"] in source_ids
        ]
        coverage = snapshot["coverage"]
        if name == "library_status":
            return {"coverage": coverage, "model_calls": False, "read_only": True}
        if name == "library_list":
            start, limit = args["offset"], args["limit"]
            return {
                "documents": [source_info(r) for r in rows[start : start + limit]],
                "total": len(rows),
                "next_offset": start + limit if start + limit < len(rows) else None,
                "coverage": coverage,
            }
        if name == "citation_get":
            fields = (
                "title",
                "authors",
                "year",
                "doi",
                "url",
                "publicationTitle",
                "venue",
                "publisher",
                "volume",
                "issue",
                "pages",
                "itemType",
            )
            return {
                "document_id": document_id,
                "records": [
                    {
                        "source": source_info(r),
                        "metadata": {
                            k: r["metadata"][k] for k in fields if r["metadata"].get(k)
                        },
                    }
                    for r in rows
                ],
                "provenance": "zotero_metadata",
                "independently_verified": False,
            }
        # No quick reader, embedding, research service or model provider is used.
        rag = ScopedRAG(rt.base_rag(), snapshot, registry=rt.registry)
        rag.embedding = None
        if name == "library_search":
            search = rag.lexical_search()
            meta = (
                search.metadata_search(args["query"], args["limit"])
                if args["mode"] != "fulltext"
                else []
            )
            body = (
                search.search(args["query"], args["limit"], document_id)
                if args["mode"] != "metadata"
                else []
            )
            by_id = {catalogue_id(r): r for r in rows}
            return {
                "metadata_candidates": [
                    source_info(by_id[r["document_id"]])
                    | {"score": r["score"], "evidence_type": "metadata_only"}
                    for r in meta
                    if r["document_id"] in by_id
                ],
                "fulltext_hits": [evidence(r) | {"score": r["score"]} for r in body],
                "coverage": coverage,
                "method": "local_keyword_search",
                "notice": "Search covers published local indexes. An empty result does not establish absence in unprocessed PDFs.",
            }
        if name == "document_read":
            chunks = rag.get_document_chunks(document_id)
            start, limit = args["offset"], args["limit"]
            return {
                "document_id": document_id,
                "sources": [source_info(r) for r in rows],
                "chunks": [evidence(r) for r in chunks[start : start + limit]],
                "total_chunks": len(chunks),
                "next_offset": start + limit if start + limit < len(chunks) else None,
                "read_coverage": rag.read_coverage(document_id),
                "read_note": rag.document_read_note(document_id),
                "notice": "Only cached text is returned. Unprocessed pages and OCR gaps may remain.",
            }
        row = rag.get_chunk(args["chunk_id"])
        if row is None:
            raise ValueError("chunk_not_found_or_not_authorized")
        return evidence(row, args["offset"], args["max_chars"])
