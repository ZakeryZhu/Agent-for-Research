"""Content-addressed physical pages used by the formal parser and on-demand reads."""

import hashlib
import json
import re
import threading
import unicodedata
from contextlib import ExitStack
from importlib import metadata, util
from pathlib import Path

import pypdfium2 as pdfium
from .pdfium_lock import pypdfium2_lock
from rag_chunking.chunker import ParagraphFirstChunker, CHUNKING_VERSION
from rag_chunking.docling_parser import stable_document_id
from rag_chunking.models import ParsedElement
from rag_chunking.normalization import NativePdfTextIndex, SafeTextNormalizer
from rag_chunking.pdf_text import recover_excerpt, suspect_cjk_encoding

# Native text must have a stable identity before and after optional OCR install.
VERSION = "/".join(
    (
        "zra-page-v3-pdfium-ocr-regions",
        metadata.version("pypdfium2"),
        CHUNKING_VERSION,
        "safe-normalization-v1",
        "500t",
    )
)
_page_lock = threading.Lock()
QUICK_TEXT_REVISION = 4
_CID_PLACEHOLDER = re.compile(r"\(cid:\s*\d+\)", re.IGNORECASE)


def compatible_page_cache(version):
    """v3 only removed optional OCR package versions from the native identity.

    PDFium, chunking and normalization must still match exactly. This does not
    declare an arbitrary parser change compatible or require OCR to be installed.
    """
    if version == VERSION:
        return True
    parts = str(version or "").split("/")
    return (
        len(parts) == 7
        and parts[0] == "zra-page-v2-pdfium-ocr-regions"
        and all(parts[1:3])
        and parts[3:] == VERSION.split("/")[1:]
    )


def migrate_page_cache(db):
    """Retain published text/FTS/vectors when only the cache key changed."""
    versions = {
        r[0] for r in db.execute("SELECT DISTINCT parser_version FROM attachments")
    }
    versions.update(r[0] for r in db.execute("SELECT DISTINCT config FROM pdf_pages"))
    for version in versions:
        if version == VERSION or not compatible_page_cache(version):
            continue
        db.execute(
            """INSERT OR IGNORE INTO pdf_pages(digest,config,page,kind,native,ocr,ocr_cells)
            SELECT digest,?,page,kind,native,ocr,ocr_cells FROM pdf_pages WHERE config=?""",
            (VERSION, version),
        )
        db.execute(
            "UPDATE attachments SET parser_version=? WHERE parser_version=?",
            (VERSION, version),
        )


def classify(text, images, ink):
    visible = [c for c in text if not c.isspace()]
    bad = sum(
        c == "\ufffd" or unicodedata.category(c) in ("Cc", "Co", "Cs") for c in visible
    )
    if visible and (bad >= 2 and bad / len(visible) > 0.02 or "(cid:" in text):
        return "damaged"
    if images or not visible and ink:
        return "regions"
    return "native" if visible else "blank"


def pages(registry, path, digest):
    with _page_lock, registry.connect() as db:
        rows = db.execute(
            "SELECT * FROM pdf_pages WHERE digest=? AND config=? ORDER BY page",
            (digest, VERSION),
        ).fetchall()
        if rows:
            return [dict(r) for r in rows]
        result = []
        with pypdfium2_lock:
            try:
                reader = pdfium.PdfDocument(path)
            except pdfium.PdfiumError as exc:
                reason = (
                    "附件需要密码"
                    if "password" in str(exc).lower()
                    else "附件不能打开或 PDF 损坏"
                )
                raise ValueError(reason) from exc
            with reader:
                for index in range(len(reader)):
                    try:
                        page = reader[index]
                        try:
                            textpage = page.get_textpage()
                            try:
                                text = textpage.get_text_bounded() or ""
                            finally:
                                textpage.close()
                            try:
                                types = {
                                    getattr(obj, "type") for obj in page.get_objects()
                                }
                                kind = classify(
                                    text,
                                    pdfium.raw.FPDF_PAGEOBJ_IMAGE in types,
                                    bool(types),
                                )
                            except pdfium.PdfiumError:
                                kind = classify(text, True, True)
                        finally:
                            page.close()
                    except pdfium.PdfiumError:
                        text, kind = "", "damaged"
                    result.append(
                        dict(
                            digest=digest,
                            config=VERSION,
                            page=index + 1,
                            kind=kind,
                            native=text,
                            ocr=None,
                        )
                    )
        db.executemany(
            "INSERT OR IGNORE INTO pdf_pages(digest,config,page,kind,native,ocr) VALUES(:digest,:config,:page,:kind,:native,:ocr)",
            result,
        )
        return [
            dict(r)
            for r in db.execute(
                "SELECT * FROM pdf_pages WHERE digest=? AND config=? ORDER BY page",
                (digest, VERSION),
            )
        ]


