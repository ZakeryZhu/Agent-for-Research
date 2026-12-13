"""Optional, separately authorized page enhancement queue and checkpoints."""

import json
import threading
import time
from pathlib import Path

from rag_chunking.docling_parser import file_sha256
from .document_processing import assemble, cache_root
from .paths import atomic_json
from .pdf_job import PdfPaused, PdfProcess


from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager
    from sqlite3 import Connection
    from typing import Any


class EnhancementRegistry:
    # Requirements supplied by SourceRegistry / StageRegistry in the mixin MRO.
    if TYPE_CHECKING:
        connect: Callable[[], AbstractContextManager[Connection]]
        lock: threading.RLock
        wake: threading.Event
        authorization: Callable[[], dict[str, Any] | None]
        controls: Callable[[], dict[str, Any]]
        automatically_paused: Callable[[], bool]

    def init_enhancement(self, db):
        first = not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='ocr_controls'"
        ).fetchone()
        db.executescript("""
            CREATE TABLE IF NOT EXISTS ocr_controls(id INTEGER PRIMARY KEY CHECK(id=1),
                mode TEXT NOT NULL DEFAULT 'local', paused INTEGER NOT NULL DEFAULT 1,
                local_authorized INTEGER NOT NULL DEFAULT 0, cloud_authorized INTEGER NOT NULL DEFAULT 0,
                reason TEXT);
            INSERT OR IGNORE INTO ocr_controls(id) VALUES(1);
            CREATE TABLE IF NOT EXISTS enhancement_jobs(source_id TEXT PRIMARY KEY, revision INTEGER,
                digest TEXT, pages TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER DEFAULT 0,
                retry_at REAL DEFAULT 0, reason TEXT);
            UPDATE enhancement_jobs SET status='queued' WHERE status='running';
        """)
        if first:
            # Legacy whole-document OCR failures must not prevent lightweight reads.
            db.execute(
                "UPDATE attachments SET status='queued',attempts=0,retry_at=0,reason=NULL WHERE active=1 AND text_id IS NULL AND status IN ('text_failed','failed','queued')"
            )
            db.execute("DELETE FROM pdf_model_wait")
            db.execute("UPDATE worker_controls SET pdf_paused=0 WHERE id=1")

    def ocr_controls(self):
        with self.connect() as db:
            r = db.execute("SELECT * FROM ocr_controls WHERE id=1").fetchone()
        return {
            "ocr_mode": r["mode"],
            "ocr_paused": bool(r["paused"]),
            "ocr_authorized": {
                m: bool(r[m + "_authorized"]) for m in ("local", "cloud")
            },
            "ocr_reason": r["reason"],
        }

    def control_ocr(self, mode, paused, consent=False):
        if (
            mode not in ("local", "cloud")
            or type(paused) is not bool
            or type(consent) is not bool
        ):
            raise ValueError("OCR 选项无效")
        with self.lock, self.connect() as db:
            if not paused:
                auth = self.authorization()
                if not auth or any(r.get("collection_key") for r in auth["rules"]):
                    raise ValueError("请先授权全部收藏夹的文献处理")
                granted = db.execute(
                    "SELECT " + mode + "_authorized FROM ocr_controls WHERE id=1"
                ).fetchone()[0]
                if not granted and not consent:
                    raise ValueError("请手动确认本地 OCR 或云端 MinerU 授权")
                db.execute(
                    "UPDATE ocr_controls SET " + mode + "_authorized=1 WHERE id=1"
                )
            db.execute(
                "UPDATE ocr_controls SET mode=?,paused=?,reason=NULL WHERE id=1",
                (mode, int(paused)),
            )
        self.wake.set()
        return self.controls()

    def queue_enhancement(self, row, digest, pages):
        with self.lock, self.connect() as db:
            if not db.execute(
                "SELECT 1 FROM attachments WHERE active=1 AND source_id=? AND revision=?",
                (row["source_id"], row["revision"]),
            ).fetchone():
                return
            old = db.execute(
                "SELECT * FROM enhancement_jobs WHERE source_id=?", (row["source_id"],)
            ).fetchone()
            if old and old["revision"] == row["revision"] and old["digest"] == digest:
                return
            db.execute(
                "INSERT OR REPLACE INTO enhancement_jobs VALUES(?,?,?,?,?,0,0,NULL)",
                (
                    row["source_id"],
                    row["revision"],
                    digest,
                    json.dumps(pages),
                    "queued" if pages else "done",
                ),
            )
        self.wake.set()

    def claim_enhancement(self):
        with self.lock, self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            c = db.execute("SELECT * FROM ocr_controls WHERE id=1").fetchone()
            if (
                c["paused"]
                or not c[c["mode"] + "_authorized"]
                or self.automatically_paused()
            ):
                return None
            row = db.execute(
                """SELECT a.*,j.pages enhancement_pages,j.attempts enhancement_attempts
                FROM attachments a JOIN enhancement_jobs j USING(source_id)
                WHERE a.active=1 AND a.revision=j.revision AND a.sha256=j.digest AND a.status NOT IN ('unavailable','excluded')
                AND j.status IN ('queued','failed') AND j.attempts<3 AND j.retry_at<=?
                ORDER BY a.priority DESC,a.updated,a.source_id LIMIT 1""",
                (time.time(),),
            ).fetchone()
            if row:
                db.execute(
                    "UPDATE enhancement_jobs SET status='running',reason=NULL WHERE source_id=?",
                    (row["source_id"],),
                )
                return dict(row, enhancement_mode=c["mode"])

    def finish_enhancement(self, row, state, reason=None):
        attempts = row["enhancement_attempts"] + 1 if state == "failed" else 0
        retry = time.time() + min(300, 15 * 2**attempts) if state == "failed" else 0
        with self.lock, self.connect() as db:
            db.execute(
                "UPDATE enhancement_jobs SET status=?,reason=?,attempts=?,retry_at=? WHERE source_id=? AND revision=? AND digest=?",
                (
                    state,
                    reason,
                    attempts,
                    retry,
                    row["source_id"],
                    row["revision"],
                    row["sha256"],
                ),
            )
        self.wake.set()

    def enhancement_status(self):
        with self.connect() as db:
            return {
                r["source_id"]: dict(r)
                for r in db.execute("SELECT * FROM enhancement_jobs")
            }

    def retry_enhancement(self, sid=None):
        with self.connect() as db:
            db.execute(
                "UPDATE enhancement_jobs SET status='queued',attempts=0,retry_at=0,reason=NULL WHERE status IN ('failed','partial') AND (? IS NULL OR source_id=?)",
                (sid, sid),
            )
        self.wake.set()


