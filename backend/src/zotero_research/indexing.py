"""Independent local text/FTS and remote embedding jobs; only pointers publish visibility."""

import hashlib
import json
import math
import os
import threading
import time
from pathlib import Path

from rag_chunking.docling_parser import file_sha256, stable_document_id
from thesis_rag.embedding import EmbeddingConfigurationError
from thesis_research.retrieval import query_terms_full
from .text_store import store_text as store_text
from .stages import VectorPaused
from .pdf_pages import VERSION, QUICK_TEXT_REVISION, quick_plan, fast_chunks
from .pdf_job import PdfPaused, PdfProcess, convert_pdf
from .pdf_models import PdfModelsUnavailable

PDF_WORKERS = max(1, min(4, int(os.environ.get("ZRA_PDF_CONCURRENCY", "1"))))
_HEAVY = threading.BoundedSemaphore(PDF_WORKERS)
_QUICK_LOCK = threading.Lock()
_LOCKS = [threading.Lock() for _ in range(32)]


def stamp(path):
    st = path.stat()
    return st.st_size, st.st_mtime_ns


def create_fts(rag, doc, cancelled=None):
    with rag.metadata.connect() as db:
        db.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS plugin_fts USING fts5(chunk_id UNINDEXED,document_id UNINDEXED,text)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS plugin_fts_commits(document_id TEXT PRIMARY KEY)"
        )
        if db.execute(
            "SELECT 1 FROM plugin_fts_commits WHERE document_id=?", (doc,)
        ).fetchone():
            return
        rows = db.execute(
            "SELECT chunk_id,normalized_text FROM chunks WHERE document_id=? ORDER BY chunk_index",
            (doc,),
        ).fetchall()
        if not rows:
            raise ValueError("没有可建立关键词索引的正文")

        def terms():
            for row in rows:
                if cancelled and cancelled():
                    raise PdfPaused()
                yield row[0], doc, " ".join(query_terms_full(row[1]))

        db.executemany("INSERT INTO plugin_fts VALUES(?,?,?)", terms())
        db.execute("INSERT INTO plugin_fts_commits VALUES(?)", (doc,))


