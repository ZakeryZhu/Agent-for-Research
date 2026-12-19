"""Bound Zotero chat tool results before recording evidence or sending MCP text."""

import json

# Leave room for transport wrappers. Some clients replace long results with
# local file paths, even for a read-only tool. Count escaped UTF-8, not tokens.
INLINE_BYTES = 6144


def inline_json(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _fits(value: dict) -> bool:
    return len(inline_json(value).encode("utf-8")) <= INLINE_BYTES


def _short_source(row: dict) -> dict:
    return {
        "document_id": row["document_id"],
        "title": row["title"][:160],
        "metadata_truncated": True,
        **{
            k: row[k]
            for k in ("source_id", "text_ready", "evidence_type", "score")
            if k in row
        },
    }


def _fit_text(page: dict, chunk: dict) -> dict:
    """Shorten a single oversized passage, keeping exact character offsets."""
    text = chunk["text"]
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        chunk.update(text=text[:mid], next_offset=chunk["offset"] + mid)
        if _fits(page):
            lo = mid
        else:
            hi = mid - 1
    if not lo:
        raise ValueError("passage_metadata_too_large")
    chunk.update(text=text[:lo], next_offset=chunk["offset"] + lo)
    return page


def _compact_metadata(name: str, page: dict) -> None:
    if name == "document_read":
        # Repeated Zotero records and per-page arrays can dwarf a passage.
        page["source_count"] = len(page["sources"])
        page["sources"] = [_short_source(s) for s in page["sources"][:1]]
        coverage = page["read_coverage"]
        if coverage:
            for key, value in list(coverage.items()):
                if isinstance(value, list) and len(value) > 12:
                    coverage[key + "_count"] = len(value)
                    coverage[key] = value[:12]
                    coverage["lists_truncated"] = True
    elif name == "library_list":
        page["documents"] = [_short_source(page["documents"][0])]
    elif name == "library_search" and page["metadata_candidates"]:
        page["metadata_candidates"] = [_short_source(page["metadata_candidates"][0])]
    elif name == "citation_get":
        records = page["records"]
        page.update(record_count=len(records), metadata_truncated=True, records=[])
        for record in records:
            if not _fits(page | {"records": page["records"] + [record]}):
                if not page["records"]:
                    fields = {}
                    page["records"].append(
                        {"source": _short_source(record["source"]), "metadata": fields}
                    )
                    for key, field in record["metadata"].items():
                        fields[key] = field
                        if not _fits(page):
                            del fields[key]
                break
            page["records"].append(record)


def inline_result(name: str, value: dict, offset: int) -> dict:
    """Return whole rows when possible. Search pages advance both ranked lists."""
    if _fits(value):
        return value
    if name == "chunk_read":
        return _fit_text(value, value)
    fields = {
        "library_list": ("documents",),
        "document_read": ("chunks",),
        "library_search": ("metadata_candidates", "fulltext_hits"),
    }.get(name, ())
    count = max((len(value[k]) for k in fields), default=0)
    for size in range(count - 1, 0, -1):
        for key in fields:
            value[key] = value[key][:size]
        value["next_offset"] = offset + size
        if _fits(value):
            return value
    _compact_metadata(name, value)
    if _fits(value):
        return value
    chunks = value.get("chunks") or value.get("fulltext_hits")
    if chunks:
        return _fit_text(value, chunks[0])
    raise ValueError("tool_metadata_too_large")
