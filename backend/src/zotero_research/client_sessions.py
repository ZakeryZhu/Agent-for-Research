"""Persistent mapping between Zotero conversations and native client sessions."""

import hashlib
import json
from pathlib import Path
import sqlite3

from .client_process import ClientError


class Sessions:
    def __init__(self, directory: Path):
        self.path = directory / "client-sessions.sqlite3"
        with sqlite3.connect(self.path) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS sessions(conversation TEXT,client TEXT,scope TEXT,session TEXT,PRIMARY KEY(conversation,client))"
            )

    def is_archived(self, session):
        with sqlite3.connect(self.path) as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='auto_archived'"
            ).fetchone():
                return False
            return bool(
                db.execute(
                    "SELECT 1 FROM auto_archived WHERE session=?", (session,)
                ).fetchone()
            )

    def mark_archived(self, session, archived):
        with sqlite3.connect(self.path) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS auto_archived(session TEXT PRIMARY KEY)"
            )
            if archived:
                db.execute("INSERT OR IGNORE INTO auto_archived VALUES(?)", (session,))
            else:
                db.execute("DELETE FROM auto_archived WHERE session=?", (session,))

    def get(self, conversation, client, scope):
        with sqlite3.connect(self.path) as db:
            row = db.execute(
                "SELECT session FROM sessions WHERE conversation=? AND client=? AND scope=?",
                (conversation, client, scope),
            ).fetchone()
        return row[0] if row else None

    def save(self, conversation, client, scope, session):
        if (
            not isinstance(session, str)
            or not 1 <= len(session) <= 300
            or any(ord(c) < 32 for c in session)
        ):
            raise ClientError("客户端返回了无效的会话标识。")
        with sqlite3.connect(self.path) as db:
            db.execute(
                "INSERT OR REPLACE INTO sessions VALUES(?,?,?,?)",
                (conversation, client, scope, session),
            )


def session_key(command, expected, skill_prompt):
    session_scope = ["direct-native-v1", command, expected]
    if skill_prompt:
        session_scope.append(skill_prompt)
    return hashlib.sha256(json.dumps(session_scope).encode()).hexdigest()
