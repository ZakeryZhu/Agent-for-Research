"""Interruptible background PDF conversion. Only committed OCR pages survive cancellation."""

import json
import multiprocessing
import os
import sys
import threading
import time
from contextlib import contextmanager
from collections.abc import Callable

from .sources import database_connection
from .pdf_models import PdfModelsUnavailable, pdf_artifacts


class PdfPaused(Exception):
    pass


class PageCache:
    # Share only the connection implementation. Constructing a new registry
    # would run startup recovery against jobs the parent service is still using.
    def connect(self):
        return database_connection(self.path)

    def __init__(self, database):
        self.path = database


class PdfParsers:
    """A worker retains at most one native and one OCR pipeline between papers."""

    def __init__(self):
        self.parsers = {}
        self.modes = {}
        self.cached = {}
        self.completed: Callable[[int, list], None] | None = None

    def record_page(self, page, cells):
        assert self.completed is not None, (
            "A page callback requires an active parser session"
        )
        self.completed(page, cells)

    @contextmanager
    def use(self, ocr, files, artifacts, modes, cached, completed):
        from rag_chunking.docling_parser import DoclingPdfParser
        from .pdf_pages import page_pipeline

        self.modes.update(modes)
        self.cached.update(cached)
        self.completed = completed
        key = (artifacts, tuple(sorted(files.items())))
        try:
            previous = self.parsers.get(ocr)
            if previous is None or previous[0] != key:
                pipeline = (
                    page_pipeline(self.modes, self.record_page, self.cached)
                    if ocr
                    else None
                )
                parser = DoclingPdfParser(
                    enable_ocr=ocr,
                    pipeline_cls=pipeline,
                    ocr_files=files,
                    artifacts_path=artifacts,
                )
                self.parsers[ocr] = (key, parser)
            yield self.parsers[ocr][1]
        except BaseException:
            self.parsers.pop(ocr, None)
            raise
        finally:
            self.modes.clear()
            self.cached.clear()
            self.completed = None


_worker_session = threading.local()


def convert_pdf(database, path, digest, doc, output):
    from rag_chunking.normalization import NativePdfTextIndex
    from rag_chunking.pipeline import run_pipeline
    from .pdf_pages import VERSION, pages, resources
    import re

    cache = PageCache(database)
    artifacts = pdf_artifacts()
    plan = pages(cache, path, digest)
    modes = {r["page"]: r["kind"] for r in plan}
    ocr = any(kind not in ("native", "blank") for kind in modes.values())
    files = resources() if ocr else {}
    if ocr and not files:
        raise ValueError("OCR 资源缺失，请在设置中准备 RapidOCR 资源后重试")
    cached = {
        r["page"]: json.loads(r["ocr_cells"])
        for r in plan
        if r.get("ocr_cells") is not None
    }

    def completed(page, cells):
        text = "\n".join(c["text"] for c in cells if c["text"])
        with cache.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute(
                "SELECT pdf_paused FROM worker_controls WHERE id=1"
            ).fetchone()[0]:
                raise PdfPaused()
            db.execute(
                "UPDATE pdf_pages SET ocr=?,ocr_cells=? WHERE digest=? AND config=? AND page=?",
                (text, json.dumps(cells, ensure_ascii=False), digest, VERSION, page),
            )
            if text:
                db.execute(
                    "UPDATE attachments SET fast_id=NULL,fast_pages=NULL WHERE sha256=? AND text_id IS NULL",
                    (digest,),
                )

    native = {r["page"]: r["native"] for r in plan if r["kind"] != "damaged"}
    words = {
        n: {x.lower() for x in re.findall("[A-Za-z]+", text)}
        for n, text in native.items()
    }
    # A killed conversion may leave unpublished files. Only a complete, valid
    # receipt written at the end of the pipeline can authorize their reuse.
    (output / "chunk_statistics.json").unlink(missing_ok=True)
    if not hasattr(_worker_session, "parsers"):
        _worker_session.parsers = PdfParsers()
    with _worker_session.parsers.use(
        ocr, files, artifacts, modes, cached, completed
    ) as parser:
        stats = run_pipeline(
            path,
            output,
            enable_ocr=ocr,
            parser=parser,
            document_id=doc,
            native_index=NativePdfTextIndex(native, words, []),
        )
    if str(stats["conversion_status"]).lower() == "success":
        with cache.connect() as db:
            db.execute("DELETE FROM pdf_model_wait WHERE id=1")


