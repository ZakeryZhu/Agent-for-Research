from __future__ import annotations

import hashlib
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

from .models import ParsedElement


HEADING_LABELS = {"title", "section_header"}
BOILERPLATE_LABELS = {"page_header", "page_footer"}
_CITATION_CONTINUATION_RE = re.compile(r"^\s*(?:18|19|20)\d{2}\s*[:：]\s*\d+")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def stable_document_id(sha256: str) -> str:
    return f"doc_{sha256[:16]}"


def _enum_value(value: Any) -> str:
    return str(getattr(value, "value", value))


def _family(label: str, heading_path: list[str]) -> str:
    normalized_headings = " ".join(heading_path).lower()
    if label in BOILERPLATE_LABELS:
        return "boilerplate"
    if label in {"table"}:
        return "table"
    if label in {"footnote"}:
        return "footnote"
    if label in {"code", "formula"}:
        return label
    if label in {"caption"}:
        return "caption"
    if "参考文献" in normalized_headings or "references" in normalized_headings:
        return "reference"
    return "body"


def _effective_label(label: str, text: str) -> str:
    if label == "section_header" and _CITATION_CONTINUATION_RE.search(text):
        return "text"
    return label


_TERMINAL_RE = re.compile(r"[。！？!?；;.]\s*[”’\"'）)\]]*$")
_CONTINUABLE_TYPES = {"text", "list_item"}


def coalesce_continuations(elements: list[ParsedElement]) -> list[ParsedElement]:
    """Join layout elements when a sentence continues across a column/page.

    Docling can correctly order columns while retaining a physical text-box
    boundary in the middle of a paragraph. A boundary is considered a
    continuation only for adjacent text/list items in the same semantic
    family and heading path when the prior item has no terminal punctuation.
    All original element IDs, Docling refs, pages and boxes remain attached.
    """

    result: list[ParsedElement] = []
    for item in elements:
        if not item.source_element_ids:
            item.source_element_ids = [item.element_id]
        if not item.raw_text:
            item.raw_text = item.text
        if not item.normalized_text:
            item.normalized_text = item.text
        if not item.docling_refs and item.docling_ref:
            item.docling_refs = [item.docling_ref]
        if not item.source_components:
            item.source_components = [
                {
                    "source_element_id": item.element_id,
                    "element_index": item.element_index,
                    "element_type": item.element_type,
                    "text": item.text,
                    "raw_text": item.raw_text,
                    "normalized_text": item.normalized_text,
                    "alignment": [[i, i + 1] for i in range(len(item.raw_text))],
                    "normalization_changes": list(item.normalization_changes),
                    "quality_flags": list(item.quality_flags),
                    "pages": list(item.pages),
                    "bboxes": list(item.bboxes),
                    "docling_ref": item.docling_ref,
                }
            ]
        if not result:
            result.append(item)
            continue
        previous = result[-1]
        can_merge = (
            previous.element_type in _CONTINUABLE_TYPES
            and item.element_type in _CONTINUABLE_TYPES
            and previous.family == item.family
            and previous.heading_path == item.heading_path
            and not previous.excluded_from_chunking
            and not item.excluded_from_chunking
            and not _TERMINAL_RE.search(previous.text.rstrip())
            and _has_layout_continuation_evidence(previous, item)
        )
        if not can_merge:
            result.append(item)
            continue
        pages = sorted(set(previous.pages + item.pages))
        result[-1] = replace(
            previous,
            text=previous.text + item.text,
            raw_text=previous.raw_text + item.raw_text,
            normalized_text=previous.normalized_text + item.normalized_text,
            normalization_changes=(
                previous.normalization_changes + item.normalization_changes
            ),
            quality_flags=previous.quality_flags + item.quality_flags,
            page_start=min(pages) if pages else None,
            page_end=max(pages) if pages else None,
            pages=pages,
            bboxes=previous.bboxes + item.bboxes,
            source_element_ids=previous.source_element_ids + item.source_element_ids,
            docling_refs=previous.docling_refs + item.docling_refs,
            source_components=previous.source_components + item.source_components,
        )
    for index, item in enumerate(result):
        item.element_index = index
    return result


