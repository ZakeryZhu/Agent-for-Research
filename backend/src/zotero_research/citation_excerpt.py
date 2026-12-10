"""Display verified PDF excerpts while retaining immutable historical evidence."""

import re

from rag_chunking.pdf_text import recover_excerpt, suspect_cjk_encoding, verified_pages


def enrich_reference(ref, scope):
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
    labels = [label for _, label in decoded if label]
    if labels and len(labels) == len(decoded):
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
    if len(labels) == 1:
        ref["excerpt"] = re.sub(
            r"^\s*" + re.escape(labels[0]) + r"[ \t]*\r?\n",
            "",
            ref.get("excerpt", ""),
            count=1,
        )