def child_entry(pipe):
    # multiprocessing supplies a real parent-process handle on Windows. This
    # stops an orphan converter even if the service is killed without shutdown.
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
    parent = multiprocessing.parent_process()
    if parent is not None:
        from multiprocessing.connection import wait

        def stop_with_parent():
            wait([parent.sentinel])
            os._exit(1)

        threading.Thread(target=stop_with_parent, daemon=True).start()
    try:
        while True:
            try:
                target, arguments = pipe.recv()
            except EOFError:
                return
            target(*arguments)
            pipe.send(("complete", ""))
    except PdfPaused:
        pipe.send(("paused", ""))
    except PdfModelsUnavailable as exc:
        pipe.send(("models_unavailable", str(exc)))
    except Exception as exc:
        # The background converter opens local PDFs. Transient HTTP errors in
        # this process concern shared resources, even if a future model loader
        # raises directly rather than going through pdf_artifacts().
        import httpx

        if isinstance(exc, httpx.TransportError) or (
            isinstance(exc, httpx.HTTPStatusError)
            and (
                exc.response.status_code in (408, 429)
                or exc.response.status_code >= 500
            )
        ):
            pipe.send(
                (
                    "models_unavailable",
                    f"解析组件访问模型服务失败（{type(exc).__name__}）。",
                )
            )
        else:
            pipe.send(("error", f"{type(exc).__name__}: {exc}"[:420]))
    finally:
        pipe.close()


class PdfProcess:
    """One cancellable child per PDF worker thread; no document is queued inside it."""

    def __init__(self):
        self.lock = threading.Lock()
        self.process = None
        self.pipe = None
        self.last_used = time.monotonic()

    def _start(self):
        context = multiprocessing.get_context("spawn")
        self.pipe, child = context.Pipe()
        self.process = context.Process(target=child_entry, args=(child,), daemon=True)
        try:
            self.process.start()
        finally:
            child.close()

    def _discard(self):
        if self.process is not None:
            if self.process.pid is not None:
                if self.process.is_alive():
                    self.process.terminate()
                self.process.join()
            self.process.close()
            self.process = None
        if self.pipe is not None:
            self.pipe.close()
            self.pipe = None

    def close(self):
        with self.lock:
            self._discard()

    def expire(self):
        with self.lock:
            if time.monotonic() - self.last_used >= 45:
                self._discard()

    def run(self, target, arguments, cancelled):
        with self.lock:
            try:
                if cancelled():
                    raise PdfPaused()
                if self.process is None or not self.process.is_alive():
                    self._discard()
                    self._start()
                assert self.pipe is not None and self.process is not None
                self.pipe.send((target, arguments))
                while not self.pipe.poll(0.15):
                    if cancelled():
                        raise PdfPaused()
                    if not self.process.is_alive():
                        raise RuntimeError(f"PDF 子进程中断（{self.process.exitcode}）")
                if cancelled():
                    raise PdfPaused()
                try:
                    status, message = self.pipe.recv()
                except EOFError as exc:
                    raise RuntimeError("PDF 子进程未返回结果") from exc
                if status == "paused":
                    raise PdfPaused()
                if status == "models_unavailable":
                    raise PdfModelsUnavailable(message)
                if status != "complete":
                    raise ValueError(message)
                self.last_used = time.monotonic()
            except BaseException:
                self._discard()
                raise


def run_interruptibly(target, arguments, cancelled):
    worker = PdfProcess()
    try:
        worker.run(target, arguments, cancelled)
    finally:
        worker.close()