def quick_plan(registry, path, digest):
    try:
        return pages(registry, path, digest)
    except (ValueError, pdfium.PdfiumError) as primary_error:
        # Only the quick path falls back here. A formal OCR plan must still describe
        # the pages seen by its own parser. Never supply a password or guess a page.
        from pypdf import PdfReader

        try:
            with Path(path).open("rb") as stream:
                count = len(PdfReader(stream, strict=False).pages)
        except Exception as secondary_error:
            raise ValueError(str(primary_error)) from secondary_error
        return [
            dict(page=i + 1, kind="damaged", native="", ocr=None) for i in range(count)
        ]


def resources():
    spec = util.find_spec("rapidocr")
    from .paths import home

    packaged = Path(spec.origin).parent / "models" if spec and spec.origin else None
    prepared = home() / "models" / "rapidocr"
    folder = (
        prepared if prepared.is_dir() and any(prepared.rglob("*rec*onnx")) else packaged
    )
    files = {}
    for key, pattern in [
        ("det_model_path", "*det*onnx"),
        ("cls_model_path", "*cls*onnx"),
        ("rec_model_path", "*rec*onnx"),
    ]:
        file = next(folder.rglob(pattern), None) if folder else None
        if file and file.stat().st_size:
            files[key] = str(file)
    return files if len(files) == 3 and util.find_spec("onnxruntime") else {}


def prepare_resources():
    if resources():
        return
    if not util.find_spec("onnxruntime") or not util.find_spec("rapidocr"):
        raise ValueError("OCR 运行库缺失，请重新安装匹配当前系统的完整运行组件")
    from docling.models.stages.ocr.rapid_ocr_model import RapidOcrModel
    from .paths import home

    RapidOcrModel.download_models(
        "onnxruntime", local_dir=home() / "models" / "rapidocr"
    )
    if not resources():
        raise ValueError("OCR 模型准备失败，检查模型下载连接后再试")


def page_pipeline(plan, completed, cached):
    # Docling's installed PDF-aware mode merges OCR only in missing layout regions.
    # Reuse the same RapidOCR reader with full-page options for corrupt native glyphs.
    from copy import copy
    from docling.pipeline.standard_pdf_pipeline import StandardPdfPipeline
    from docling_core.types.doc.page import TextCell
    from docling.datamodel.pipeline_options import OcrMode

    class SelectedPages(StandardPdfPipeline):
        def _make_ocr_model(self, art_path):
            normal = super()._make_ocr_model(art_path)
            full = copy(normal)
            full.options = normal.options.model_copy(update={"mode": OcrMode.FULL_PAGE})

            def dispatch(conv_res, page_batch):
                for page in page_batch:
                    kind = plan[page.page_no]
                    if kind in ("blank", "native"):
                        yield page
                        continue
                    engine = full if kind == "damaged" else normal
                    if page.page_no in cached:
                        engine.post_process_cells(
                            [TextCell.model_validate(c) for c in cached[page.page_no]],
                            page,
                            conv_res,
                        )
                        yield page
                        continue
                    for ready in engine(conv_res, [page]):
                        completed(
                            page.page_no,
                            [
                                c.model_dump(mode="json")
                                for c in ready.cells
                                if c.from_ocr
                            ],
                        )
                        yield ready

            return dispatch

    return SelectedPages


