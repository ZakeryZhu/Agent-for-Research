"""Display verified PDF excerpts while retaining immutable historical evidence."""

import re

from rag_chunking.pdf_text import recover_excerpt, suspect_cjk_encoding, verified_pages


def partial_text_layout(chunk):
    """Locate undecodable span boundaries without changing stored source text."""
    text = chunk.get("normalized_text", "")
    gaps, cursor, previous = [], 0, None
    for fragment in chunk.get("source_fragments", []):
        value = fragment.get("normalized_text", "")
        if not value:
            continue
        start = text.find(value, cursor)
        if start < 0:
            return None
        partial = any(
            f.get("code") == "partial_pdf_text"
            for f in fragment.get("quality_flags", [])
        )
        if (
            previous
            and previous["partial"]
            and partial
            and previous["id"] != fragment.get("element_id")
            and previous["pages"] == fragment.get("pages")
            and previous["pages"]
            and start > cursor
            and not text[cursor:start].strip()
        ):
            gaps.append([cursor, start])
        cursor = start + len(value)
        previous = {
            "id": fragment.get("element_id"),
            "partial": partial,
            "pages": fragment.get("pages"),
        }
    return {"text": text, "gaps": gaps} if gaps else None


def enrich_reference(ref, scope):
    _recover_reference(ref, scope)
    layout = ref.get("zotero", {}).get("excerpt_layout")
    excerpt = ref.get("excerpt") or ""
    if not layout or not excerpt or layout["text"].count(excerpt) != 1:
        return
    start = layout["text"].index(excerpt)
    end = start + len(excerpt)
    gaps = [(a - start, b - start) for a, b in layout["gaps"] if start < a < b < end]
    if not gaps:
        return
    parts, cursor = [], 0
    for a, b in gaps:
        parts.append({"text": excerpt[cursor:a], "gap_before": bool(parts)})
        cursor = b
    parts.append({"text": excerpt[cursor:], "gap_before": True})
    ref["excerpt_parts"] = parts


def _recover_reference(ref, scope):
    if suspect_cjk_encoding(ref.get("excerpt") or ""):
        ref["excerpt_status"] = "unverified_encoding"
    origins = ref.get("zotero", {}).get("origins", [])
    origin = next(
        (o for o in origins if o.get("available") and not o.get("version_changed")),
        None,
    )
    if not origin:
        return
    source = next(
        (
            s
            for s in scope.get("sources", [])
            if s.get("source_id") == origin.get("source_id")
        ),
        None,
    )
    if not source:
        return
    decoded = verified_pages(source.get("path"), source.get("sha256"), ref.get("pages"))
    labels = [label for _, label in decoded]
    if labels:
        ref["printed_pages"] = labels
    original = ref.get("excerpt") or ""
    if suspect_cjk_encoding(original):
        corrected = recover_excerpt(original, "\n".join(text for text, _ in decoded))
        ref["excerpt_status"] = (
            "recovered_from_pdf" if corrected else "unverified_encoding"
        )
        if corrected:
            ref["excerpt"] = corrected
    # A verified footer may be first in PDF content-stream order. It is metadata,
    # not part of the paragraph; display it beside the physical file page instead.
    if len(labels) == 1 and labels[0]:
        ref["excerpt"] = re.sub(
            r"^\s*" + re.escape(labels[0]) + r"[ \t]*\r?\n",
            "",
            ref.get("excerpt", ""),
            count=1,
        )
