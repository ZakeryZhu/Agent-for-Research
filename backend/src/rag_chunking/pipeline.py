from __future__ import annotations

import json
import statistics
from collections import Counter
from importlib.metadata import version
from pathlib import Path
from typing import Any, Iterable

from .chunker import CHUNKING_VERSION, ParagraphFirstChunker
from .docling_parser import (
    DoclingPdfParser,
    coalesce_continuations,
    file_sha256,
    stable_document_id,
)
from .models import ParsedElement
from .normalization import NativePdfTextIndex, SafeTextNormalizer


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def _preview(chunks: list[Any]) -> str:
    lines = ["# Chunk preview", ""]
    for chunk in chunks:
        pages = (
            f"{chunk.page_start}-{chunk.page_end}"
            if chunk.page_start != chunk.page_end
            else str(chunk.page_start)
        )
        lines.extend(
            [
                f"## {chunk.chunk_id}",
                "",
                f"- tokens: {chunk.token_count}",
                f"- pages: {pages}",
                f"- prev: {chunk.prev_chunk_id}",
                f"- next: {chunk.next_chunk_id}",
                f"- types: {', '.join(chunk.element_types)}",
                f"- anomalies: {', '.join(chunk.anomalies) or 'none'}",
                f"- quality flags: {len(chunk.quality_flags)}",
                "",
                chunk.normalized_text,
                "",
            ]
        )
    return "\n".join(lines)


def _normalized_markdown(elements: list[ParsedElement]) -> str:
    blocks: list[str] = []
    for item in elements:
        if item.excluded_from_chunking or not item.normalized_text:
            continue
        text = item.normalized_text
        if item.element_type == "title":
            blocks.append(f"# {text}")
        elif item.element_type == "section_header":
            blocks.append(f"## {text}")
        elif item.element_type == "list_item":
            blocks.append(f"- {text}")
        else:
            blocks.append(text)
    return "\n\n".join(blocks) + "\n"