def _readable_spans(text):
    """Keep verbatim runs around undecodable glyphs. Do not guess a replacement."""
    text = _CID_PLACEHOLDER.sub("\ufffd", text)
    separated = "".join(
        "\ufffd"
        if not char.isspace() and unicodedata.category(char) in ("Cc", "Co", "Cs")
        else char
        for char in text
    )
    parts = [part for part in separated.split("\ufffd") if part.strip()]
    spans = []
    for part in parts:
        letters = [char for char in part if char.isalpha()]
        if len(letters) >= 4 and len(set(letters)) >= 2:
            spans.append(part)
    # On a predominantly legible page keep short terms too (e.g. two Chinese
    # characters between two bad punctuation glyphs). No joins across the gaps.
    if _text_size(spans) >= max(16, 0.7 * _text_size([text])):
        return parts
    return spans


def _text_size(parts):
    return sum(sum(not char.isspace() for char in part) for part in parts)


def _retry_page(reader, number):
    page = reader[number - 1]
    try:
        tp = page.get_textpage()
        try:
            text = tp.get_text_bounded() or ""
        finally:
            tp.close()
        if text.strip():
            return text, True
        try:
            types = {getattr(obj, "type") for obj in page.get_objects()}
        except pdfium.PdfiumError:
            return text, True
        has_glyphs = bool(
            types & {pdfium.raw.FPDF_PAGEOBJ_TEXT, pdfium.raw.FPDF_PAGEOBJ_FORM}
        )
        return text, has_glyphs
    finally:
        page.close()


def _close_retry_reader(reader):
    with pypdfium2_lock:
        reader.close()


def quick_page_texts(path, plan):
    """Yield text with physical page numbers, independently of the formal OCR queue."""
    from pypdf import PdfReader

    with ExitStack() as files:
        retry_reader = None
        retry_attempted = False
        secondary = None
        secondary_failed = False
        for row in plan:
            page = row["page"]
            native = row["native"] or ""
            ocr = row["ocr"] or ""
            if suspect_cjk_encoding(native):
                try:
                    if secondary is None and not secondary_failed:
                        secondary = PdfReader(
                            files.enter_context(Path(path).open("rb")), strict=False
                        )
                        if len(secondary.pages) != len(plan):
                            secondary = None
                            secondary_failed = True
                    alternate = (
                        secondary.pages[page - 1].extract_text() if secondary else ""
                    )
                    repaired = recover_excerpt(native, alternate or "")
                    if repaired:
                        native = repaired
                except Exception:
                    secondary_failed = True
            # Keep existing source text/IDs on pages already readable by the fast path.
            primary = native if row["kind"] != "damaged" else ""
            published = "\n".join(t for t in (primary, ocr) if t.strip())
            if published:
                yield page, published.split("\n\n"), "page_text"
                continue

            spans = _readable_spans(native)
            recovered = _text_size(spans)
            if recovered >= 16 and recovered >= _text_size([native]) * 0.7:
                yield page, spans, "partial_native"
                continue

            # Old caches and sequential page loads can yield an empty page that a
            # fresh PDF handle can read. Plain bitmap pages need OCR, not another
            # pass through a Unicode decoder. Keep the handle local to this file.
            has_glyphs = True
            try:
                with pypdfium2_lock:
                    if not retry_attempted:
                        retry_attempted = True
                        retry_reader = pdfium.PdfDocument(path)
                        files.callback(_close_retry_reader, retry_reader)
                    if retry_reader is not None:
                        if len(retry_reader) != len(plan):
                            raise ValueError("附件页数已变化，请刷新研究范围。")
                        fresh, has_glyphs = _retry_page(retry_reader, page)
                        if not fresh.strip() and has_glyphs:
                            with pdfium.PdfDocument(path) as single:
                                fresh, has_glyphs = _retry_page(single, page)
                    else:
                        fresh = ""
            except pdfium.PdfiumError:
                fresh = ""
            if fresh.strip():
                damaged = classify(fresh, False, True) == "damaged"
                retry_parts = _readable_spans(fresh) if damaged else fresh.split("\n\n")
                if _text_size(retry_parts) > recovered:
                    spans, recovered = retry_parts, _text_size(retry_parts)
                    if not damaged or recovered >= max(16, 0.7 * _text_size([fresh])):
                        yield page, spans, "partial_reopened" if damaged else "reopened"
                        continue
            if not has_glyphs:
                yield page, spans, "partial_native" if spans else "awaiting_text"
                continue

            # A second page-aware decoder can recover a real text layer that PDFium
            # missed. Open it only when needed; never use a flat cache to infer pages.
            try:
                if secondary is None and not secondary_failed:
                    secondary_failed = True
                    candidate = PdfReader(
                        files.enter_context(Path(path).open("rb")), strict=False
                    )
                    if len(candidate.pages) == len(plan):
                        secondary = candidate
                    secondary_failed = secondary is None
                alternate = (
                    (secondary.pages[page - 1].extract_text() or "")
                    if secondary
                    else ""
                )
            except Exception:
                # A decoder failure on this page must not hide verified text on others.
                yield page, spans, "partial_native" if spans else "decode_failed"
                continue
            if alternate.strip():
                damaged = classify(alternate, False, True) == "damaged"
                other = (
                    _readable_spans(alternate) if damaged else alternate.split("\n\n")
                )
                if _text_size(other) > recovered:
                    yield page, other, "partial_alternate" if damaged else "alternate"
                    continue
            status = (
                "partial_native"
                if spans
                else "decode_failed"
                if secondary_failed
                else "awaiting_text"
            )
            yield page, spans, status


