"""Persistent per-attachment publication pointers. All queues share the authorized catalogue."""

import json
import threading
import time
from pathlib import Path

from .sources import SourceRegistry, local_pdf
from .paths import home
from .enhancement import EnhancementRegistry

COLUMNS = {
    "text_id": "TEXT",
    "lexical_id": "TEXT",
    "vector_id": "TEXT",
    "priority": "INTEGER DEFAULT 0",
    "parser_version": "TEXT",
    "fast_id": "TEXT",
    "fast_pages": "TEXT",
    "text_info": "TEXT",
    "attempts": "INTEGER DEFAULT 0",
    "retry_at": "REAL DEFAULT 0",
}
CLEAR = "fast_id=NULL,fast_pages=NULL,text_info=NULL,text_id=NULL,lexical_id=NULL,vector_id=NULL,document_id=NULL,sha256=NULL,attempts=0,retry_at=0"
PUBLISHABLE = "active=1 AND source_id=? AND revision=?"
RETRIES = 3
CLIENT_TIMEOUT = 30.0


class VectorPaused(Exception):
    pass


class StageRegistry(EnhancementRegistry, SourceRegistry):
    def __init__(self, directory):
        super().__init__(directory)
        self.wake = threading.Event()
        self.vector_requests = 0
        self.clients = {}
        self.closed_clients = set()
        with self.connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS worker_lifecycle(id INTEGER PRIMARY KEY CHECK(id=1),managed INTEGER NOT NULL)"
            )
            db.execute("INSERT OR IGNORE INTO worker_lifecycle VALUES(1,0)")
            self.client_managed = bool(
                db.execute(
                    "SELECT managed FROM worker_lifecycle WHERE id=1"
                ).fetchone()[0]
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS worker_controls(id INTEGER PRIMARY KEY CHECK(id=1),pdf_paused INTEGER,vector_paused INTEGER)"
            )
            initial = int((home() / "indexing.paused").is_file())
            db.execute(
                "INSERT OR IGNORE INTO worker_controls VALUES(1,?,1)", (initial,)
            )
            cols = {r[1] for r in db.execute("PRAGMA table_info(attachments)")}
            for name, ddl in COLUMNS.items():
                if name not in cols:
                    db.execute(f"ALTER TABLE attachments ADD COLUMN {name} {ddl}")
            if "vector_id" not in cols:
                # Legacy ready rows passed the original Chroma+SQLite final commit.
                db.execute(
                    "UPDATE attachments SET text_id=document_id,vector_id=document_id,status='parsed' WHERE status='ready'"
                )
                db.execute(
                    "UPDATE attachments SET document_id=NULL WHERE text_id IS NULL"
                )
                db.execute(
                    "UPDATE attachments SET status='queued' WHERE status='waiting_config'"
                )
            db.execute(
                "UPDATE attachments SET status='lexical_ready' WHERE status='vectorizing'"
            )
            db.execute("UPDATE attachments SET status='parsed' WHERE status='lexing'")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS stage_events(id INTEGER PRIMARY KEY,source_id TEXT,stage TEXT,
                    seconds REAL,outcome TEXT,details TEXT,created REAL);
                CREATE TABLE IF NOT EXISTS pdf_pages(digest TEXT, config TEXT,page INTEGER,kind TEXT,
                    native TEXT NOT NULL,ocr TEXT,PRIMARY KEY(digest,config,page));
            """)
            if "ocr_cells" not in {
                r[1] for r in db.execute("PRAGMA table_info(pdf_pages)")
            }:
                db.execute("ALTER TABLE pdf_pages ADD COLUMN ocr_cells TEXT")
            from .pdf_pages import VERSION, migrate_page_cache

            migrate_page_cache(db)
            db.execute(
                f"UPDATE attachments SET {CLEAR},parser_version=NULL,status='queued',revision=revision+1 WHERE active=1 AND parser_version IS NOT NULL AND parser_version!=?",
                (VERSION,),
            )
            first_install = not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pdf_model_wait'"
            ).fetchone()
            db.execute(
                "CREATE TABLE IF NOT EXISTS pdf_model_wait(id INTEGER PRIMARY KEY CHECK(id=1), attempts INTEGER NOT NULL, retry_at REAL NOT NULL, reason TEXT NOT NULL)"
            )
            if first_install:
                # Older releases charged a proxy error during model loading to
                # individual PDFs. Recover just those rows, keeping all checkpoints.
                db.execute(
                    "UPDATE attachments SET status='queued',attempts=0,retry_at=0,reason=NULL "
                    "WHERE active=1 AND text_id IS NULL AND status='text_failed' AND reason LIKE 'ProxyError:%'"
                )
            self.init_enhancement(db)

    def reconcile(self, records):
        # Serialize path invalidation with job publication; metadata-only changes do not replace content.
        with self.lock:
            super().reconcile(records)
            self.poll_files()
            self.wake.set()
            return self.status()

    def poll_files(self, force_hash=False):
        from rag_chunking.docling_parser import file_sha256

        with self.lock, self.connect() as db:
            for row in db.execute(
                "SELECT * FROM attachments WHERE active=1"
            ).fetchall():
                try:
                    stat = local_pdf(row["path"], verify=False)
                    changed = (stat.st_size, stat.st_mtime_ns) != (
                        row["size"],
                        row["mtime"],
                    )
                    if (
                        not changed
                        and row["status"] != "unavailable"
                        and not force_hash
                    ):
                        continue
                    local_pdf(row["path"])
                    if (
                        force_hash
                        and not changed
                        and row["sha256"]
                        and file_sha256(Path(row["path"])) == row["sha256"]
                    ):
                        continue
                except (OSError, ValueError) as exc:
                    reason = (
                        str(exc)
                        if isinstance(exc, ValueError)
                        or not getattr(exc, "errno", None)
                        else "附件不可访问，已跳过；下载或重新定位后自动重试"
                    )
                    db.execute(
                        "UPDATE attachments SET status='unavailable',reason=?,revision=revision+CASE WHEN status='unavailable' THEN 0 ELSE 1 END WHERE source_id=?",
                        (reason, row["source_id"]),
                    )
                    continue
                db.execute(
                    f"UPDATE attachments SET {CLEAR},size=?,mtime=?,status='queued',reason=NULL,revision=revision+1 WHERE source_id=?",
                    (stat.st_size, stat.st_mtime_ns, row["source_id"]),
                )

    def controls(self):
        with self.lock, self.connect() as db:
            flags = db.execute(
                "SELECT pdf_paused,vector_paused FROM worker_controls WHERE id=1"
            ).fetchone()
            return {
                "pdf_paused": bool(flags[0]),
                "vector_paused": bool(flags[1]),
                "vector_inflight": self.vector_requests,
                **self.ocr_controls(),
            }

    @property
    def paused(self):
        c = self.controls()
        return c["pdf_paused"] and c["vector_paused"]

    def stage_paused(self, vector):
        return (
            self.automatically_paused()
            or self.controls()["vector_paused" if vector else "pdf_paused"]
        )

    def lifecycle(self, client_id, state):
        if (
            not isinstance(client_id, str)
            or not 1 <= len(client_id) <= 128
            or state not in ("active", "closing")
        ):
            raise ValueError("无效的 Zotero 会话状态")
        with self.lock:
            if not self.client_managed:
                with self.connect() as db:
                    db.execute("UPDATE worker_lifecycle SET managed=1 WHERE id=1")
                self.client_managed = True
            if state == "closing":
                self.clients.pop(client_id, None)
                self.closed_clients.add(client_id)
            elif client_id not in self.closed_clients:
                self.clients[client_id] = time.monotonic()
            result = self.lifecycle_status()
        self.wake.set()
        return result | {"state": state}

    def lifecycle_status(self):
        with self.lock:
            now = time.monotonic()
            self.clients = {
                key: seen
                for key, seen in self.clients.items()
                if now - seen < CLIENT_TIMEOUT
            }
            return {
                "managed": self.client_managed,
                "connected": bool(self.clients),
                "auto_paused": self.client_managed and not self.clients,
                "timeout_seconds": CLIENT_TIMEOUT,
            }

    def automatically_paused(self):
        return bool(self.lifecycle_status()["auto_paused"])

    def pause(self, stage, value):
        columns = {
            "pdf": ["pdf_paused"],
            "vector": ["vector_paused"],
            "all": ["pdf_paused", "vector_paused"],
        }
        if stage not in columns or type(value) is not bool:
            raise ValueError("无效队列操作")
        with self.lock, self.connect() as db:
            db.execute(
                "UPDATE worker_controls SET "
                + ",".join(k + "=?" for k in columns[stage])
                + " WHERE id=1",
                [int(value)] * len(columns[stage]),
            )
            if stage == "all" and value:
                db.execute("UPDATE ocr_controls SET paused=1 WHERE id=1")
        self.wake.set()
        return self.controls()

    def identify(self, row, digest):
        with self.connect() as db:
            return bool(
                db.execute(
                    "UPDATE attachments SET sha256=? WHERE " + PUBLISHABLE,
                    (digest, row["source_id"], row["revision"]),
                ).rowcount
            )

    def prioritize(self, ids):
        with self.connect() as db:
            db.executemany(
                "UPDATE attachments SET priority=1 WHERE active=1 AND source_id=?",
                [(i,) for i in ids],
            )
        self.wake.set()

    def retry(self, sid=None, stage=None):
        if stage in (None, "ocr"):
            self.retry_enhancement(sid)
        with self.connect() as db:
            if sid is None and stage in (None, "pdf"):
                db.execute("UPDATE pdf_model_wait SET retry_at=0 WHERE id=1")
            db.execute(
                """UPDATE attachments SET attempts=0,retry_at=0,reason=NULL,
                status=CASE WHEN lexical_id IS NOT NULL THEN 'lexical_ready' WHEN text_id IS NOT NULL THEN 'parsed' ELSE 'queued' END
                WHERE active=1 AND status IN ('text_failed','lexical_failed','vector_failed','waiting_config','failed') AND (? IS NULL OR source_id=?) AND (? IS NULL OR (?='vector' AND lexical_id IS NOT NULL) OR (?='pdf' AND lexical_id IS NULL))""",
                (sid, sid, stage, stage, stage),
            )
        self.wake.set()

    def claim(self, vector):
        states = (
            ("lexical_ready", "vector_failed")
            if vector
            else ("queued", "text_failed", "parsed", "lexical_failed")
        )
        with self.lock, self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            paused = db.execute(
                "SELECT pdf_paused,vector_paused FROM worker_controls WHERE id=1"
            ).fetchone()
            if paused[int(vector)] or self.automatically_paused():
                return None
            if not vector:
                waiting = db.execute(
                    "SELECT retry_at FROM pdf_model_wait WHERE id=1"
                ).fetchone()
                if waiting and (
                    waiting[0] > time.time()
                    or db.execute(
                        "SELECT 1 FROM attachments WHERE active=1 AND status='indexing' LIMIT 1"
                    ).fetchone()
                ):
                    # Independent lexical jobs may proceed. After cooldown allow
                    # one PDF to probe recovery before others can start parsing.
                    states = ("parsed", "lexical_failed")
            # Publish searchable text before starting another long parse at the
            # same user priority. The vector worker can then run concurrently.
            row = db.execute(
                "SELECT * FROM attachments WHERE active=1 AND status IN ("
                + ",".join("?" for _ in states)
                + ") AND attempts<? AND retry_at<=? "
                "ORDER BY priority DESC,CASE WHEN text_id IS NOT NULL THEN 0 ELSE 1 END,updated,source_id LIMIT 1",
                (*states, RETRIES, time.time()),
            ).fetchone()
            if not row:
                return None
            state = (
                "vectorizing"
                if vector
                else ("lexing" if row["text_id"] else "indexing")
            )
            db.execute(
                "UPDATE attachments SET status=?,reason=NULL WHERE source_id=?",
                (state, row["source_id"]),
            )
            return dict(row)

    def release_pdf(self, row):
        with self.lock, self.connect() as db:
            db.execute(
                "UPDATE attachments SET status=CASE WHEN text_id IS NULL THEN 'queued' ELSE 'parsed' END,reason=NULL "
                "WHERE status IN ('indexing','lexing') AND " + PUBLISHABLE,
                (row["source_id"], row["revision"]),
            )
        self.wake.set()

    def defer_pdf_models(self, row, reason):
        with self.lock, self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute(
                "SELECT attempts,retry_at FROM pdf_model_wait WHERE id=1"
            ).fetchone()
            now = time.time()
            if not old or old["retry_at"] <= now:
                attempts = min(6, (old["attempts"] if old else 0) + 1)
                wait = min(900, 30 * 2 ** (attempts - 1))
                db.execute(
                    "INSERT OR REPLACE INTO pdf_model_wait VALUES(1,?,?,?)",
                    (attempts, now + wait, reason),
                )
            db.execute(
                "UPDATE attachments SET status='queued',reason=NULL WHERE status='indexing' AND "
                + PUBLISHABLE,
                (row["source_id"], row["revision"]),
            )
        self.wake.set()

    def model_wait(self):
        with self.connect() as db:
            row = db.execute(
                "SELECT attempts,retry_at,reason FROM pdf_model_wait WHERE id=1"
            ).fetchone()
        return dict(row) if row else None

    def publish(self, row, state, **fields):
        valid = {
            "text_id",
            "lexical_id",
            "vector_id",
            "sha256",
            "document_id",
            "reason",
            "parser_version",
            "priority",
            "attempts",
            "retry_at",
            "text_info",
        }
        if set(fields) - valid:
            raise ValueError("invalid publication")
        with self.lock, self.connect() as db:
            updates = {
                "status": state,
                "updated": time.time(),
                "attempts": 0,
                "retry_at": 0,
            } | fields
            guard = PUBLISHABLE
            args = [row["source_id"], row["revision"]]
            # A page enhancement can finish while an older text edition is being
            # indexed. The older job must not overwrite the new publication.
            if "text_id" not in fields and row.get("text_id"):
                guard += " AND text_id=?"
                args.append(row["text_id"])
            if "text_id" not in fields and row.get("lexical_id"):
                guard += " AND lexical_id=?"
                args.append(row["lexical_id"])
            changed = db.execute(
                "UPDATE attachments SET "
                + ",".join(k + "=?" for k in updates)
                + " WHERE "
                + guard,
                (*updates.values(), *args),
            ).rowcount
            if changed and fields.get("text_id"):
                db.execute(
                    "INSERT OR IGNORE INTO versions VALUES(?,?,?,?,?)",
                    (
                        row["source_id"],
                        fields["sha256"],
                        fields["text_id"],
                        row["path"],
                        time.time(),
                    ),
                )
        self.wake.set()
        return bool(changed)

    def current(self, row, edition=False):
        with self.connect() as db:
            guard = PUBLISHABLE
            args = [row["source_id"], row["revision"]]
            if edition:
                guard += " AND text_id IS ? AND lexical_id IS ?"
                args.extend([row.get("text_id"), row.get("lexical_id")])
            return bool(
                db.execute("SELECT 1 FROM attachments WHERE " + guard, args).fetchone()
            )

    def visible(self, row, selection):
        with self.connect() as db:
            item = db.execute(
                "SELECT metadata FROM attachments WHERE " + PUBLISHABLE,
                (row["source_id"], row["revision"]),
            ).fetchone()
        if not item:
            return False
        if selection.get("mode") == "collections":
            from .sources import allowed

            return allowed(json.loads(item[0]), selection.get("collections", []))
        return True

    def event(self, row, stage, started, outcome, details=None):
        with self.connect() as db:
            db.execute(
                "INSERT INTO stage_events(source_id,stage,seconds,outcome,details,created) VALUES(?,?,?,?,?,?)",
                (
                    row["source_id"],
                    stage,
                    time.monotonic() - started,
                    outcome,
                    json.dumps(details or {}, ensure_ascii=False),
                    time.time(),
                ),
            )

    def snapshot(self, selection, *, allow_online_only=False):
        from .pdf_pages import QUICK_TEXT_REVISION
        from .document_processing import NATIVE_TEXT_REVISION, REVISION

        if allow_online_only and not self.authorization():
            snap: dict = {
                "selection": {"mode": "all"},
                "created": time.time(),
                "sources": [],
                "attachments": [],
            }
        else:
            snap = super().snapshot(selection)
        rows = snap["attachments"]
        if selection.get("mode") == "attachments" and selection.get("require_all"):
            if not rows or {r["source_id"] for r in rows} != set(
                selection.get("source_ids", [])
            ):
                raise ValueError("部分勾选的文献已移除或不在同步范围内，请重新选择。")
            if any(r["status"] in ("unavailable", "excluded") for r in rows):
                raise ValueError("部分勾选的 PDF 不可用，请先下载或取消勾选。")
        for r in rows:
            available = r["status"] not in ("unavailable", "excluded")
            r["metadata_ready"] = True
            if r.get("text_info") and r["text_id"]:
                r.update(json.loads(r["text_info"]))
                # Recover missing native prose on an explicit read. Keep the
                # published edition and all old task/citation snapshots intact.
                r["refresh_fast_text"] = (
                    available
                    and r.get("processing_revision") == REVISION
                    and r.get("native_text_revision", 1) < NATIVE_TEXT_REVISION
                    and not r.get("structured_pages")
                    and len(r.get("quick_pages", [])) < r.get("page_count", 0)
                )
            if not r["text_id"] and r.get("fast_id") and available:
                r["document_id"] = r["fast_id"]
                r.update(json.loads(r["fast_pages"]))
                r["refresh_fast_text"] = (
                    r.get("quick_text_revision", 0) < QUICK_TEXT_REVISION
                    and len(r["quick_pages"]) < r["page_count"]
                )
            for stage in ("text", "lexical", "vector"):
                r[stage + "_ready"] = available and bool(
                    r[stage + "_id"] or (stage == "text" and r.get("fast_id"))
                )
        snap["sources"] = [r for r in rows if r["text_ready"]]
        coverage: dict = {
            k: sum(bool(r[k]) for r in rows)
            for k in ("metadata_ready", "text_ready", "lexical_ready", "vector_ready")
        }
        snap["coverage"] = coverage
        snap["coverage"].update(
            total=len(rows),
            ready=snap["coverage"]["vector_ready"],
            pending=sum(
                r["status"]
                in (
                    "queued",
                    "indexing",
                    "lexing",
                    "parsed",
                    "lexical_ready",
                    "vectorizing",
                    "waiting_config",
                )
                for r in rows
            ),
            failed=sum(r["status"].endswith("failed") for r in rows),
            unavailable=sum(r["status"] == "unavailable" for r in rows),
            paused=self.paused,
        )
        snap["coverage"].update(
            text_pending=len(rows) - snap["coverage"]["text_ready"],
            vector_pending=len(rows) - snap["coverage"]["vector_ready"],
            queues=self.controls(),
        )
        return snap

    def extend_scope(self, task, snapshot):
        # Keep the original authorized selection frozen. Append only proven reads for
        # attachments of that snapshot; never overwrite an old version or its excerpt.
        with self.lock, self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            original = json.loads(
                db.execute(
                    "SELECT snapshot FROM task_scopes WHERE task_id=?", (task,)
                ).fetchone()[0]
            )
            allowed = {r["source_id"]: r for r in original["attachments"]}
            saved = {(r["source_id"], r["document_id"]): r for r in original["sources"]}
            for r in snapshot["sources"]:
                key = (r["source_id"], r["document_id"])
                if key in saved:
                    if saved[key]["sha256"] != r["sha256"]:
                        raise ValueError("既有来源版本不匹配")
                    continue
                anchor = allowed.get(r["source_id"])
                if (
                    not anchor
                    or anchor["revision"] != r["revision"]
                    or not r.get("quick_pages")
                ):
                    raise ValueError("快速读取来源不在任务范围")
                if anchor["sha256"] and anchor["sha256"] != r["sha256"]:
                    raise ValueError("附件内容已变化")
                original["sources"].append(r)
                saved[key] = r
            original.setdefault("read_ranges", {}).update(
                snapshot.get("read_ranges", {})
            )
            original["coverage"]["text_ready"] = len(
                {q["source_id"] for q in original["sources"]}
            )
            original["coverage"]["text_pending"] = (
                original["coverage"]["total"] - original["coverage"]["text_ready"]
            )
            db.execute(
                "UPDATE task_scopes SET snapshot=? WHERE task_id=?",
                (json.dumps(original, ensure_ascii=False), task),
            )

    def status(self):
        results = super().status()
        waiting = self.model_wait()
        details = {r["source_id"]: r for r in self.rows()}
        enhancement = self.enhancement_status()
        for r in results:
            row = details[r["source_id"]]
            if waiting and row["status"] == "queued" and not r.get("reason"):
                r["reason"] = "等待共享解析模型，后台将自动重试。" + waiting["reason"]
            available = bool(r["active"]) and r["status"] != "unavailable"
            r.update(
                metadata_ready=bool(r["active"]),
                **{
                    s + "_ready": available
                    and bool(row[s + "_id"] or (s == "text" and row.get("fast_id")))
                    for s in ("text", "lexical", "vector")
                },
            )
            if row.get("text_info"):
                r.update(json.loads(row["text_info"]))
            job = enhancement.get(r["source_id"])
            if (
                job
                and job["revision"] == row["revision"]
                and job["digest"] == row["sha256"]
            ):
                pages = json.loads(job["pages"])
                completed = job["completed"]
                if completed is None:
                    # Older profiles only recorded published pages. A partial
                    # table can be both structured and still pending.
                    completed = len(
                        set(pages)
                        .intersection(r.get("structured_pages", []))
                        .difference(r.get("pending_pages", []))
                    )
                r.update(
                    ocr_status=job["status"],
                    ocr_reason=job["reason"],
                    ocr_pages=pages,
                    ocr_completed=completed,
                )
        return results