def _has_layout_continuation_evidence(
    previous: ParsedElement, current: ParsedElement
) -> bool:
    if previous.page_end is not None and current.page_start is not None:
        if current.page_start == previous.page_end + 1:
            return True
        if current.page_start != previous.page_end:
            return False
    if not previous.bboxes or not current.bboxes:
        return False
    prior_box = previous.bboxes[-1]
    next_box = current.bboxes[0]
    try:
        prior_left = float(prior_box["l"])
        prior_bottom = float(prior_box["b"])
        next_left = float(next_box["l"])
        next_top = float(next_box["t"])
    except (KeyError, TypeError, ValueError):
        return False
    same_column = abs(prior_left - next_left) < 40
    prior_at_page_bottom = prior_bottom < 110
    next_also_at_bottom = next_top < 120
    wraps_to_next_column = (
        abs(prior_left - next_left) >= 100 and prior_at_page_bottom and next_top > 300
    )
    bottom_line_continuation = (
        same_column and prior_at_page_bottom and next_also_at_bottom
    )
    return wraps_to_next_column or bottom_line_continuation


class DoclingPdfParser:
    def __init__(
        self,
        *,
        num_threads: int = 8,
        enable_ocr: bool = True,
        pipeline_cls=None,
        ocr_files=None,
        artifacts_path: Path | None = None,
        device: str | None = None,
        low_memory: bool = False,
        force_full_page_ocr: bool = False,
    ) -> None:
        from docling.datamodel.accelerator_options import (
            AcceleratorDevice,
            AcceleratorOptions,
        )
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import (
            OcrMode,
            PdfPipelineOptions,
            RapidOcrOptions,
        )
        from docling.document_converter import DocumentConverter, PdfFormatOption

        from .accelerator import parser_device

        selected_device = parser_device(device)
        use_cuda = selected_device == "cuda"

        options = PdfPipelineOptions()
        if artifacts_path is not None:
            options.artifacts_path = artifacts_path
        options.do_ocr = enable_ocr
        options.do_table_structure = True
        options.generate_page_images = False
        options.generate_picture_images = True
        if low_memory:
            options.ocr_batch_size = 1
            options.layout_batch_size = 1
            options.table_batch_size = 1
        options.accelerator_options = AcceleratorOptions(
            num_threads=num_threads,
            device=AcceleratorDevice(selected_device),
        )
        self.accelerator_device = AcceleratorDevice(
            options.accelerator_options.device
        ).value
        self.ocr_backend = None
        if enable_ocr:
            backend = "onnxruntime"
            if use_cuda:
                try:
                    import onnxruntime as ort

                    if "CUDAExecutionProvider" not in ort.get_available_providers():
                        backend = "torch"
                except (ImportError, OSError, RuntimeError):
                    backend = "torch"
            backend = "onnxruntime" if ocr_files else backend
            params = {}
            if low_memory:
                params["Rec.rec_batch_num"] = 1
            if use_cuda and backend == "onnxruntime":
                # The CUDA recognizer uses dynamic-width crops. Mixed batches can
                # fail in cuDNN's ReduceMean kernel; a single crop still runs on GPU.
                params["Rec.rec_batch_num"] = 1
            options.ocr_options = RapidOcrOptions(
                backend=backend,
                rapidocr_params=params,
                mode=OcrMode.FULL_PAGE if force_full_page_ocr else OcrMode.DEFAULT,
                **(ocr_files or {}),
            )
            self.ocr_backend = options.ocr_options.backend
        self.converter = DocumentConverter(
            format_options={
                InputFormat.PDF: PdfFormatOption(
                    pipeline_options=options,
                    **({"pipeline_cls": pipeline_cls} if pipeline_cls else {}),
                )
            }
        )

    def parse(self, pdf_path: Path) -> dict[str, Any]:
        result = self.converter.convert(pdf_path)
        document = result.document
        raw = document.export_to_dict()
        markdown = document.export_to_markdown()
        elements = self._extract_elements(document)
        errors = []
        for error in getattr(result, "errors", []) or []:
            errors.append(
                {
                    "component_type": _enum_value(
                        getattr(error, "component_type", "unknown")
                    ),
                    "module_name": getattr(error, "module_name", None),
                    "error_message": getattr(error, "error_message", str(error)),
                }
            )
        return {
            "document": document,
            "raw": raw,
            "markdown": markdown,
            "elements": elements,
            "conversion_status": _enum_value(getattr(result, "status", "unknown")),
            "conversion_errors": errors,
            "accelerator_device": self.accelerator_device,
            "ocr_backend": self.ocr_backend,
        }

    def _extract_elements(self, document: Any) -> list[ParsedElement]:
        elements: list[ParsedElement] = []
        heading_stack: list[str] = []
        for sequence, (item, level) in enumerate(document.iterate_items()):
            label = _enum_value(getattr(item, "label", item.__class__.__name__)).lower()
            text = self._item_text(item, document)
            if not text:
                continue
            label = _effective_label(label, text)
            if label in HEADING_LABELS:
                depth = 1 if label == "title" else max(1, int(level))
                heading_stack = heading_stack[: max(0, depth - 1)]
                heading_stack.append(text.strip())
            provenance = list(getattr(item, "prov", []) or [])
            pages = sorted(
                {
                    int(prov.page_no)
                    for prov in provenance
                    if getattr(prov, "page_no", None) is not None
                }
            )
            bboxes: list[dict[str, Any]] = []
            for prov in provenance:
                bbox = getattr(prov, "bbox", None)
                if bbox is None:
                    continue
                data = (
                    bbox.model_dump(mode="json") if hasattr(bbox, "model_dump") else {}
                )
                data["page_no"] = getattr(prov, "page_no", None)
                bboxes.append(data)
            ref = getattr(item, "self_ref", None)
            layer = getattr(item, "content_layer", None)
            family = _family(label, heading_stack)
            elements.append(
                ParsedElement(
                    element_id=f"element_{len(elements):05d}",
                    element_index=len(elements),
                    element_type=label,
                    family=family,
                    text=text,
                    raw_text=text,
                    normalized_text=text,
                    page_start=min(pages) if pages else None,
                    page_end=max(pages) if pages else None,
                    pages=pages,
                    bboxes=bboxes,
                    heading_path=list(heading_stack),
                    docling_ref=str(ref) if ref is not None else None,
                    source_element_ids=[f"element_{len(elements):05d}"],
                    docling_refs=[str(ref)] if ref is not None else [],
                    source_components=[
                        {
                            "source_element_id": f"element_{len(elements):05d}",
                            "element_index": len(elements),
                            "element_type": label,
                            "text": text,
                            "raw_text": text,
                            "normalized_text": text,
                            "alignment": [[i, i + 1] for i in range(len(text))],
                            "normalization_changes": [],
                            "quality_flags": [],
                            "pages": pages,
                            "bboxes": bboxes,
                            "docling_ref": str(ref) if ref is not None else None,
                        }
                    ],
                    content_layer=_enum_value(layer) if layer is not None else None,
                    excluded_from_chunking=family == "boilerplate",
                )
            )
        return elements

    @staticmethod
    def _item_text(item: Any, document: Any) -> str:
        text = getattr(item, "text", None)
        if isinstance(text, str) and text.strip():
            return text
        if _enum_value(getattr(item, "label", "")).lower() == "table":
            try:
                frame = item.export_to_dataframe(doc=document)
                return frame.to_markdown(index=False)
            except Exception:
                return ""
        return ""