def local_page(path, number, output, force_ocr=False):
    """Executed in the cancellable child; retain a single RapidOCR/Docling pipeline."""
    from rag_chunking.docling_parser import DoclingPdfParser
    from rag_chunking.pipeline import _media_records
    from .mineru import split_pdf
    from .pdf_pages import resources, prepare_resources
    from .pdf_models import pdf_artifacts
    from . import pdf_job

    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    subset = output / "page.pdf"
    split_pdf(path, [number], subset)
    prepare_resources()
    if (
        not hasattr(pdf_job._worker_session, "page_parser")
        or getattr(pdf_job._worker_session, "force_page_ocr", None) != force_ocr
    ):
        # Keep only one pipeline resident, including when a broken text layer
        # requires full-page recognition instead of filling missing regions.
        if hasattr(pdf_job._worker_session, "page_parser"):
            del pdf_job._worker_session.page_parser
            import gc

            gc.collect()
        pdf_job._worker_session.page_parser = DoclingPdfParser(
            num_threads=2,
            enable_ocr=True,
            ocr_files=resources(),
            artifacts_path=pdf_artifacts(),
            low_memory=True,
            force_full_page_ocr=force_ocr,
        )
        pdf_job._worker_session.force_page_ocr = force_ocr
    parsed = pdf_job._worker_session.page_parser.parse(subset)
    if str(parsed["conversion_status"]).lower() != "success":
        raise ValueError("本页解析未完成，可继续处理其他文献")
    tables, images, picture_elements = _media_records(
        parsed, "page_" + str(number), output
    )
    # Reassemble physical-page provenance in the parent, never preserve subset page 1.
    for element in picture_elements:
        element.text = element.text.replace("PDF 页码：1。", f"PDF 页码：{number}。")
        element.raw_text = element.normalized_text = element.text
    atomic_json(
        output / "result.json",
        {
            "elements": [e.to_dict() for e in parsed["elements"] + picture_elements],
            "tables": tables,
            "images": images,
        },
    )


