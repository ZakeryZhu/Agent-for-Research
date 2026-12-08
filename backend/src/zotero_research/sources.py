"""Zotero-owned originals, atomic active-version pointers, resumable indexing queue."""

import hashlib
import json
import sqlite3
import stat as stat_mode
import threading
import time
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS authorization(id INTEGER PRIMARY KEY CHECK(id=1), rules TEXT NOT NULL, consent_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS attachments(
 source_id TEXT PRIMARY KEY, library_id INTEGER NOT NULL, item_key TEXT NOT NULL,
 attachment_key TEXT NOT NULL, path TEXT, metadata TEXT NOT NULL, active INTEGER NOT NULL,
 status TEXT NOT NULL, reason TEXT, size INTEGER, mtime INTEGER, sha256 TEXT,
 document_id TEXT, revision INTEGER NOT NULL DEFAULT 1, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS versions(
 source_id TEXT NOT NULL, sha256 TEXT NOT NULL, document_id TEXT NOT NULL, path TEXT NOT NULL,
 created REAL NOT NULL, PRIMARY KEY(source_id,sha256));
CREATE TABLE IF NOT EXISTS task_scopes(task_id TEXT PRIMARY KEY,snapshot TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS index_usage(id INTEGER PRIMARY KEY,created REAL,kind TEXT,usage TEXT,status TEXT);
"""


def source_id(library_id, item_key, attachment_key):
    return hashlib.sha256(
        json.dumps(
            [library_id, item_key, attachment_key], separators=(",", ":")
        ).encode()
    ).hexdigest()[:24]


def allowed(record, rules):
    if record.get("deleted"):
        return False
    return any(
        record["library_id"] == rule["library_id"]
        and (
            not rule.get("collection_key")
            or rule["collection_key"] in record.get("collections", [])
            or (
                rule.get("include_children")
                and rule["collection_key"] in record.get("collection_ancestors", [])
            )
        )
        for rule in rules
    )


def local_pdf(path, *, verify=True):
    """Check one Zotero attachment without allowing its failure to reject a snapshot."""
    if not path:
        raise FileNotFoundError("附件没有本地 PDF，已跳过；下载后自动重试")
    file = Path(path)
    if not file.is_absolute():
        raise ValueError("附件不是本机绝对路径，已跳过；请在 Zotero 中重新定位")
    info = file.stat()
    if not stat_mode.S_ISREG(info.st_mode):
        raise FileNotFoundError("附件不是本地文件，已跳过")
    if verify:
        # Content, not the suffix, also recognizes Zotero downloads named .pdf_1.
        with file.open("rb") as stream:
            if b"%PDF-" not in stream.read(1024):
                raise ValueError("附件不是可识别的 PDF，已跳过；替换文件后自动重试")
    return info


@contextmanager
def database_connection(path):
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA journal_mode=WAL")
        with db:
            yield db
    finally:
        db.close()


class SourceRegistry:
    def __init__(self, directory):
        self.path = directory / "sources.sqlite3"
        self.lock = threading.RLock()
        with self.connect() as db:
            db.executescript(SCHEMA)
            db.execute(
                "UPDATE attachments SET status='queued',reason='后端重启，恢复未完成任务' WHERE status='indexing'"
            )

    def connect(self):
        return database_connection(self.path)

    def authorization(self):
        with self.connect() as db:
            row = db.execute("SELECT * FROM authorization WHERE id=1").fetchone()
        return (
            dict(rules=json.loads(row["rules"]), consent_at=row["consent_at"])
            if row
            else None
        )

    def authorize(self, rules, cloud_consent):
        if isinstance(rules, list) and not rules:
            with self.lock, self.connect() as db:
                db.execute("DELETE FROM authorization")
                db.execute(
                    "UPDATE attachments SET active=0,status='excluded',revision=revision+1"
                )
            return None
        if cloud_consent is not True or not isinstance(rules, list):
            raise ValueError("必须明确确认同步范围及向模型服务发送所需文本")
        clean = []
        for rule in rules:
            if type(rule.get("library_id")) is not int or rule["library_id"] < 1:
                raise ValueError("invalid_library")
            clean.append(
                {
                    "library_id": rule["library_id"],
                    "collection_key": rule.get("collection_key"),
                    "include_children": bool(rule.get("include_children")),
                }
            )
        with self.lock, self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO authorization VALUES(1,?,?)",
                (json.dumps(clean), time.time()),
            )
            for row in db.execute("SELECT * FROM attachments").fetchall():
                if not allowed(json.loads(row["metadata"]), clean):
                    db.execute(
                        "UPDATE attachments SET active=0,status='excluded',revision=revision+1 WHERE source_id=?",
                        (row["source_id"],),
                    )
        return self.authorization()

    def reconcile(self, records):
        authorization = self.authorization()
        if not authorization:
            raise ValueError("尚未确认同步范围")
        # Complete snapshots only: validation precedes any removal or database mutation.
        prepared = []
        seen = set()
        for record in records:
            if type(record.get("library_id")) is not int or any(
                not isinstance(record.get(k), str)
                or not record[k]
                or len(record[k]) > 80
                for k in ("item_key", "attachment_key")
            ):
                raise ValueError("invalid_zotero_source_identity")
            if not allowed(record, authorization["rules"]):
                continue
            sid = source_id(
                record["library_id"], record["item_key"], record["attachment_key"]
            )
            if sid in seen:
                continue
            seen.add(sid)
            path = str(record.get("path") or "")
            reason = None
            try:
                local_pdf(path)
            except (OSError, ValueError) as exc:
                reason = (
                    str(exc)
                    if isinstance(exc, ValueError) or not getattr(exc, "errno", None)
                    else "附件不可访问，已跳过；下载或重新定位后自动重试"
                )
            prepared.append((sid, record, path, reason))
        with self.lock, self.connect() as db:
            previous = {
                r["source_id"]: dict(r) for r in db.execute("SELECT * FROM attachments")
            }
            for sid, record, path, reason in prepared:
                old = previous.get(sid)
                metadata = json.dumps(record, ensure_ascii=False, sort_keys=True)
                if old:
                    changed = old["path"] != path or not old["active"]
                    db.execute(
                        "UPDATE attachments SET metadata=?,path=?,active=1,updated=?,revision=revision+?,status=CASE WHEN status='excluded' THEN 'queued' ELSE status END WHERE source_id=?",
                        (metadata, path, time.time(), int(changed), sid),
                    )
                    if old["path"] != path:
                        db.execute(
                            "UPDATE attachments SET status='queued',size=NULL,mtime=NULL WHERE source_id=?",
                            (sid,),
                        )
                else:
                    db.execute(
                        "INSERT INTO attachments(source_id,library_id,item_key,attachment_key,path,metadata,active,status,updated) VALUES(?,?,?,?,?,?,1,'queued',?)",
                        (
                            sid,
                            record["library_id"],
                            record["item_key"],
                            record["attachment_key"],
                            path,
                            metadata,
                            time.time(),
                        ),
                    )
                if reason:
                    db.execute(
                        "UPDATE attachments SET status='unavailable',reason=?,revision=revision+CASE WHEN status='unavailable' THEN 0 ELSE 1 END WHERE source_id=?",
                        (reason, sid),
                    )
            for sid in set(previous) - seen:
                if previous[sid]["active"]:
                    db.execute(
                        "UPDATE attachments SET active=0,status='excluded',revision=revision+1,updated=? WHERE source_id=?",
                        (time.time(), sid),
                    )
        return self.status()

    def rows(self, active=False):
        with self.connect() as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM attachments"
                    + (" WHERE active=1" if active else "")
                    + " ORDER BY library_id,item_key,attachment_key"
                )
            ]

    def status(self):
        return [
            {
                k: r[k]
                for k in (
                    "source_id",
                    "library_id",
                    "item_key",
                    "attachment_key",
                    "status",
                    "reason",
                    "document_id",
                    "sha256",
                    "active",
                )
            }
            | {"title": json.loads(r["metadata"]).get("title") or r["attachment_key"]}
            for r in self.rows()
        ]

    def poll_files(self, force_hash=False):
        for row in self.rows(True):
            if row["status"] == "indexing":
                continue
            try:
                stat = local_pdf(row["path"])
            except (OSError, ValueError):
                with self.connect() as db:
                    db.execute(
                        "UPDATE attachments SET status='unavailable',reason='附件尚未下载或路径不可访问' WHERE source_id=?",
                        (row["source_id"],),
                    )
                continue
            if (
                force_hash
                or (stat.st_size, stat.st_mtime_ns) != (row["size"], row["mtime"])
                or row["status"] == "unavailable"
            ):
                with self.connect() as db:
                    db.execute(
                        "UPDATE attachments SET status='queued',reason=NULL,revision=revision+1 WHERE source_id=?",
                        (row["source_id"],),
                    )

    def retry(self, sid=None):
        with self.connect() as db:
            db.execute(
                "UPDATE attachments SET status='queued',reason=NULL WHERE active=1 AND status IN ('failed','waiting_config','unavailable')"
                + (" AND source_id=?" if sid else ""),
                (sid,) if sid else (),
            )

    def next_job(self):
        with self.lock, self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM attachments WHERE active=1 AND status='queued' ORDER BY updated LIMIT 1"
            ).fetchone()
            if row:
                db.execute(
                    "UPDATE attachments SET status='indexing',reason='准备解析和索引' WHERE source_id=?",
                    (row["source_id"],),
                )
            return dict(row) if row else None

    def update_job(
        self, row, status, reason=None, *, digest=None, document_id=None, stat=None
    ):
        with self.lock, self.connect() as db:
            current = db.execute(
                "SELECT * FROM attachments WHERE source_id=?", (row["source_id"],)
            ).fetchone()
            if not current or not current["active"]:
                return
            if current["revision"] != row["revision"]:
                db.execute(
                    "UPDATE attachments SET status='queued',reason='条目已变化，重新核对' WHERE source_id=?",
                    (row["source_id"],),
                )
                return
            if document_id:
                if stat is None:
                    raise ValueError("Indexed documents require a file stat")
                db.execute(
                    "INSERT OR IGNORE INTO versions VALUES(?,?,?,?,?)",
                    (row["source_id"], digest, document_id, row["path"], time.time()),
                )
                db.execute(
                    "UPDATE attachments SET document_id=?,sha256=?,size=?,mtime=? WHERE source_id=?",
                    (
                        document_id,
                        digest,
                        stat.st_size,
                        stat.st_mtime_ns,
                        row["source_id"],
                    ),
                )
            elif stat is not None:
                # Record the attempted file version too: unchanged failures are retried only
                # explicitly or after settings/file changes, never in a one-minute loop.
                db.execute(
                    "UPDATE attachments SET size=?,mtime=? WHERE source_id=?",
                    (stat.st_size, stat.st_mtime_ns, row["source_id"]),
                )
            db.execute(
                "UPDATE attachments SET status=?,reason=? WHERE source_id=?",
                (status, reason, row["source_id"]),
            )

    def snapshot(self, selection):
        if not self.authorization():
            raise ValueError("请先在设置中确认文献同步范围")
        mode = selection.get("mode", "all")
        if mode not in {"all", "attachments", "collections"}:
            raise ValueError("invalid_scope")
        keys = set(selection.get("source_ids", []))
        collections = selection.get("collections", [])
        if mode == "attachments" and not keys:
            raise ValueError("当前没有选中可研究的 PDF 附件")
        if mode == "collections" and not collections:
            raise ValueError("当前没有选中收藏")
        selected = []
        for row in self.rows(True):
            meta = json.loads(row["metadata"])
            if mode == "attachments" and row["source_id"] not in keys:
                continue
            if mode == "collections" and not allowed(meta, collections):
                continue
            selected.append(row | {"metadata": meta})
        ready = [
            r
            for r in selected
            if r["document_id"] and r["status"] not in {"excluded", "unavailable"}
        ]
        return {
            "selection": selection,
            "created": time.time(),
            "sources": ready,
            "attachments": selected,
            "coverage": {
                "total": len(selected),
                "ready": sum(r["status"] == "ready" for r in selected),
                "pending": len(
                    [
                        r
                        for r in selected
                        if r["status"] in {"queued", "indexing", "waiting_config"}
                    ]
                ),
                "failed": sum(r["status"] == "failed" for r in selected),
                "unavailable": sum(r["status"] == "unavailable" for r in selected),
            },
        }

    def save_scope(self, task_id, snapshot):
        with self.connect() as db:
            db.execute(
                "INSERT INTO task_scopes VALUES(?,?)",
                (task_id, json.dumps(snapshot, ensure_ascii=False)),
            )

    def task_scope(self, task_id):
        with self.connect() as db:
            row = db.execute(
                "SELECT snapshot FROM task_scopes WHERE task_id=?", (task_id,)
            ).fetchone()
        return json.loads(row[0]) if row else None


class IndexWorker:
    def __init__(self, registry, build_rag):
        self.registry, self.build_rag = registry, build_rag
        self.closed = threading.Event()
        self.thread = threading.Thread(
            target=self.run, name="zotero-index", daemon=True
        )

    def start(self):
        self.thread.start()

    def process(self, row):
        from rag_chunking.docling_parser import file_sha256, stable_document_id

        before = None
        try:
            path = Path(row["path"])
            if not row["path"] or not path.is_file():
                raise FileNotFoundError()
            before = path.stat()
            digest = file_sha256(path)
            rag = self.build_rag()
            doc = stable_document_id(digest)
            existing = rag.metadata.get_document(doc)
            if not existing or existing["status"] != "ready":
                rag._require_embedding()
                result = rag.ingest_document(
                    path,
                    progress=lambda m: self.registry.update_job(row, "indexing", m),
                )
                doc = result["document_id"]
            after = path.stat()
            if (before.st_size, before.st_mtime_ns) != (
                after.st_size,
                after.st_mtime_ns,
            ) or file_sha256(path) != digest:
                self.registry.update_job(
                    row, "queued", "PDF 在处理期间改变，将重新核对"
                )
                return
            self.registry.update_job(
                row, "ready", digest=digest, document_id=doc, stat=after
            )
        except FileNotFoundError:
            self.registry.update_job(row, "unavailable", "附件不存在或未下载")
        except Exception as exc:
            config = type(exc).__name__ == "EmbeddingConfigurationError"
            self.registry.update_job(
                row,
                "waiting_config" if config else "failed",
                "请先配置 Embedding 连接" if config else type(exc).__name__,
                stat=before,
            )

    def run(self):
        last_poll = 0
        while not self.closed.is_set():
            if time.monotonic() - last_poll > 60:
                self.registry.poll_files()
                last_poll = time.monotonic()
            job = self.registry.next_job()
            if job:
                self.process(job)
            else:
                self.closed.wait(1)