def _table_quality(raw_document: dict[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for index, table in enumerate(raw_document.get("tables", [])):
        captions = table.get("captions", [])
        cells = table.get("data", {}).get("table_cells", [])
        headers = [cell for cell in cells if cell.get("column_header")]
        leaf_text = [
            str(cell.get("text", "")).strip()
            for cell in headers
            if int(cell.get("row_span", 1)) == 1
        ]
        repeated_leaf = sorted(
            text for text, count in Counter(leaf_text).items() if text and count > 1
        )
        pages = sorted(
            {
                int(prov["page_no"])
                for prov in table.get("prov", [])
                if prov.get("page_no") is not None
            }
        )
        findings.append(
            {
                "code": "table_caption_link_ok"
                if len(captions) == 1
                else "table_caption_link_anomaly",
                "status": "ok" if len(captions) == 1 else "review",
                "table_ref": table.get("self_ref", f"#/tables/{index}"),
                "pages": pages,
                "caption_reference_count": len(captions),
                "reason": "表格应通常关联一个表题；这里只做提示，不自动修改"
                if len(captions) != 1
                else "表题关联数量正常",
            }
        )
        if repeated_leaf:
            findings.append(
                {
                    "code": "repeated_table_leaf_headers",
                    "status": "review",
                    "table_ref": table.get("self_ref", f"#/tables/{index}"),
                    "pages": pages,
                    "values": repeated_leaf,
                    "reason": "重复叶级表头可能来自多级表头结构，不能自动判错",
                }
            )
    return findings


def _media_records(
    parsed: dict[str, Any], document_id: str, output_dir: Path
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[ParsedElement]]:
    raw = parsed["raw"]
    ref_text = {
        row.get("self_ref"): row.get("text", "") for row in raw.get("texts", [])
    }
    table_records: list[dict[str, Any]] = []
    for number, table in enumerate(raw.get("tables", []), 1):
        ref = table.get("self_ref", f"#/tables/{number - 1}")
        captions = [
            ref_text.get(item.get("$ref"), "")
            for item in table.get("captions", [])
            if isinstance(item, dict)
        ]
        table_records.append(
            {
                "table_id": f"{document_id}_table_{number:04d}",
                "document_id": document_id,
                "docling_ref": ref,
                "caption": " ".join(filter(None, captions)),
                "pages": sorted(
                    {
                        int(p["page_no"])
                        for p in table.get("prov", [])
                        if p.get("page_no")
                    }
                ),
                "structure": table.get("data", {}),
                "raw_docling": table,
            }
        )
    image_records: list[dict[str, Any]] = []
    image_elements: list[ParsedElement] = []
    image_dir = output_dir / "images"
    for number, (item, _) in enumerate(
        (
            pair
            for pair in parsed["document"].iterate_items()
            if str(
                getattr(
                    getattr(pair[0], "label", ""),
                    "value",
                    getattr(pair[0], "label", ""),
                )
            ).lower()
            == "picture"
        ),
        1,
    ):
        image_id = f"{document_id}_image_{number:04d}"
        ref = str(getattr(item, "self_ref", ""))
        raw_picture = next(
            (row for row in raw.get("pictures", []) if row.get("self_ref") == ref), {}
        )
        captions = [
            ref_text.get(cap.get("$ref"), "")
            for cap in raw_picture.get("captions", [])
            if isinstance(cap, dict)
        ]
        caption = " ".join(filter(None, captions)).strip()
        prov = list(getattr(item, "prov", []) or [])
        pages = sorted(
            {int(p.page_no) for p in prov if getattr(p, "page_no", None) is not None}
        )
        bboxes = [
            p.bbox.model_dump(mode="json") | {"page_no": p.page_no}
            for p in prov
            if getattr(p, "bbox", None)
        ]
        image = item.get_image(parsed["document"])
        path = image_dir / f"{image_id}.png"
        if image is not None:
            image_dir.mkdir(parents=True, exist_ok=True)
            image.save(path, "PNG")
        image_records.append(
            {
                "image_id": image_id,
                "document_id": document_id,
                "docling_ref": ref,
                "caption": caption,
                "pages": pages,
                "bboxes": bboxes,
                "file_path": str(path) if image is not None else None,
                "status": "saved" if image is not None else "image_unavailable",
            }
        )
        text = f"图片 {image_id}。图注：{caption or '未识别'}。PDF 页码：{','.join(map(str, pages)) or '未知'}。"
        image_elements.append(
            ParsedElement(
                element_id=f"image_{number:05d}",
                element_index=100000 + number,
                element_type="picture",
                family="picture",
                text=text,
                raw_text=text,
                normalized_text=text,
                page_start=min(pages) if pages else None,
                page_end=max(pages) if pages else None,
                pages=pages,
                bboxes=bboxes,
                docling_ref=ref,
            )
        )
    return table_records, image_records, image_elements


def run_pipeline(
    pdf_path: Path,
    output_dir: Path,
    *,
    max_tokens: int = 500,
    enable_ocr: bool = True,
    num_threads: int = 8,
    parser=None,
    document_id=None,
    native_index=None,
) -> dict[str, Any]:
    pdf_path = pdf_path.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    sha256 = file_sha256(pdf_path)
    document_id = document_id or stable_document_id(sha256)
    parsed = (
        parser or DoclingPdfParser(num_threads=num_threads, enable_ocr=enable_ocr)
    ).parse(pdf_path)
    tables, images, image_elements = _media_records(parsed, document_id, output_dir)
    raw_physical_elements = parsed["elements"]
    native_index = native_index or NativePdfTextIndex.from_pdf(pdf_path)
    normalizer = SafeTextNormalizer(native_index)
    normalized_physical_elements = normalizer.normalize_elements(raw_physical_elements)
    coalesced_elements = coalesce_continuations(normalized_physical_elements)
    elements = coalesced_elements + image_elements

    chunker = ParagraphFirstChunker(max_tokens=max_tokens)
    chunks = chunker.chunk(
        elements,
        document_id=document_id,
        document_name=pdf_path.name,
        source_path=str(pdf_path),
        source_sha256=sha256,
    )
    for table in tables:
        matched = next(
            (
                chunk
                for chunk in chunks
                if table["docling_ref"]
                in [fragment.docling_ref for fragment in chunk.source_fragments]
            ),
            None,
        )
        table["chunk_id"] = matched.chunk_id if matched else None
        table["markdown"] = matched.normalized_text if matched else ""
        if matched and matched.token_count > max_tokens:
            headings = " ".join(matched.heading_path)
            header = matched.normalized_text.splitlines()[:2]
            matched.embedding_text = " ".join(
                [table["table_id"], table["caption"], headings, *header]
            )[:1500]
    for image in images:
        matched = next(
            (
                chunk
                for chunk in chunks
                if image["docling_ref"]
                in [fragment.docling_ref for fragment in chunk.source_fragments]
            ),
            None,
        )
        image["chunk_id"] = matched.chunk_id if matched else None
    integrity = chunker.validate_integrity(elements, chunks)
    changes = [
        change
        for item in normalized_physical_elements
        for change in item.normalization_changes
    ]
    element_flags = [
        flag for item in normalized_physical_elements for flag in item.quality_flags
    ]
    table_findings = _table_quality(parsed["raw"])
    short_chunk_flags = [
        dict(flag, chunk_id=chunk.chunk_id, pages=chunk.pages)
        for chunk in chunks
        for flag in chunk.quality_flags
        if flag.get("code") == "suspected_abnormally_short_chunk"
    ]

    _write_json(output_dir / "parsed_document.json", parsed["raw"])
    (output_dir / "parsed_document_raw.md").write_text(
        parsed["markdown"], encoding="utf-8"
    )
    normalized_markdown = _normalized_markdown(elements)
    (output_dir / "parsed_document_normalized.md").write_text(
        normalized_markdown, encoding="utf-8"
    )
    (output_dir / "parsed_document.md").write_text(
        normalized_markdown, encoding="utf-8"
    )
    _write_jsonl(
        output_dir / "parsed_elements.jsonl", (item.to_dict() for item in elements)
    )
    _write_jsonl(output_dir / "normalization_changes.jsonl", changes)
    _write_jsonl(output_dir / "chunks.jsonl", (chunk.to_dict() for chunk in chunks))
    _write_jsonl(output_dir / "tables.jsonl", tables)
    _write_jsonl(output_dir / "images.jsonl", images)
    (output_dir / "chunks_preview.md").write_text(_preview(chunks), encoding="utf-8")

    change_counts = Counter(change["rule"] for change in changes)
    flag_counts = Counter(flag["code"] for flag in element_flags)
    quality_payload = {
        "normalization_version": normalizer.version,
        "principle": "Only deterministic or same-page PDF-native-text-verified edits; unresolved cases are preserved and flagged.",
        "native_pdf_text_warnings": native_index.warnings,
        "normalization_change_count": len(changes),
        "normalization_changes_by_rule": dict(change_counts),
        "element_quality_flags_by_code": dict(flag_counts),
        "unresolved_element_flags": [
            flag for flag in element_flags if flag.get("status") == "unresolved"
        ],
        "open_element_flags": [
            flag
            for flag in element_flags
            if flag.get("status") in {"unresolved", "review"}
        ],
        "short_chunk_flags": short_chunk_flags,
        "table_findings": table_findings,
    }
    _write_json(output_dir / "extraction_quality.json", quality_payload)

    counts = [chunk.token_count for chunk in chunks]
    excluded = [item for item in elements if item.excluded_from_chunking]
    statistics_payload = {
        "document_id": document_id,
        "document_name": pdf_path.name,
        "source_path": str(pdf_path),
        "source_sha256": sha256,
        "versions": {
            "docling": version("docling"),
            "pypdf": version("pypdf"),
            "tiktoken": version("tiktoken"),
            "pysbd": version("pysbd"),
            "tokenizer": chunker.tokenizer.identifier,
            "chunking_algorithm": CHUNKING_VERSION,
            "normalization_algorithm": normalizer.version,
        },
        "settings": {
            "max_tokens": max_tokens,
            "overlap": 0,
            "ocr_enabled": enable_ocr,
            "cpu_threads": num_threads,
            "accelerator_device": parsed.get("accelerator_device", "unknown"),
            "ocr_backend": parsed.get("ocr_backend"),
        },
        "conversion_status": parsed["conversion_status"],
        "conversion_errors": parsed["conversion_errors"],
        "table_count": len(tables),
        "image_count": len(images),
        "original_element_count": len(raw_physical_elements),
        "logical_element_count_after_continuation_merge": len(elements),
        "continuation_elements_merged": len(raw_physical_elements)
        - len(coalesced_elements),
        "excluded_boilerplate_elements": len(excluded),
        "normalization_change_count": len(changes),
        "normalization_changes_by_rule": dict(change_counts),
        "chunk_count": len(chunks),
        "token_count": {
            "minimum": min(counts) if counts else 0,
            "maximum": max(counts) if counts else 0,
            "average": round(statistics.fmean(counts), 2) if counts else 0,
            "median": round(statistics.median(counts), 2) if counts else 0,
        },
        "over_limit_chunk_ids": [
            item.chunk_id for item in chunks if item.token_count > max_tokens
        ],
        "unknown_page_chunk_ids": [
            item.chunk_id for item in chunks if item.page_start is None
        ],
        "integrity": integrity,
    }
    _write_json(output_dir / "chunk_statistics.json", statistics_payload)
    return statistics_payload
