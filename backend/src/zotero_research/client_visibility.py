"""Client-specific session recording without changing the user's own conversations."""

import hashlib
import json
from pathlib import Path

from .paths import atomic_json


def agy_profile(cwd: Path) -> str:
    # Antigravity's ACP option takes an application directory name under its
    # normal Gemini root. Never copy credentials or change global settings.
    identity = str(cwd.parent.parent.resolve()).encode("utf-8")
    return "afr-zotero-" + hashlib.sha256(identity).hexdigest()[:20]


def harness_patch(cwd: Path) -> str:
    # DSH's native ACP profile accepts an id-based YAML overlay. JSON is a
    # YAML subset. Only the session store moves, never its account or plugins.
    private = cwd.parent.parent / "private-client-history" / "deepseek"
    private.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = private / "storage.yml"
    target = private / "sessions"
    atomic_json(
        path, [{"id": "session-persistence-jsonl", "config": {"root": str(target)}}]
    )
    return str(path)


def stream_args(session: str, *, resume: bool, visible: bool) -> list[str]:
    if not visible:
        # A no-persistence run must never load the user's native history.
        return ["--no-session-persistence", "--session-id", session]
    return ["--resume" if resume else "--session-id", session]


def private_context(store, conversation, client, session):
    """Restore only public messages from this exact no-persistence conversation.

    Filter on the session already validated by the workspace. Private drafts,
    tool inputs, queued or failed turns, and messages from other users, clients,
    permission revisions and skills never enter this history.
    """
    if not session:
        return ""
    with store.connect() as db:
        rows = db.execute(
            """SELECT substr(t.question,1,2200),substr(t.result,1,14000)
            FROM research_tasks t JOIN client_task_sessions s USING(task_id)
            WHERE t.conversation_id=? AND t.status='completed'
              AND s.client=? AND s.session=?
            ORDER BY t.rowid DESC LIMIT 8""",
            (conversation, client, session),
        ).fetchall()
    turns = []
    budget = 32000
    for question, answer in rows:
        if not question or not answer:
            continue
        text = json.dumps({"question": question, "answer": answer}, ensure_ascii=False)
        if len(text) > budget:
            break
        turns.append(text)
        budget -= len(text)
    if not turns:
        return ""
    return "\n".join(reversed(turns))