def fast_chunks(path, digest, plan):
    elements = []
    info = {
        "page_count": len(plan),
        "quick_text_revision": QUICK_TEXT_REVISION,
        "partial_pages": [],
        "alternate_pages": [],
        "reopened_pages": [],
        "decode_failed_pages": [],
    }
    for page, paragraphs, status in quick_page_texts(path, plan):
        if status.startswith("partial_"):
            info["partial_pages"].append(page)
        if status in ("alternate", "partial_alternate"):
            info["alternate_pages"].append(page)
        if status in ("reopened", "partial_reopened"):
            info["reopened_pages"].append(page)
        if status == "decode_failed":
            info["decode_failed_pages"].append(page)
        for index, para in enumerate(paragraphs):
            if not para.strip():
                continue
            key = f"page_{page}_{index}"
            elements.append(
                ParsedElement(
                    key,
                    len(elements),
                    "text",
                    "body",
                    para,
                    raw_text=para,
                    pages=[page],
                    page_start=page,
                    page_end=page,
                    docling_ref=None,
                    quality_flags=[
                        {
                            "code": "partial_pdf_text",
                            "status": "unresolved",
                            "reason": "本页只提供可辨文字片段。异常字形处保留缺口，精确引文需核对原页。",
                        }
                    ]
                    if status.startswith("partial_")
                    else [],
                )
            )
    if not elements:
        return [], None, info
    signature = json.dumps([(e.pages, e.text) for e in elements], ensure_ascii=False)
    if info["partial_pages"]:
        signature += json.dumps([e.quality_flags for e in elements], ensure_ascii=False)
    doc = stable_document_id(
        hashlib.sha256(("fast/" + VERSION + digest + signature).encode()).hexdigest()
    )
    normalized = SafeTextNormalizer(NativePdfTextIndex({}, {}, [])).normalize_elements(
        elements
    )
    rows = ParagraphFirstChunker().chunk(
        normalized,
        document_id=doc,
        document_name=path.name,
        source_path=str(path),
        source_sha256=digest,
    )
    return [c.to_dict() for c in rows], doc, info
