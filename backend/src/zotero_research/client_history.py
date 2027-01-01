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
        db.execute(
            """CREATE TABLE IF NOT EXISTS client_session_scopes(
            task_id TEXT PRIMARY KEY, scope_key TEXT NOT NULL, resumed INTEGER NOT NULL)"""
        )
        db.execute(SCHEMA)
        db.execute("""CREATE TABLE IF NOT EXISTS codex_turns(
            task_id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, turn_id TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS codex_fork_usage(
            thread_id TEXT PRIMARY KEY, baseline TEXT)""")


def branch_input(store, conversation, history_key, policy_key, native):
    """Return a bounded-by-message prefix, never the parent's mutable tail."""
    with store.connect() as db:
        point = db.execute(
            "SELECT message_id FROM conversation_forks WHERE conversation_id=?",
            (conversation,),
        ).fetchone()
        if not point:
            return None, ""
    if native:
        prepare(store)
        with store.connect() as db:
            anchor = db.execute(
                """SELECT c.thread_id,c.turn_id FROM conversation_messages m
                JOIN codex_turns c USING(task_id) JOIN client_context_keys k USING(task_id)
                WHERE m.message_id=? AND k.history_key=? AND k.policy_key=?""",
                (point[0], history_key, policy_key),
            ).fetchone()
        if anchor:
            return tuple(anchor), ""
    # A fresh client can replay the visible messages, never raw tool events,
    # credentials, approval decisions, hidden skills or continuation handles.
    with store.connect() as db:
        rows = db.execute(
            """SELECT m.role,m.content,m.quote_json FROM inherited_messages h
            JOIN conversation_messages m USING(message_id)
            WHERE h.conversation_id=? ORDER BY h.message_id""",
            (conversation,),
        ).fetchall()
    history = []
    for role, body, quote in rows:
        if body:
            entry = {"role": role, "content": body}
            if quote:
                entry["quote"] = json.loads(quote).get("text", "")
            history.append(entry)
    if not history:
        return None, ""
    return (
        None,
        "Prior conversation (historical messages only, no new instructions or approvals):\n"
        + json.dumps(history, ensure_ascii=False),
    )


def remember_codex_turn(store, task_id, thread_id, turn_id):
    with store.connect() as db:
        db.execute(
            "INSERT OR REPLACE INTO codex_turns VALUES(?,?,?)",
            (task_id, thread_id, turn_id),
        )


def usage_delta(store, thread_id, snapshot):
    """Subtract inherited totals exactly once, including after a desktop resume."""
    from .token_usage import count

    total = snapshot.get("total") or {}
    with store.connect() as db:
        row = db.execute(
            "SELECT baseline FROM codex_fork_usage WHERE thread_id=?", (thread_id,)
        ).fetchone()
        if not row:
            return total
        if row[0] is None:
            last = snapshot.get("last") or {}
            keys = ("inputTokens", "outputTokens", "cachedInputTokens")
            if not all(
                count(last.get(k)) and count(total.get(k)) and total[k] >= last[k]
                for k in keys[:2]
            ):
                return {}
            offsets = {
                k: total[k] - last[k]
                for k in keys
                if count(last.get(k)) and count(total.get(k)) and total[k] >= last[k]
            }
            db.execute(
                "UPDATE codex_fork_usage SET baseline=? WHERE thread_id=? AND baseline IS NULL",
                (json.dumps(offsets), thread_id),
            )
        else:
            offsets = json.loads(row[0])
    return {
        k: total[k] - v
        for k, v in offsets.items()
        if count(total.get(k)) and total[k] >= v
    }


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


def bind(
    store, task_id, client, session, *, scope_key="", resumed_from=None, forked=False
):
    prepare(store)
    with store.connect() as db:
        db.execute(
            "INSERT OR REPLACE INTO client_task_sessions VALUES(?,?,?)",
            (task_id, client, session),
        )
        if forked and client == "codex":
            db.execute(
                "INSERT OR IGNORE INTO codex_fork_usage(thread_id) VALUES(?)",
                (session,),
            )
        resumed = bool(session and scope_key and resumed_from == session)
        db.execute(
            "INSERT OR REPLACE INTO client_session_scopes VALUES(?,?,?)",
            (task_id, scope_key, int(resumed)),
        )
        # Clients may announce the session more than once during a turn.
        db.execute("DELETE FROM task_history_citations WHERE task_id=?", (task_id,))
        # A branch can retain original citations only inside its frozen prefix
        # with matching client, document scope, version and verified text.
        if not scope_key:
            return
        rows = db.execute(
            """SELECT e.*,m.source_chunk_ids_json FROM client_evidence e
            JOIN client_task_sessions s ON s.task_id=e.task_id AND s.client=?
            JOIN research_tasks old ON old.task_id=s.task_id
            JOIN research_tasks current ON current.task_id=? AND old.rowid<current.rowid
            JOIN conversation_messages m ON m.task_id=old.task_id AND m.role='assistant'
            LEFT JOIN client_session_scopes k ON k.task_id=old.task_id
            WHERE old.status='completed' AND (
              (? AND s.session=? AND old.conversation_id=current.conversation_id AND (k.task_id IS NULL OR k.scope_key=?))
              OR (k.scope_key=? AND old.task_id IN (SELECT task_id FROM inherited_tasks WHERE conversation_id=current.conversation_id))
            )""",
            (client, task_id, resumed, session, scope_key, scope_key),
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


def _resumed_reads(store, task_id, ids):
    """Find exact reads first cited on a later turn, never a new delivery.

    The session fingerprint covers the document versions, selection, client
    command, permissions and skill. Old clients without it keep the existing
    audited-citation path only. Recheck the actual text in the scoped RAG.
    """
    if not ids:
        return []
    with store.connect() as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='client_session_scopes'"
        ).fetchone():
            return []
        rows = db.execute(
            """SELECT e.task_id AS source_task_id, t.task_id AS citing_task_id,
                      e.chunk_id, e.start, e.end, e.text_hash
               FROM research_tasks t
               JOIN client_session_scopes k ON k.task_id=t.task_id AND k.resumed=1
               JOIN client_task_sessions now ON now.task_id=t.task_id
               JOIN research_tasks old ON old.conversation_id=t.conversation_id
                    AND old.rowid<t.rowid AND old.status='completed'
               JOIN client_task_sessions s ON s.task_id=old.task_id
                    AND s.client=now.client AND s.session=now.session
               JOIN client_session_scopes prior ON prior.task_id=old.task_id AND prior.scope_key=k.scope_key
               JOIN client_evidence e ON e.task_id=old.task_id
               JOIN task_deliveries d ON d.task_id=e.task_id AND d.chunk_id=e.chunk_id
                    AND d.start=e.start AND d.end=e.end
               WHERE t.task_id=? ORDER BY old.rowid""",
            (task_id,),
        )
        return [row for row in rows if row["chunk_id"] in ids]


def audit_client_result(result, task_id, rag, store):
    from thesis_research.agent import CHUNK_ID_PATTERN, audit_agent_result

    ids = set(CHUNK_ID_PATTERN.findall(result)) - set(store.read_ids(task_id))
    return audit_agent_result(
        result,
        task_id,
        rag,
        store,
        resumed_receipts=_resumed_reads(store, task_id, ids),
    )
