"""Receipts for client tool reads and citations retained in a resumed session."""

import hashlib
import json

from thesis_research.history_provenance import SCHEMA


def prepare(store):
    with store.connect() as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS client_task_sessions(task_id TEXT PRIMARY KEY,client TEXT,session TEXT)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS client_evidence(task_id TEXT,chunk_id TEXT,start INTEGER,end INTEGER,text_hash TEXT,PRIMARY KEY(task_id,chunk_id,start,end))"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS task_deliveries(task_id TEXT,chunk_id TEXT,start INTEGER,end INTEGER,full INTEGER,PRIMARY KEY(task_id,chunk_id,start,end))"
        )
        db.execute(SCHEMA)


def record(store, task_id, chunk):
    prepare(store)
    start, text = chunk["offset"], chunk["text"]
    end = start + len(text)
    with store.connect() as db:
        db.execute(
            "INSERT OR IGNORE INTO client_evidence VALUES(?,?,?,?,?)",
            (
                task_id,
                chunk["chunk_id"],
                start,
                end,
                hashlib.sha256(text.encode()).hexdigest(),
            ),
        )
        db.execute(
            "INSERT OR IGNORE INTO task_deliveries VALUES(?,?,?,?,?)",
            (
                task_id,
                chunk["chunk_id"],
                start,
                end,
                int(start == 0 and end == chunk["total_chars"]),
            ),
        )
    store.record_read(task_id, chunk["chunk_id"])


def bind(store, task_id, client, session):
    prepare(store)
    with store.connect() as db:
        db.execute(
            "INSERT OR REPLACE INTO client_task_sessions VALUES(?,?,?)",
            (task_id, client, session),
        )
        # Only audited citations in this exact client's resumed session can be
        # retained. The normal citation audit rechecks hashes and current scope.
        rows = db.execute(
            """SELECT e.*,m.source_chunk_ids_json FROM client_evidence e
            JOIN client_task_sessions s ON s.task_id=e.task_id AND s.client=? AND s.session=?
            JOIN research_tasks old ON old.task_id=s.task_id
            JOIN research_tasks current ON current.task_id=? AND old.conversation_id=current.conversation_id AND old.rowid<current.rowid
            JOIN conversation_messages m ON m.task_id=old.task_id AND m.role='assistant'
            WHERE old.status='completed'""",
            (client, session, task_id),
        ).fetchall()
        for row in rows:
            if row["chunk_id"] in json.loads(row["source_chunk_ids_json"] or "[]"):
                db.execute(
                    "INSERT OR IGNORE INTO task_history_citations VALUES(?,?,?,?,?,?,?)",
                    (
                        task_id,
                        row["task_id"],
                        row["task_id"],
                        row["chunk_id"],
                        row["start"],
                        row["end"],
                        row["text_hash"],
                    ),
                )
