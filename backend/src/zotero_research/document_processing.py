"""Page-aware text publication, independent of optional OCR services.

Every published edition is immutable. Native text, enhancement checkpoints and
search/vector pointers are deliberately separate so a slow OCR request cannot
hold the basic indexing queue or hide already readable evidence.
"""

import hashlib
import json
import os
import re
from pathlib import Path
from contextlib import closing
from pypdfium2 import PdfiumError

from rag_chunking.chunker import ParagraphFirstChunker
from rag_chunking.docling_parser import stable_document_id
from rag_chunking.models import ParsedElement
from rag_chunking.normalization import NativePdfTextIndex, SafeTextNormalizer
from .pdf_pages import quick_page_texts, classify
from .paths import atomic_json

REVISION = "native-first-pages-v1"
NATIVE_TEXT_REVISION = 2


def table_candidate(text):
    lines = [s.strip() for s in text.splitlines() if s.strip()]
    # A cheap screening hint, never a claim that table structure was read.
    grid = sum(len(re.split(r"\t+| {2,}", line)) >= 3 for line in lines)
    numeric = sum(bool(re.fullmatch(r"[−+\-\d.,%*()\s]+", line)) for line in lines)
    return grid >= 3 or (
        numeric >= 6
        and bool(re.search(r"\bTable\s*\d|表\s*[一二三四五六七八九十\d]", text, re.I))
    )


def table_layout_pages(path, candidates, cancelled):
    """Screen native drawing/text positions without loading a layout model."""
    import pypdfium2 as pdfium
    from .pdfium_lock import pypdfium2_lock
    from .pdf_job import PdfPaused

    found = []
    with pypdfium2_lock, pdfium.PdfDocument(path) as reader:
        for number in candidates:
            if cancelled():
                raise PdfPaused()
            with closing(reader[number - 1]) as page:
                horizontal = []
                vertical = []
                lines = []
                for i, obj in enumerate(page.get_objects()):
                    if i >= 10000:
                        break
                    x0, y0, x1, y1 = obj.get_bounds()
                    width = x1 - x0
                    height = y1 - y0
                    if getattr(obj, "type") == pdfium.raw.FPDF_PAGEOBJ_PATH:
                        if width > 60 and height <= 3:
                            horizontal.append((x0, y0, x1, y1))
                        if height > 15 and width <= 3:
                            vertical.append((x0, y0, x1, y1))
                    elif (
                        getattr(obj, "type") == pdfium.raw.FPDF_PAGEOBJ_TEXT
                        and height > 2
                    ):
                        cy = (y0 + y1) / 2
                        row = next((r for y, r in lines if abs(y - cy) < 4), None)
                        if row is None:
                            row = []
                            lines.append((cy, row))
                        row.append((x0, x1))
                ruled = (
                    any(
                        sum(
                            v[1] <= h[1] <= v[3] and h[0] <= v[0] <= h[2]
                            for v in vertical
                        )
                        >= 2
                        for h in horizontal
                    )
                    and len(horizontal) >= 3
                )
                starts = {}
                for _, row in lines:
                    cells = []
                    for left, right in sorted(row):
                        if cells and left - cells[-1][1] < 12:
                            cells[-1][1] = max(cells[-1][1], right)
                        else:
                            cells.append([left, right])
                    if len(cells) >= 3:
                        for left, _ in cells:
                            column = next(
                                (x for x in starts if abs(x - left) < 6), left
                            )
                            starts[column] = starts.get(column, 0) + 1
                aligned = sum(count >= 3 for count in starts.values()) >= 3
                if ruled or aligned:
                    found.append(number)
    return found


def native_pages(path, plan, cancelled=lambda: False):
    from .pdf_job import PdfPaused

    result = {}
    pending = []
    by_number = {r["page"]: r for r in plan}
    for number, paragraphs, status in quick_page_texts(path, plan):
        if cancelled():
            raise PdfPaused()
        row = by_number[number]
        text = "\n\n".join(paragraphs)
        # Index legible prose, not a scanned page's lone number or broken glyphs.
        letters = sum(c.isalpha() for c in text)
        partial = status.startswith("partial_")
        good = letters >= 16 and classify(text, False, True) != "damaged"
        needs = (
            row["kind"] in ("damaged", "regions")
            or partial
            or table_candidate(text)
            or (not good and row["kind"] != "blank")
        )
        if needs:
            pending.append(number)
        result[str(number)] = {
            "elements": [
                {"element_type": "text", "family": "body", "text": p}
                for p in paragraphs
                if p.strip()
            ]
            if good
            else [],
            "tables": [],
            "images": [],
            "native_usable": good,
            "partial_text": partial and good,
            "native_text_revision": NATIVE_TEXT_REVISION,
        }
    candidates = [
        int(n)
        for n, p in result.items()
        if p["native_usable"] and int(n) not in pending
    ]
    try:
        pending.extend(
            table_layout_pages(path, candidates, cancelled) if candidates else []
        )
    except (OSError, ValueError, PdfiumError):
        # A drawing layer may be damaged while its extracted prose is readable.
        # Preserve that prose and leave structural inspection to the optional queue.
        pending.extend(candidates)
    return result, sorted(set(pending))


def cache_root(directory, digest):
    result = (Path(directory) / "pages" / "v1" / digest).resolve()
    # Windows installations can be inside long user-selected paths. Cache files
    # and atomic-write siblings must not require a system-wide long-path setting.
    value = str(result)
    if os.name == "nt" and not value.startswith("\\\\?\\"):
        value = (
            "\\\\?\\UNC\\" + value[2:]
            if value.startswith("\\\\")
            else "\\\\?\\" + value
        )
    return Path(value)


