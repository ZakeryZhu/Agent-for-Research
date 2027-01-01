"""Carry visible conversation text across permission changes, never native grants."""

import hashlib
import json


def identity(kind, command, cfg, skill_prompt):
    # All other changes (notably executable, skill, and public/private history)
    # stay isolated. The permission revision is intentionally absent here.
    return hashlib.sha256(
        json.dumps(
            [kind, command, cfg["executable"], cfg["show_thread"], skill_prompt]
        ).encode()
    ).hexdigest()


def register_turn(store, conversation, tid, history_key, policy_key):
    """Label the new turn without duplicating any conversation content."""
    with store.connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS client_context_keys(
            task_id TEXT PRIMARY KEY, history_key TEXT NOT NULL, policy_key TEXT NOT NULL)""")
        db.execute(
            "INSERT INTO client_context_keys VALUES (?,?,?)",
            (tid, history_key, policy_key),
        )


def context(store, conversation, tid, history_key, policy_key, *, resumed, ephemeral):
    if resumed and not ephemeral:
        return ""
    with store.connect() as db:
        rows = db.execute(
            """SELECT k.policy_key,t.status,t.end_reason,
            substr(t.question,1,2200),substr(t.result,1,14000)
            FROM research_tasks t JOIN client_context_keys k USING(task_id)
            WHERE t.conversation_id=? AND k.history_key=?
              AND t.rowid<(SELECT rowid FROM research_tasks WHERE task_id=?)
              AND (t.status='completed' OR t.end_reason='client_permission_changed')
            ORDER BY t.rowid DESC LIMIT 8""",
            (conversation, history_key, tid),
        ).fetchall()
    if not rows or (not resumed and rows[0][0] == policy_key):
        return ""
    # A non-persistent client receives its current session via private_context.
    # Only restore older permission epochs here, avoiding duplicate turns.
    history = []
    budget = 24000
    for i, (prior, state, reason, question, answer) in enumerate(rows):
        if prior == policy_key or not question:
            continue
        if state == "completed" and answer:
            item = {"question": question, "answer": answer}
        elif i == 0 and reason == "client_permission_changed":
            # No failed drafts, private tool output or approvals are replayed.
            item = {"unfinished_user_request": question}
        else:
            continue
        line = json.dumps(item, ensure_ascii=False)
        if len(line) > budget:
            break
        history.append(line)
        budget -= len(line)
    if not history:
        return ""
    return "\n".join(history)