class StagedWorker:
    def __init__(self, registry, base_rag, embedding, settings=None):
        self.registry, self.base_rag, self.embedding = registry, base_rag, embedding
        self.closed = threading.Event()
        self.threads = []
        self.pdf_tasks = threading.Condition()
        self.pdf_stops = set()
        self.pdf_processes = {}
        self.control_lock = threading.Lock()
        from .enhancement import EnhancementWorker

        self.enhancement = (
            EnhancementWorker(registry, base_rag, settings) if settings else None
        )

    def drain_pdf(self):
        with self.pdf_tasks:
            for stop in self.pdf_stops:
                stop.set()
            self.pdf_tasks.wait_for(lambda: not self.pdf_stops)
            processes = list(self.pdf_processes.values())
            self.pdf_processes.clear()
        for process in processes:
            process.close()

    def pdf_process(self):
        thread = threading.get_ident()
        with self.pdf_tasks:
            if thread not in self.pdf_processes:
                self.pdf_processes[thread] = PdfProcess()
            return self.pdf_processes[thread]

    def control(self, stage, paused):
        with self.control_lock:
            self.registry.pause(stage, paused)
            if paused and stage in ("pdf", "all"):
                self.drain_pdf()
            return self.registry.controls()

    def pdf_runtime(self):
        with self.pdf_tasks:
            active = len(self.pdf_stops)
        # Viewing status must not load PyTorch or any OCR model into the server.
        return {
            "device": "auto",
            "gpu_name": None,
            "active_jobs": active,
            "ocr_active": bool(self.enhancement and self.enhancement.active),
        }

    def close(self):
        self.closed.set()
        self.registry.wake.set()
        self.drain_pdf()
        if self.enhancement:
            self.enhancement.close()
        # Release the service lock only after outstanding index writes finish.
        # No new claims can start once closed is set.
        for thread in self.threads:
            if thread is not threading.current_thread():
                thread.join()

    def start(self):
        if self.enhancement:
            self.enhancement.start()
        for vector in [False] * PDF_WORKERS + [True]:
            th = threading.Thread(
                target=self.loop,
                args=(vector,),
                daemon=True,
                name="zra-vector" if vector else "zra-pdf",
            )
            self.threads.append(th)
            th.start()

    def loop(self, vector):
        poll = 0
        while not self.closed.is_set():
            if not self.registry.stage_paused(vector):
                try:
                    if not vector and time.monotonic() >= poll:
                        self.registry.poll_files()
                        poll = time.monotonic() + 60
                    row = self.registry.claim(vector)
                    if row:
                        self.process(row, vector)
                        continue
                except Exception as exc:
                    self.registry.event(
                        {"source_id": None},
                        "调度",
                        time.monotonic(),
                        type(exc).__name__,
                    )
            if not vector:
                with self.pdf_tasks:
                    process = self.pdf_processes.get(threading.get_ident())
                if process is not None:
                    process.expire()
            self.registry.wake.wait(1)
            self.registry.wake.clear()

    def process(self, row, vector=False):
        started = time.monotonic()
        stage = "vector" if vector else ("lexical" if row["text_id"] else "text")
        details = {}
        stop = None
        if not vector:
            stop = threading.Event()
            with self.pdf_tasks:
                self.pdf_stops.add(stop)
        try:
            if stop is not None and (
                self.closed.is_set() or self.registry.stage_paused(False)
            ):
                raise PdfPaused()
            if stage == "text":
                with _HEAVY:
                    details = self.parse(row, stop)
            elif stage == "lexical":
                assert stop is not None
                create_fts(self.base_rag(), row["text_id"], stop.is_set)
                if stop.is_set():
                    raise PdfPaused()
                complete = row["vector_id"] == row["text_id"]
                self.registry.publish(
                    row,
                    "ready" if complete else "lexical_ready",
                    lexical_id=row["text_id"],
                    reason=None,
                )
            else:
                details = self.vectorize(row)
            self.registry.event(row, stage, started, "complete", details)
        except PdfPaused:
            self.registry.release_pdf(row)
            self.registry.event(row, stage, started, "paused")
        except PdfModelsUnavailable as exc:
            self.registry.defer_pdf_models(row, str(exc))
            self.registry.event(
                row, stage, started, "waiting_for_models", {"reason": str(exc)}
            )
        except VectorPaused:
            self.registry.publish(row, "lexical_ready", reason=None)
            self.registry.event(row, stage, started, "paused")
        except Exception as exc:
            missing = isinstance(exc, EmbeddingConfigurationError)
            n = row["attempts"] + 1
            reason = (
                str(exc)[:260]
                if isinstance(
                    exc, (ValueError, EmbeddingConfigurationError, FileNotFoundError)
                )
                else type(exc).__name__
            )
            state = "waiting_config" if missing else stage + "_failed"
            self.registry.publish(
                row,
                state,
                reason=reason,
                attempts=n,
                retry_at=time.time() + min(300, 15 * 2**n),
            )
            self.registry.event(
                row, stage, started, state, {"attempt": n, "reason": reason}
            )
        finally:
            if stop is not None:
                with self.pdf_tasks:
                    self.pdf_stops.remove(stop)
                    self.pdf_tasks.notify_all()

    def parse(self, row, stop):
        from .document_processing import native_pages, save_native, assemble

        def cancelled():
            return (
                stop.is_set()
                or self.closed.is_set()
                or self.registry.stage_paused(False)
            )

        if cancelled():
            raise PdfPaused()
        path = Path(row["path"])
        before = stamp(path)
        digest = file_sha256(path)
        if not self.registry.identify(row, digest):
            return {"obsolete": True}
        plan = quick_plan(self.registry, path, digest)
        page_data, pending = native_pages(path, plan, cancelled)
        if cancelled():
            raise PdfPaused()
        if stamp(path) != before or file_sha256(path) != digest:
            raise ValueError("处理期间附件发生变化")
        save_native(self.registry.path.parent, digest, page_data, pending)
        chunks, doc, info, tables, images = assemble(path, digest, page_data, pending)
        if doc:
            store_text(self.base_rag(), chunks, tables, images)
        self.registry.publish(
            row,
            "parsed" if doc else "awaiting_ocr" if pending else "no_text",
            document_id=doc,
            text_id=doc,
            sha256=digest,
            parser_version=VERSION,
            text_info=json.dumps(info),
            reason=None,
        )
        self.registry.queue_enhancement(row, digest, pending)
        return {
            "document_id": doc,
            "readable_pages": info["quick_pages"],
            "pending_pages": pending,
        }

    def parse_legacy(self, row, stop):
        def cancelled():
            return (
                stop.is_set()
                or self.closed.is_set()
                or self.registry.stage_paused(False)
            )

        if cancelled():
            raise PdfPaused()
        path = Path(row["path"])
        before = stamp(path)
        digest = file_sha256(path)
        if not self.registry.identify(row, digest):
            return {"obsolete": True}
        doc = stable_document_id(
            hashlib.sha256((VERSION + digest).encode()).hexdigest()
        )
        rag = self.base_rag()
        lock = _LOCKS[int(digest[:2], 16) % len(_LOCKS)]
        with lock:
            # A migrated, already verified legacy parse also remains reusable after a move.
            legacy = stable_document_id(digest)
            with self.registry.connect() as db:
                was_ready = db.execute(
                    "SELECT 1 FROM versions WHERE sha256=? AND document_id=?",
                    (digest, legacy),
                ).fetchone()
            if was_ready and rag.metadata.get_document(legacy):
                doc = legacy
            existing = rag.metadata.get_document(doc)
            if not existing or existing["status"] != "ready":
                output = rag.config.processed_dir / doc
                receipt = output / "chunk_statistics.json"
                try:
                    stats = json.loads(receipt.read_text("utf-8"))
                except (FileNotFoundError, ValueError):
                    stats = {}
                if not (
                    stats.get("document_id") == doc
                    and stats.get("source_sha256") == digest
                    and stats.get("conversion_status") == "success"
                    and all(
                        (output / n).is_file()
                        for n in ("chunks.jsonl", "tables.jsonl", "images.jsonl")
                    )
                ):
                    self.pdf_process().run(
                        convert_pdf,
                        (self.registry.path, path, digest, doc, output),
                        cancelled,
                    )
                    stats = json.loads(receipt.read_text("utf-8"))
                if (
                    str(stats["conversion_status"]).lower() != "success"
                    or not stats["chunk_count"]
                ):
                    raise ValueError("Docling 未完整解析此版本，保留已取得页面，可重试")
                if cancelled():
                    raise PdfPaused()
                if stamp(path) != before or file_sha256(path) != digest:
                    raise ValueError("处理期间附件发生变化")

                def records(name):
                    return [
                        json.loads(s)
                        for s in (output / name).read_text("utf-8").splitlines()
                        if s
                    ]

                store_text(
                    rag,
                    records("chunks.jsonl"),
                    records("tables.jsonl"),
                    records("images.jsonl"),
                )
            if cancelled():
                raise PdfPaused()
            if before != stamp(path):
                raise ValueError("处理期间附件发生变化")
            self.registry.publish(
                row,
                "parsed",
                document_id=doc,
                text_id=doc,
                sha256=digest,
                parser_version=VERSION,
                reason=None,
            )
            return {"reused_text": bool(existing), "document_id": doc}

    def quick(self, row):
        path = Path(row["path"])
        before = stamp(path)
        if before != (row["size"], row["mtime"]):
            raise ValueError("附件版本已变更，请刷新范围")
        digest = file_sha256(path)
        if row.get("sha256") and row["sha256"] != digest:
            raise ValueError("附件内容版本已变更")
        published = json.loads(row.get("text_info") or "{}")
        cached = json.loads(row.get("fast_pages") or "{}")
        if (
            row.get("text_id")
            and row.get("fast_id")
            and cached.get("quick_text_revision") == QUICK_TEXT_REVISION
            and row.get("sha256") == digest
            and set(published.get("quick_pages", []))
            <= set(cached.get("quick_pages", []))
            and self.base_rag().metadata.get_document(row["fast_id"])
        ):
            if before != stamp(path):
                raise ValueError("读取期间附件变化")
            return row["fast_id"], digest, cached
        plan = quick_plan(self.registry, path, digest)
        chunks, doc, info = fast_chunks(path, digest, plan)
        if before != stamp(path):
            raise ValueError("读取期间附件变化")
        info["quick_pages"] = sorted({p for r in chunks for p in r["pages"]})
        use_cached = row.get("fast_id") and set(
            published.get("quick_pages", [])
        ) <= set(cached.get("quick_pages", []))
        previous = cached if use_cached else published
        previous_id = row.get("fast_id") if use_cached else row.get("text_id")
        if row.get("sha256") == digest and set(previous.get("quick_pages", [])) - set(
            info["quick_pages"]
        ):
            # A new decoder run may transiently read fewer pages. Keep the last
            # verified edition until a replacement covers every published page.
            doc = previous_id
            info = previous | {"quick_text_revision": info["quick_text_revision"]}
        elif doc:
            with _QUICK_LOCK:
                store_text(self.base_rag(), chunks)
        if doc:
            with self.registry.connect() as db:
                db.execute(
                    "UPDATE attachments SET fast_id=?,fast_pages=?,sha256=? WHERE active=1 AND source_id=? AND revision=?",
                    (doc, json.dumps(info), digest, row["source_id"], row["revision"]),
                )
        return doc, digest, info

    def vectorize(self, row):
        rag = self.base_rag()
        doc = row["lexical_id"]
        chunks = rag.metadata.get_document_chunks(doc)
        if not chunks:
            raise ValueError("正式正文缺失")
        emb = self.embedding()
        if emb is None:
            raise EmbeddingConfigurationError(
                "请在文献处理中配置文献向量模型及其连接，正文和关键词仍可用"
            )
        batch_size = min(32, emb.embed_batch_size)
        requested = 0
        for i in range(0, len(chunks), batch_size):
            if self.closed.is_set() or self.registry.stage_paused(True):
                self.registry.publish(row, "lexical_ready")
                return {"paused": True, "generated": requested}
            if not self.registry.current(row, edition=True):
                return {"obsolete": True, "generated": requested}
            batch = chunks[i : i + batch_size]
            ids = [c["chunk_id"] for c in batch]
            existing = set(rag.collection.get(ids=ids, include=[])["ids"])
            pending = [c for c in batch if c["chunk_id"] not in existing]
            if not pending:
                continue
            texts = [c.get("embedding_text") or c["normalized_text"] for c in pending]
            hashes = [hashlib.sha256(t.encode()).hexdigest() for t in texts]
            vectors = {}
            missing = {}
            for h, t in zip(hashes, texts):
                if h in vectors or h in missing:
                    continue
                old = rag.collection.get(
                    where={"$and": [{"text_hash": h}, {"service_id": emb.service_id}]},
                    limit=1,
                    include=["embeddings"],
                )
                if old["ids"]:
                    vectors[h] = list(old["embeddings"][0])
                else:
                    missing[h] = t
            if missing:
                result = emb.get_text_embedding_batch(
                    list(missing.values()), show_progress=False
                )
                if len(result) != len(missing):
                    raise ValueError("向量数量不符")
                vectors.update(zip(missing, result))
                requested += len(result)
            data = [vectors[h] for h in hashes]
            if not data[0] or any(
                len(v) != len(data[0]) or any(not math.isfinite(x) for x in v)
                for v in data
            ):
                raise ValueError("向量维度或数值无效")
            meta = [
                dict(
                    document_id=doc,
                    chunk_id=c["chunk_id"],
                    text_hash=h,
                    service_id=emb.service_id,
                    embedding_model=emb.model_name,
                    source_sha256=row["sha256"],
                )
                for c, h in zip(pending, hashes)
            ]
            rag.collection.upsert(
                ids=[c["chunk_id"] for c in pending],
                embeddings=data,
                documents=texts,
                metadatas=meta,
            )
        if set(rag.collection.get(where={"document_id": doc}, include=[])["ids"]) != {
            c["chunk_id"] for c in chunks
        }:
            raise ValueError("Chroma 写入核查失败")
        self.registry.publish(row, "ready", vector_id=doc, reason=None, priority=0)
        return {"generated": requested, "verified": len(chunks)}