class EnhancementWorker:
    def __init__(self, registry, base_rag, settings):
        self.registry, self.base_rag, self.settings = registry, base_rag, settings
        self.closed = threading.Event()
        self.process = PdfProcess()
        self.active = False
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self.loop, daemon=True, name="zra-ocr")
        self.thread.start()

    def close(self):
        self.closed.set()
        self.registry.wake.set()
        self.process.close()
        if self.thread is not None and self.thread is not threading.current_thread():
            self.thread.join()

    def cancelled(self, row):
        control = self.registry.ocr_controls()
        return (
            self.closed.is_set()
            or control["ocr_paused"]
            or control["ocr_mode"] != row["enhancement_mode"]
            or self.registry.automatically_paused()
            or not self.registry.current(row)
        )

    def loop(self):
        while not self.closed.is_set():
            try:
                from .ocr_components import local_ready

                if (
                    self.registry.ocr_controls()["ocr_mode"] == "local"
                    and not local_ready()
                ):
                    self.closed.wait(1)
                    continue  # Keep documents queued; dependency installation is not a PDF failure.
                row = self.registry.claim_enhancement()
                if row:
                    self.run(row)
                    continue
            except Exception as exc:
                self.registry.event(
                    {"source_id": None}, "ocr", time.monotonic(), type(exc).__name__
                )
            self.process.expire()
            self.registry.wake.wait(1)
            self.registry.wake.clear()

    def publish_pages(self, row, native, enhanced):
        from .text_store import store_text

        chunks, doc, info, tables, images = assemble(
            row["path"], row["sha256"], native["pages"], native["pending"], enhanced
        )
        if not doc or not self.registry.current(row):
            return
        if file_sha256(Path(row["path"])) != row["sha256"]:
            return
        with self.registry.lock:
            current = next(
                (
                    r
                    for r in self.registry.rows(True)
                    if r["source_id"] == row["source_id"]
                ),
                None,
            )
            if not current or current["revision"] != row["revision"]:
                return
            if current["text_id"] == doc:
                return
            # Refuse a replacement that would discard a previously readable physical page.
            previous = json.loads(current.get("text_info") or "{}")
            if set(previous.get("quick_pages", [])) - set(info["quick_pages"]):
                return
            store_text(self.base_rag(), chunks, tables, images)
            self.registry.publish(
                row,
                "parsed",
                text_id=doc,
                document_id=doc,
                lexical_id=None,
                vector_id=None,
                sha256=row["sha256"],
                text_info=json.dumps(info),
                reason=None,
            )

    def run(self, row):
        started = time.monotonic()
        self.active = True
        mode = row["enhancement_mode"]
        root = cache_root(self.settings.directory, row["sha256"])
        enhanced = {}
        processing_pages = False
        client = None
        try:
            native = json.loads((root / "native.json").read_text("utf-8"))
            numbers = json.loads(row["enhancement_pages"])
            for number in numbers:
                cached = root / mode / str(number) / "result.json"
                if cached.is_file():
                    value = json.loads(cached.read_text("utf-8"))
                    if (
                        value.get("elements")
                        or value.get("warnings")
                        or value.get("covered_by_tables")
                        or native["pages"][str(number)].get("native_usable")
                    ):
                        enhanced[str(number)] = value
            retry_pages = {int(n) for n, p in enhanced.items() if p.get("warnings")}
            remaining = [
                n for n in numbers if str(n) not in enhanced or n in retry_pages
            ]
            if remaining and mode == "cloud":
                from .mineru import MinerUClient

                key = self.settings.mineru_key()
                if not key:
                    raise ValueError("请先保存 MinerU API Key")
                client = MinerUClient(key, cancelled=lambda: self.cancelled(row))
            batch_size = 10 if mode == "cloud" else 1
            processing_pages = True
            for i in range(0, len(remaining), batch_size):
                if self.cancelled(row):
                    raise PdfPaused()
                batch = remaining[i : i + batch_size]
                if mode == "local":
                    dest = root / mode / str(batch[0])
                    force_ocr = not native["pages"][str(batch[0])].get(
                        "native_usable", False
                    )
                    self.process.run(
                        local_page,
                        (Path(row["path"]), batch[0], dest, force_ocr),
                        lambda: self.cancelled(row),
                    )
                    result = {
                        str(batch[0]): json.loads(
                            (dest / "result.json").read_text("utf-8")
                        )
                    }
                else:
                    dest = root / mode / ("batch-" + "-".join(map(str, batch)))
                    assert client is not None
                    result = client.parse(
                        row["path"],
                        batch,
                        dest,
                        **(
                            {"refresh": True} if retry_pages.intersection(batch) else {}
                        ),
                    )
                    for number, value in result.items():
                        target = root / mode / number
                        target.mkdir(parents=True, exist_ok=True)
                        atomic_json(target / "result.json", value)
                # Empty OCR is a completed check, but must never erase native text.
                for number, page in result.items():
                    if (
                        page.get("elements")
                        or page.get("warnings")
                        or page.get("covered_by_tables")
                        or native["pages"][number].get("native_usable")
                    ):
                        enhanced[number] = page
                if any(
                    not p.get("elements")
                    and not p.get("warnings")
                    and not p.get("covered_by_tables")
                    and not native["pages"][n].get("elements")
                    for n, p in result.items()
                ):
                    if mode == "cloud":
                        (dest / "cloud-task.json").unlink(missing_ok=True)
                        (dest / "result.zip").unlink(missing_ok=True)
                    raise ValueError(
                        "部分页面尚未取得可核查正文，已保留其他页面，可重试"
                    )
            # result.json is the per-page checkpoint. Publishing a growing prefix
            # creates a new immutable document and reindexes all preceding pages.
            # Also commit a complete set recovered after the last checkpoint.
            processing_pages = False
            if self.cancelled(row):
                raise PdfPaused()
            if enhanced:
                self.publish_pages(row, native, enhanced)
            incomplete = sorted(
                int(n) for n, p in enhanced.items() if p.get("warnings")
            )
            reason = (
                (
                    "第 "
                    + "、".join(map(str, incomplete))
                    + " 页部分表格未完成识别；正文和其他表格已保留，关键词索引和向量化继续，可单独重试。"
                )
                if incomplete
                else None
            )
            self.registry.finish_enhancement(
                row, "partial" if incomplete else "done", reason
            )
            self.registry.event(
                row,
                "ocr",
                started,
                "partial" if incomplete else "complete",
                {"mode": mode, "pages": numbers, "incomplete_pages": incomplete},
            )
        except PdfPaused:
            self.registry.finish_enhancement(row, "queued")
            self.registry.event(row, "ocr", started, "paused")
        except Exception as exc:
            from .pdf_models import PdfModelsUnavailable

            message = str(exc)
            memory = isinstance(exc, MemoryError) or any(
                s in message.lower()
                for s in (
                    "1455",
                    "out of memory",
                    "bad allocation",
                    "cannot allocate memory",
                    "页面文件太小",
                )
            )
            shared = memory or isinstance(exc, PdfModelsUnavailable)
            if shared:
                reason = (
                    "本机可用内存不足，已暂停本地 OCR；正文读取和向量化继续运行。"
                    if memory
                    else "本地解析资源暂不可用，已暂停 OCR；正文读取和向量化继续运行。"
                )
                with self.registry.connect() as db:
                    db.execute(
                        "UPDATE ocr_controls SET paused=1,reason=? WHERE id=1 AND mode=?",
                        (reason, mode),
                    )
                self.registry.finish_enhancement(row, "queued", reason)
            else:
                # Keep useful pages on a terminal parse failure. A pause, an
                # automatic retry or a failed publication must not add an edition.
                if processing_pages and enhanced and row["enhancement_attempts"] >= 2:
                    try:
                        if not self.cancelled(row):
                            self.publish_pages(row, native, enhanced)
                    except Exception as publish_error:
                        self.registry.event(
                            row,
                            "ocr",
                            started,
                            "partial_publish_failed",
                            {"error": type(publish_error).__name__},
                        )
                reason = (
                    message[:260]
                    if isinstance(exc, ValueError)
                    else "页面处理失败（" + type(exc).__name__ + "）"
                )
                self.registry.finish_enhancement(row, "failed", reason)
            self.registry.event(
                row,
                "ocr",
                started,
                "paused" if shared else "failed",
                {"mode": mode, "reason": reason},
            )
        finally:
            if client:
                client.close()
            self.active = False
            # A 16 GB laptop must not retain layout/table models between papers.
            self.process.close()