def save_native(directory, digest, page_data, pending):
    root = cache_root(directory, digest)
    root.mkdir(parents=True, exist_ok=True)
    atomic_json(root / "native.json", {"pages": page_data, "pending": pending})


def assemble(path, digest, page_data, pending, enhanced=None):
    enhanced = enhanced or {}
    elements, tables, images = [], [], []
    readable, structured, completed, issues, partial_pages = [], [], [], [], []

    def physical_pages(item, number):
        values = item.get("pages", [number])
        if (
            not isinstance(values, list)
            or number not in values
            or any(type(n) is not int or str(n) not in page_data for n in values)
        ):
            return [number]
        return sorted(set(values))

    for key in sorted(page_data, key=int):
        number = int(key)
        page = enhanced.get(key) or page_data[key]
        original = page_data[key].get("elements", [])
        partial = bool(page_data[key].get("partial_text")) and key not in enhanced
        original_size = sum(sum(c.isalpha() for c in e["text"]) for e in original)
        enhanced_size = sum(
            sum(c.isalpha() for c in e.get("text", ""))
            for e in page.get("elements", [])
        )
        if (
            key in enhanced
            and original_size >= 16
            and (page.get("warnings") or enhanced_size < original_size * 0.7)
        ):
            # A parser may return only a caption or table. Preserve the native
            # prose and attach only distinct structural supplements in that case.
            supplements = [
                e
                for e in page.get("elements", [])
                if e.get("family") in ("table", "picture")
                or (
                    page.get("warnings")
                    and e.get("text", "").strip()
                    not in {x["text"].strip() for x in original}
                )
            ]
            page = dict(page, elements=original + supplements)
            partial = bool(page_data[key].get("partial_text"))
        covered = any(
            str(c.get("page")) in enhanced
            and any(
                t.get("docling_ref") == c.get("ref") and number in t.get("pages", [])
                for t in enhanced[str(c["page"])].get("tables", [])
            )
            for c in page.get("covered_by_tables", [])
        )
        if page.get("elements") or covered:
            readable.append(number)
            if partial:
                partial_pages.append(number)
        issues.extend(dict(w, page=number) for w in page.get("warnings", []))
        if key in enhanced:
            if not page.get("warnings") and not partial:
                completed.append(number)
            if (
                (not page.get("warnings") and not partial)
                or page.get("tables")
                or covered
                or any(
                    image.get("status") == "saved" for image in page.get("images", [])
                )
            ):
                structured.append(number)
        for i, item in enumerate(page.get("elements", [])):
            text = item.get("text", "")
            if not isinstance(text, str) or not text.strip():
                continue
            ref = f"#/page/{number}/" + str(item.get("docling_ref") or i).lstrip("#/")
            pages = physical_pages(item, number)
            elements.append(
                ParsedElement(
                    f"p{number}_e{i}",
                    len(elements),
                    item.get("element_type", "text"),
                    item.get("family", "body"),
                    text,
                    raw_text=text,
                    pages=pages,
                    page_start=pages[0],
                    page_end=pages[-1],
                    bboxes=[dict(b, page_no=number) for b in item.get("bboxes", [])],
                    heading_path=item.get("heading_path", []),
                    docling_ref=ref,
                    quality_flags=[
                        {
                            "code": "partial_pdf_text",
                            "status": "unresolved",
                            "reason": "本页只提供可辨文字片段。异常字形处保留缺口，精确引文需核对原页。",
                        }
                    ]
                    if partial
                    else [],
                )
            )
        for kind, out in (("tables", tables), ("images", images)):
            for item in page.get(kind, []):
                out.append(
                    dict(
                        item,
                        pages=physical_pages(item, number),
                        bboxes=[
                            dict(b, page_no=number) for b in item.get("bboxes", [])
                        ],
                        docling_ref=f"#/page/{number}/"
                        + str(item.get("docling_ref", "")).lstrip("#/"),
                    )
                )
    info = {
        "quick_pages": readable,
        "page_count": len(page_data),
        "partial_pages": partial_pages,
        "processing_revision": REVISION,
        "native_text_revision": min(
            (p.get("native_text_revision", 1) for p in page_data.values()), default=1
        ),
        "structured_pages": structured,
        "pending_pages": sorted(set(pending) - set(completed)),
        "structural_parse": bool(structured) and set(pending) <= set(completed),
    }
    if issues:
        info["enhancement_issues"] = issues
    if not elements:
        return [], None, info, [], []
    signature = json.dumps(
        [e.to_dict() for e in elements], ensure_ascii=False, sort_keys=True
    )
    if enhanced:
        signature += json.dumps(
            {"structured_pages": structured, "issues": issues, "tables": tables},
            ensure_ascii=False,
            sort_keys=True,
        )
    doc = stable_document_id(
        hashlib.sha256((REVISION + digest + signature).encode()).hexdigest()
    )
    normalized = SafeTextNormalizer(NativePdfTextIndex({}, {}, [])).normalize_elements(
        elements
    )
    chunks = [
        c.to_dict()
        for c in ParagraphFirstChunker().chunk(
            normalized,
            document_id=doc,
            document_name=Path(path).name,
            source_path=str(path),
            source_sha256=digest,
        )
    ]
    for name, records in (("table", tables), ("image", images)):
        for n, item in enumerate(records):
            item.update(document_id=doc, **{name + "_id": f"{doc}_{name}_{n:04d}"})
            match = next(
                (
                    c
                    for c in chunks
                    if any(
                        f["docling_ref"] == item["docling_ref"]
                        for f in c["source_fragments"]
                    )
                ),
                None,
            )
            item["chunk_id"] = match["chunk_id"] if match else None
            if name == "table":
                item["markdown"] = item.get("markdown") or (
                    match["normalized_text"] if match else ""
                )
    return chunks, doc, info, tables, images
