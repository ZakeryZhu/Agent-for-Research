"""Expose existing authorized, published literature without starting an agent."""

from typing import TYPE_CHECKING
import re

from .channels import catalogue_id
from .client_history import record
from .client_results import inline_result
from .scopes import ScopedRAG
from .tool_contracts import CITATION_TOOLS, PUBLIC_PAPER, validate_arguments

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


def _same_attachment(original, live, *, metadata_only):
    """Accept completion of the initial file digest for a metadata-only lookup.

    This exception never grants access to PDF text and never replaces a known hash.
    """
    if not original or original["source_id"] != live["source_id"]:
        return False
    if original.get("sha256") == live.get("sha256"):
        return True
    if (
        not metadata_only
        or original.get("sha256") is not None
        or not live.get("sha256")
    ):
        return False
    keys = ("library_id", "attachment_key", "path", "revision", "size", "mtime")
    return all(
        original.get(k) is not None and original[k] == live.get(k) for k in keys
    ) and original.get("metadata") == live.get("metadata")


class ResearchTools:
    def __init__(self, runtime: "ProfileRuntime", task_id: str | None = None):
        self.runtime = runtime
        self.task_id = task_id

    def call(self, name: str, arguments: dict) -> dict:
        value = self._call(name, arguments)
        if self.task_id:
            # The read receipts must cover only what actually reached the client.
            if name not in {"agy_read_paper", PUBLIC_PAPER.name}:
                value = inline_result(name, value, arguments.get("offset", 0))
            chunks = (
                [value]
                if "chunk_id" in value
                else value.get("chunks", value.get("fulltext_hits", []))
            )
            for chunk in chunks:
                if chunk.get("text"):
                    record(self.runtime.store, self.task_id, chunk)
            self.runtime.store.record_event(
                self.task_id,
                "客户端",
                "客户端工具",
                {"tool": name, "chunks": len(chunks)},
            )
        return value

    def _call(self, name: str, arguments: dict) -> dict:
        args = validate_arguments(name, arguments)
        rt = self.runtime
        # Refresh authorization and publication state for every invocation.
        scope = None
        turn = None
        if self.task_id:
            if not re.fullmatch(r"research_[0-9a-f]{16}", self.task_id):
                raise ValueError("invalid_client_task")
            task = rt.store.get_task(self.task_id)
            scope = rt.registry.task_scope(self.task_id)
            with rt.chat.lock:
                turn = rt.chat.jobs.get(self.task_id)
            if (
                not task
                or task["status"] != "running"
                or not scope
                or not turn
                or turn.cancelled.is_set()
            ):
                raise ValueError("client_task_not_active")
        if name == PUBLIC_PAPER.name:
            reading = getattr(turn, "public_reading", None)
            if not reading or not scope or not self.task_id:
                raise ValueError("public_paper_task_required")
            return reading.call(**args)
        if name == "agy_read_paper":
            guided = getattr(turn, "agy_reading", None)
            if not guided or not scope or not self.task_id:
                raise ValueError("antigravity_reading_task_required")
            return guided.call(args)
        citation = name in CITATION_TOOLS
        handler = getattr(turn, "client_citations", None)
        if citation:
            if not handler or not self.task_id or not scope:
                raise ValueError("citation_task_required")
            snapshot = rt.registry.snapshot(scope["selection"], allow_online_only=True)
        else:
            snapshot = rt.registry.snapshot(
                scope["selection"] if scope else {"mode": "all"}
            )
        rows = [
            row
            for row in snapshot["attachments"]
            if rt.registry.visible(row, snapshot["selection"])
        ]
        if scope:
            allowed = {r["source_id"]: r for r in scope["attachments"]}
            rows = [
                r
                for r in rows
                if _same_attachment(
                    allowed.get(r["source_id"]), r, metadata_only=citation
                )
            ]
        if citation:
            assert scope is not None and handler is not None
            if len(rows) != len(scope["attachments"]):
                raise ValueError("citation_selection_changed")
            return handler.call(name, args, rows)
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
        if self.task_id:
            rt.registry.extend_scope(self.task_id, snapshot)
        coverage = snapshot["coverage"]
        if scope:
            coverage = {
                "paused": coverage["paused"],
                "queues": coverage["queues"],
                "total": len(rows),
                **{
                    key: sum(bool(r.get(key)) for r in rows)
                    for key in (
                        "metadata_ready",
                        "text_ready",
                        "lexical_ready",
                        "vector_ready",
                    )
                },
                "pending": sum(
                    r["status"]
                    in {
                        "queued",
                        "indexing",
                        "lexing",
                        "parsed",
                        "lexical_ready",
                        "vectorizing",
                        "waiting_config",
                    }
                    for r in rows
                ),
                "failed": sum(r["status"].endswith("failed") for r in rows),
                "unavailable": sum(r["status"] == "unavailable" for r in rows),
            }
            coverage.update(
                ready=coverage["vector_ready"],
                text_pending=len(rows) - coverage["text_ready"],
                vector_pending=len(rows) - coverage["vector_ready"],
            )
            snapshot["coverage"] = coverage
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
            if "chunk_id" in args:
                # Resolve only against this task's current readable sources.
                # A chunk ID is opaque and must never be parsed as a document ID.
                chunk = ScopedRAG(
                    rt.base_rag(), snapshot, registry=rt.registry
                ).get_chunk(args["chunk_id"])
                if not chunk:
                    raise ValueError("chunk_not_found_or_not_authorized")
                document_id = chunk["document_id"]
                rows = [r for r in rows if catalogue_id(r) == document_id]
                if not rows:
                    raise ValueError("chunk_not_found_or_not_authorized")
            fields = (
                "title",
                "authors",
                "year",
                "url",
                "publicationTitle",
                "venue",
                "publisher",
                "volume",
                "issue",
                "pages",
                "itemType",
            )

            def citation_metadata(meta: dict) -> dict:
                result = {k: meta[k] for k in fields if meta.get(k)}
                # Zotero syncs DOI, while the public tool returns doi.
                for key in ("DOI", "doi"):
                    value = meta.get(key)
                    if isinstance(value, str) and value.strip():
                        # Chat compaction keeps fields in order until space runs out.
                        return {"doi": value.strip(), **result}
                return result

            return {
                "document_id": document_id,
                "records": [
                    {
                        "source": source_info(r),
                        "metadata": citation_metadata(r["metadata"]),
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
                    for r in meta[args["offset"] :]
                    if r["document_id"] in by_id
                ],
                "fulltext_hits": [
                    evidence(r) | {"score": r["score"]} for r in body[args["offset"] :]
                ],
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
