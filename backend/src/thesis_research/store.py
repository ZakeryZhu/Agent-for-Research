from __future__ import annotations

import json
import re
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .streaming import UNCONFIRMED_ANSWER_REASONS


SCHEMA = """
PRAGMA foreign_keys=ON;
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS conversations (
  conversation_id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS research_tasks (
  task_id TEXT PRIMARY KEY,
  question TEXT NOT NULL,
  mode TEXT NOT NULL CHECK(mode IN ('RAG','AGENT')),
  route_reason TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('running','completed','stalled','budget_exhausted','failed')),
  end_reason TEXT,
  result TEXT,
  model TEXT,
  conversation_id TEXT,
  task_kind TEXT,
  client_run_json TEXT,
  prompt_tokens INTEGER NOT NULL DEFAULT 0,
  completion_tokens INTEGER NOT NULL DEFAULT 0,
  memory_prompt_tokens INTEGER NOT NULL DEFAULT 0,
  memory_completion_tokens INTEGER NOT NULL DEFAULT 0,
  tool_calls INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS read_chunks (
  task_id TEXT NOT NULL REFERENCES research_tasks(task_id) ON DELETE CASCADE,
  chunk_id TEXT NOT NULL,
  first_read_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY(task_id,chunk_id)
);
CREATE TABLE IF NOT EXISTS evidence (
  evidence_id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL REFERENCES research_tasks(task_id) ON DELETE CASCADE,
  chunk_id TEXT NOT NULL,
  relevance TEXT NOT NULL,
  nature TEXT NOT NULL CHECK(nature IN ('direct_author_statement','agent_inference','hypothesis')),
  verification TEXT NOT NULL CHECK(verification IN ('chunk_matched','pdf_review_needed','rejected')),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(task_id,chunk_id,relevance)
);
CREATE TABLE IF NOT EXISTS chat_messages (
  message_id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL REFERENCES research_tasks(task_id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK(role IN ('user','assistant')),
  content TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS conversation_messages (
  message_id INTEGER PRIMARY KEY AUTOINCREMENT,
  conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK(role IN ('user','assistant')),
  content TEXT NOT NULL,
  display_content TEXT,
  context_text TEXT,
  task_id TEXT REFERENCES research_tasks(task_id) ON DELETE SET NULL,
  source_chunk_ids_json TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS conversation_forks (
  conversation_id TEXT PRIMARY KEY REFERENCES conversations ON DELETE CASCADE,
  parent_id TEXT NOT NULL REFERENCES conversations,
  message_id INTEGER NOT NULL REFERENCES conversation_messages,
  request_id TEXT NOT NULL,
  UNIQUE(parent_id,request_id)
);
CREATE TABLE IF NOT EXISTS inherited_messages (
  conversation_id TEXT NOT NULL REFERENCES conversation_forks ON DELETE CASCADE,
  message_id INTEGER NOT NULL REFERENCES conversation_messages,
  context_json TEXT,
  PRIMARY KEY(conversation_id,message_id)
);
CREATE VIEW IF NOT EXISTS inherited_tasks AS
  SELECT h.conversation_id,m.task_id,h.message_id
    FROM inherited_messages h JOIN conversation_messages m USING(message_id)
    WHERE m.role='assistant' AND m.task_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS task_events (
  event_id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL REFERENCES research_tasks(task_id) ON DELETE CASCADE,
  phase TEXT NOT NULL,
  action TEXT NOT NULL,
  details_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_research_tasks_created ON research_tasks(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_task_events_task ON task_events(task_id,event_id);
CREATE INDEX IF NOT EXISTS idx_conversation_messages ON conversation_messages(conversation_id,message_id);
CREATE INDEX IF NOT EXISTS idx_conversations_updated ON conversations(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_read_chunks_chunk ON read_chunks(chunk_id);
CREATE INDEX IF NOT EXISTS idx_evidence_chunk ON evidence(chunk_id);
CREATE TABLE IF NOT EXISTS research_memories (
  memory_id TEXT PRIMARY KEY,
  namespace TEXT NOT NULL,
  topic TEXT NOT NULL,
  content TEXT NOT NULL,
  memory_type TEXT NOT NULL,
  status TEXT NOT NULL,
  claim_origin TEXT NOT NULL,
  source_chunk_ids_json TEXT NOT NULL DEFAULT '[]',
  source_conversation_id TEXT,
  source_task_id TEXT,
  source_message_ids_json TEXT NOT NULL DEFAULT '[]',
  version INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS research_memory_revisions (
  revision_id INTEGER PRIMARY KEY AUTOINCREMENT,
  memory_id TEXT NOT NULL REFERENCES research_memories(memory_id),
  version INTEGER NOT NULL,
  snapshot_json TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(memory_id,version)
);
CREATE TABLE IF NOT EXISTS memory_embeddings (
  memory_key TEXT PRIMARY KEY,
  model_id TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  vector_json TEXT NOT NULL,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS task_contexts (
  task_id TEXT PRIMARY KEY REFERENCES research_tasks(task_id) ON DELETE CASCADE,
  context_json TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS task_intents (
  task_id TEXT PRIMARY KEY REFERENCES research_tasks(task_id) ON DELETE CASCADE,
  conversation_id TEXT,
  intent_json TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_task_intents_conversation ON task_intents(conversation_id);
CREATE VIRTUAL TABLE IF NOT EXISTS conversation_memory_fts USING fts5(message_id UNINDEXED, content, tokenize='trigram');
CREATE VIRTUAL TABLE IF NOT EXISTS research_memory_fts USING fts5(memory_id UNINDEXED, content, tokenize='trigram');
CREATE INDEX IF NOT EXISTS idx_research_memories_namespace ON research_memories(namespace,updated_at);
"""


class ResearchStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            columns = {
                row[1] for row in conn.execute("PRAGMA table_info(research_tasks)")
            }
            if "conversation_id" not in columns:
                conn.execute(
                    "ALTER TABLE research_tasks ADD COLUMN conversation_id TEXT"
                )
            if "task_kind" not in columns:
                conn.execute("ALTER TABLE research_tasks ADD COLUMN task_kind TEXT")
            if "client_run_json" not in columns:
                conn.execute(
                    "ALTER TABLE research_tasks ADD COLUMN client_run_json TEXT"
                )
            if "memory_prompt_tokens" not in columns:
                conn.execute(
                    "ALTER TABLE research_tasks ADD COLUMN memory_prompt_tokens INTEGER NOT NULL DEFAULT 0"
                )
            if "memory_completion_tokens" not in columns:
                conn.execute(
                    "ALTER TABLE research_tasks ADD COLUMN memory_completion_tokens INTEGER NOT NULL DEFAULT 0"
                )
            message_columns = {
                row[1]
                for row in conn.execute("PRAGMA table_info(conversation_messages)")
            }
            for name, definition in [
                ("quote_json", "TEXT"),
                ("request_id", "TEXT"),
                ("stream_seq", "INTEGER NOT NULL DEFAULT 0"),
            ]:
                if name not in message_columns:
                    conn.execute(
                        f"ALTER TABLE conversation_messages ADD COLUMN {name} {definition}"
                    )
            conversation_columns = {
                row[1] for row in conn.execute("PRAGMA table_info(conversations)")
            }
            if "archived_at" not in conversation_columns:
                conn.execute("ALTER TABLE conversations ADD COLUMN archived_at TEXT")
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_chat_request ON conversation_messages(conversation_id,request_id) WHERE request_id IS NOT NULL"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tasks_conversation ON research_tasks(conversation_id,created_at)"
            )
            conn.execute("DROP TRIGGER IF EXISTS trg_conversation_memory_fts_insert")
            conn.execute("DROP TRIGGER IF EXISTS trg_research_memory_fts_insert")
            conn.execute("DROP TRIGGER IF EXISTS trg_research_memory_fts_update")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def create_task(
        self,
        question: str,
        mode: str,
        route_reason: str,
        model: str,
        conversation_id: str | None = None,
    ) -> str:
        task_id = f"research_{uuid.uuid4().hex[:16]}"
        stored_mode = "RAG" if mode in {"EXPLAIN", "ROUTER_FAILED"} else mode
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO research_tasks(task_id,question,mode,route_reason,status,model,conversation_id,task_kind) VALUES(?,?,?,?,?,?,?,?)",
                (
                    task_id,
                    question,
                    stored_mode,
                    route_reason,
                    "running",
                    model,
                    conversation_id,
                    mode,
                ),
            )
            conn.execute(
                "INSERT INTO chat_messages(task_id,role,content) VALUES(?,?,?)",
                (task_id, "user", question),
            )
        return task_id

    def finish_task(
        self, task_id: str, status: str, end_reason: str, result: str
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE research_tasks SET status=?,end_reason=?,result=?,updated_at=CURRENT_TIMESTAMP WHERE task_id=?",
                (status, end_reason, result, task_id),
            )
            conn.execute(
                "INSERT INTO chat_messages(task_id,role,content) VALUES(?,?,?)",
                (task_id, "assistant", result),
            )

    def mark_running(self, task_id: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE research_tasks SET status='running',end_reason=NULL,updated_at=CURRENT_TIMESTAMP WHERE task_id=?",
                (task_id,),
            )

    def usage(
        self, task_id: str, *, prompt: int = 0, completion: int = 0, tools: int = 0
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE research_tasks SET prompt_tokens=prompt_tokens+?,completion_tokens=completion_tokens+?,tool_calls=tool_calls+?,updated_at=CURRENT_TIMESTAMP WHERE task_id=?",
                (max(0, prompt), max(0, completion), max(0, tools), task_id),
            )

    def memory_usage(
        self, task_id: str, *, prompt: int = 0, completion: int = 0
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE research_tasks SET prompt_tokens=prompt_tokens+?,completion_tokens=completion_tokens+?,memory_prompt_tokens=memory_prompt_tokens+?,memory_completion_tokens=memory_completion_tokens+?,updated_at=CURRENT_TIMESTAMP WHERE task_id=?",
                (
                    max(0, prompt),
                    max(0, completion),
                    max(0, prompt),
                    max(0, completion),
                    task_id,
                ),
            )

    def get_task_context(self, task_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT context_json FROM task_contexts WHERE task_id=?", (task_id,)
            ).fetchone()
        return json.loads(row[0]) if row else None

    def save_task_context(self, task_id: str, context: dict[str, Any]) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO task_contexts(task_id,context_json) VALUES(?,?)",
                (task_id, json.dumps(context, ensure_ascii=False)),
            )

    def reserve_tool_call(self, task_id: str, limit: int) -> bool:
        with self.connect() as conn:
            cursor = conn.execute(
                "UPDATE research_tasks SET tool_calls=tool_calls+1,updated_at=CURRENT_TIMESTAMP "
                "WHERE task_id=? AND tool_calls<? AND status='running'",
                (task_id, limit),
            )
            return cursor.rowcount == 1

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM research_tasks WHERE task_id=?", (task_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_tasks(self, limit: int = 30) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM research_tasks ORDER BY created_at DESC,task_id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def messages(self, task_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT role,content,created_at FROM chat_messages WHERE task_id=? ORDER BY message_id",
                (task_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def create_conversation(self, title: str = "新聊天") -> str:
        conversation_id = f"conv_{uuid.uuid4().hex[:16]}"
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO conversations(conversation_id,title) VALUES(?,?)",
                (conversation_id, title.strip() or "新聊天"),
            )
        return conversation_id

    def fork_conversation(self, parent, message_id, request_id, prefix):
        """Snapshot membership, not the tasks. Archives retain the referenced messages."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute(
                "SELECT conversation_id,message_id FROM conversation_forks WHERE parent_id=? AND request_id=?",
                (parent, request_id),
            ).fetchone()
            if prior:
                if prior[1] != message_id:
                    raise ValueError("分支请求与所选回答不匹配。")
                return prior[0]
            source = db.execute(
                """SELECT c.title FROM conversations c
                JOIN conversation_messages m ON m.message_id=?
                JOIN research_tasks t ON m.task_id=t.task_id
                WHERE c.conversation_id=? AND c.archived_at IS NULL
                AND (m.conversation_id=c.conversation_id OR EXISTS (
                    SELECT 1 FROM inherited_messages h WHERE h.conversation_id=c.conversation_id
                    AND h.message_id=m.message_id))
                AND m.role='assistant' AND t.status='completed' AND length(trim(m.content))>0""",
                (message_id, parent),
            ).fetchone()
            if not source:
                raise ValueError("请选择当前会话中已完成的回答。")
            cid = f"conv_{uuid.uuid4().hex[:16]}"
            title = f"{prefix} · {source[0]}"[:150]
            db.execute(
                "INSERT INTO conversations(conversation_id,title) VALUES(?,?)",
                (cid, title),
            )
            db.execute(
                "INSERT INTO conversation_forks VALUES(?,?,?,?)",
                (cid, parent, message_id, request_id),
            )
            db.execute(
                """INSERT INTO inherited_messages(conversation_id,message_id,context_json)
                SELECT ?,message_id,NULL FROM conversation_messages WHERE conversation_id=? AND message_id<=?
                UNION ALL SELECT ?,message_id,context_json FROM inherited_messages WHERE conversation_id=? AND message_id<=?""",
                (cid, parent, message_id, cid, parent, message_id),
            )
        return cid

    def history_owner(self, conversation, task):
        """Read-only drill-down. Stop/approve/stream still require an owned task."""
        with self.connect() as db:
            row = db.execute(
                """SELECT t.conversation_id FROM inherited_tasks h JOIN research_tasks t USING(task_id)
                WHERE h.conversation_id=? AND h.task_id=? AND t.status!='running'""",
                (conversation, task),
            ).fetchone()
        return row[0] if row else conversation

    def get_conversation(self, conversation_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM conversations WHERE conversation_id=?",
                (conversation_id,),
            ).fetchone()
        return dict(row) if row else None

    def list_conversations(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM conversations WHERE archived_at IS NULL ORDER BY updated_at DESC,conversation_id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def set_conversation_title_if_new(
        self, conversation_id: str, question: str
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE conversations SET title=?,updated_at=CURRENT_TIMESTAMP WHERE conversation_id=? AND title='新聊天'",
                (question.strip()[:50] or "新聊天", conversation_id),
            )

    def add_conversation_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        *,
        task_id: str | None = None,
        source_chunk_ids: list[str] | None = None,
        context_text: str | None = None,
        display_content: str | None = None,
    ) -> int:
        if role not in {"user", "assistant"}:
            raise ValueError("无效的聊天消息角色")
        with self.connect() as conn:
            if (
                conn.execute(
                    "SELECT 1 FROM conversations WHERE conversation_id=?",
                    (conversation_id,),
                ).fetchone()
                is None
            ):
                raise KeyError(conversation_id)
            cursor = conn.execute(
                """INSERT INTO conversation_messages(conversation_id,role,content,display_content,context_text,task_id,source_chunk_ids_json)
                VALUES(?,?,?,?,?,?,?)""",
                (
                    conversation_id,
                    role,
                    content,
                    display_content,
                    context_text,
                    task_id,
                    json.dumps(source_chunk_ids or [], ensure_ascii=False),
                ),
            )
            conn.execute(
                "UPDATE conversations SET updated_at=CURRENT_TIMESTAMP WHERE conversation_id=?",
                (conversation_id,),
            )
            assert cursor.lastrowid is not None, "INSERT did not return a message ID"
            return cursor.lastrowid

    def update_conversation_display(self, task_id: str, display_content: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE conversation_messages SET display_content=? WHERE task_id=? AND role='assistant'",
                (display_content, task_id),
            )

    def conversation_messages(self, conversation_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT * FROM conversation_messages WHERE conversation_id=? OR message_id IN
                (SELECT message_id FROM inherited_messages WHERE conversation_id=?) ORDER BY message_id""",
                (conversation_id, conversation_id),
            ).fetchall()
        return [
            dict(row) | {"source_chunk_ids": json.loads(row["source_chunk_ids_json"])}
            for row in rows
        ]

    def prepare_chat_turn(self, conversation_id, question, model, request_id, quote):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute(
                "SELECT 1 FROM conversations WHERE conversation_id=? AND archived_at IS NULL",
                (conversation_id,),
            ).fetchone():
                raise KeyError(conversation_id)
            old = conn.execute(
                """SELECT u.task_id,a.message_id FROM conversation_messages u
                JOIN conversation_messages a ON a.task_id=u.task_id AND a.role='assistant'
                WHERE u.conversation_id=? AND u.request_id=?""",
                (conversation_id, request_id),
            ).fetchone()
            if old:
                return old[0], old[1], False
            if conn.execute(
                "SELECT 1 FROM research_tasks WHERE conversation_id=? AND status='running'",
                (conversation_id,),
            ).fetchone():
                raise ValueError("此会话已有任务在运行。")
            task_id = f"research_{uuid.uuid4().hex[:16]}"
            conn.execute(
                """INSERT INTO research_tasks(task_id,question,mode,route_reason,status,model,conversation_id,task_kind)
                            VALUES(?,?,'AGENT','unified_agent','running',?,?,'AGENT')""",
                (task_id, question, model, conversation_id),
            )
            conn.execute(
                """INSERT INTO conversation_messages(conversation_id,role,content,task_id,context_text,quote_json,request_id)
                            VALUES(?,'user',?,?,?,?,?)""",
                (
                    conversation_id,
                    question,
                    task_id,
                    question,
                    json.dumps(quote, ensure_ascii=False) if quote else None,
                    request_id,
                ),
            )
            assistant = conn.execute(
                """INSERT INTO conversation_messages(conversation_id,role,content,task_id)
                                        VALUES(?,'assistant','',?)""",
                (conversation_id, task_id),
            ).lastrowid
            conn.execute(
                """UPDATE conversations SET title=CASE WHEN title='新聊天' THEN ? ELSE title END,
                         updated_at=CURRENT_TIMESTAMP WHERE conversation_id=?""",
                (question[:50], conversation_id),
            )
            return task_id, assistant, True

    def save_chat_snapshot(self, message_id, content):
        with self.connect() as conn:
            conn.execute(
                "UPDATE conversation_messages SET content=?,stream_seq=stream_seq+1 WHERE message_id=?",
                (content, message_id),
            )

    def finish_chat_turn(
        self, task_id, message_id, status, reason, answer, display, source_ids, context
    ):
        with self.connect() as conn:
            conn.execute(
                """UPDATE conversation_messages SET content=?,display_content=?,source_chunk_ids_json=?,
                context_text=?,stream_seq=stream_seq+1 WHERE message_id=? AND task_id=?""",
                (answer, display, json.dumps(source_ids), context, message_id, task_id),
            )
            conn.execute(
                "UPDATE research_tasks SET status=?,end_reason=?,result=?,updated_at=CURRENT_TIMESTAMP WHERE task_id=?",
                (status, reason, answer, task_id),
            )

    def recover_chat_snapshots(self):
        with self.connect() as conn:
            conn.execute("""UPDATE research_tasks AS t SET status='failed',end_reason='interrupted',
                result=(SELECT content FROM conversation_messages WHERE task_id=t.task_id AND role='assistant'),
                updated_at=CURRENT_TIMESTAMP WHERE status='running' AND EXISTS
                (SELECT 1 FROM conversation_messages WHERE task_id=t.task_id AND request_id IS NOT NULL)""")

    def manage_conversation(self, conversation_id, *, title=None, archive=False):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if archive:
                if conn.execute(
                    "SELECT 1 FROM research_tasks WHERE conversation_id=? AND status='running'",
                    (conversation_id,),
                ).fetchone():
                    raise ValueError("请先停止该会话的任务。")
                conn.execute(
                    "UPDATE conversations SET archived_at=CURRENT_TIMESTAMP WHERE conversation_id=?",
                    (conversation_id,),
                )
            elif title and title.strip():
                conn.execute(
                    "UPDATE conversations SET title=? WHERE conversation_id=? AND archived_at IS NULL",
                    (title.strip()[:150], conversation_id),
                )

    def latest_completed_turn(
        self, conversation_id: str, *, exclude_task_id: str
    ) -> dict[str, Any] | None:
        """Return the last full Q/A turn, preserving the display text of legacy RAG answers."""
        messages = [
            row
            for row in self.conversation_messages(conversation_id)
            if row.get("task_id") != exclude_task_id
        ]
        for answer in reversed(messages):
            if answer["role"] != "assistant" or not answer.get("task_id"):
                continue
            question = next(
                (
                    row
                    for row in reversed(messages)
                    if row["role"] == "user" and row.get("task_id") == answer["task_id"]
                ),
                None,
            )
            if question is None:
                continue
            task = self.get_task(answer["task_id"])
            if task and task["end_reason"] in UNCONFIRMED_ANSWER_REASONS:
                continue
            kind = (task or {}).get("task_kind") or (task or {}).get("mode")
            return {
                "memory_id": f"cm_{answer['message_id']}",
                "task_id": answer["task_id"],
                "question": question["content"],
                "answer": answer["display_content"]
                if kind == "RAG" and answer.get("display_content")
                else answer["content"],
                "source_chunk_ids": answer["source_chunk_ids"],
                "message_ids": [question["message_id"], answer["message_id"]],
                "created_at": answer["created_at"],
            }
        return None

    def conversation_tasks(self, conversation_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT t.* FROM research_tasks t WHERE t.conversation_id=? OR t.task_id IN
                (SELECT task_id FROM inherited_tasks WHERE conversation_id=?)
                ORDER BY (SELECT MIN(m.message_id) FROM conversation_messages m
                          WHERE m.task_id=t.task_id AND m.role='user'),t.created_at,t.task_id""",
                (conversation_id, conversation_id),
            ).fetchall()
        return [dict(row) for row in rows]

    def migrate_legacy_agent_chats(self) -> int:
        """Recover only old turns with both persisted user and assistant messages."""
        migrated = 0
        with self.connect() as conn:
            tasks = conn.execute(
                "SELECT task_id,question,created_at,updated_at FROM research_tasks "
                "WHERE conversation_id IS NULL AND mode='AGENT' AND result IS NOT NULL ORDER BY created_at"
            ).fetchall()
            for task in tasks:
                messages = conn.execute(
                    "SELECT role,content,created_at FROM chat_messages WHERE task_id=? ORDER BY message_id",
                    (task["task_id"],),
                ).fetchall()
                if len(messages) != 2 or [message["role"] for message in messages] != [
                    "user",
                    "assistant",
                ]:
                    continue
                conversation_id = "conv_legacy_" + task["task_id"].removeprefix(
                    "research_"
                )
                conn.execute(
                    "INSERT OR IGNORE INTO conversations(conversation_id,title,created_at,updated_at) VALUES(?,?,?,?)",
                    (
                        conversation_id,
                        task["question"][:50],
                        task["created_at"],
                        task["updated_at"],
                    ),
                )
                for message in messages:
                    source_ids = (
                        re.findall(r"doc_[0-9a-f]{16}_chunk_\d{4,}", message["content"])
                        if message["role"] == "assistant"
                        else []
                    )
                    conn.execute(
                        """INSERT INTO conversation_messages(
                        conversation_id,role,content,context_text,task_id,source_chunk_ids_json,created_at
                        ) VALUES(?,?,?,?,?,?,?)""",
                        (
                            conversation_id,
                            message["role"],
                            message["content"],
                            message["content"],
                            task["task_id"],
                            json.dumps(list(dict.fromkeys(source_ids))),
                            message["created_at"],
                        ),
                    )
                conn.execute(
                    "UPDATE research_tasks SET conversation_id=?,task_kind='AGENT' WHERE task_id=?",
                    (conversation_id, task["task_id"]),
                )
                migrated += 1
        return migrated

    def record_event(
        self,
        task_id: str,
        phase: str,
        action: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO task_events(task_id,phase,action,details_json) VALUES(?,?,?,?)",
                (task_id, phase, action, json.dumps(details or {}, ensure_ascii=False)),
            )

    def events(self, task_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT event_id,phase,action,details_json,created_at FROM task_events WHERE task_id=? ORDER BY event_id",
                (task_id,),
            ).fetchall()
        return [
            dict(row) | {"details": json.loads(row["details_json"])} for row in rows
        ]

    def record_read(self, task_id: str, chunk_id: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO read_chunks(task_id,chunk_id) VALUES(?,?)",
                (task_id, chunk_id),
            )

    def read_ids(self, task_id: str) -> list[str]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT chunk_id FROM read_chunks WHERE task_id=? ORDER BY first_read_at,chunk_id",
                (task_id,),
            ).fetchall()
        return [row[0] for row in rows]

    def add_evidence(
        self, task_id: str, chunk_id: str, relevance: str, nature: str, *, conn=None
    ) -> dict[str, Any]:
        from contextlib import nullcontext

        if nature not in {"direct_author_statement", "agent_inference", "hypothesis"}:
            raise ValueError("无效的证据性质")
        if not relevance.strip():
            raise ValueError("关联说明不能为空")
        evidence_id = f"ev_{uuid.uuid4().hex[:16]}"
        with self.connect() if conn is None else nullcontext(conn) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO evidence(evidence_id,task_id,chunk_id,relevance,nature,verification) VALUES(?,?,?,?,?,?)",
                (
                    evidence_id,
                    task_id,
                    chunk_id,
                    relevance.strip()[:2000],
                    nature,
                    "chunk_matched",
                ),
            )
            row = conn.execute(
                "SELECT * FROM evidence WHERE task_id=? AND chunk_id=? AND relevance=?",
                (task_id, chunk_id, relevance.strip()[:2000]),
            ).fetchone()
        return dict(row)

    def evidence(self, task_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM evidence WHERE task_id=? ORDER BY created_at,evidence_id",
                (task_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_research_memories(
        self, namespace: str = "default"
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM research_memories WHERE namespace=? ORDER BY updated_at DESC,memory_id",
                (namespace,),
            ).fetchall()
        return [
            dict(row)
            | {
                "source_chunk_ids": json.loads(row["source_chunk_ids_json"]),
                "source_message_ids": json.loads(row["source_message_ids_json"]),
            }
            for row in rows
        ]

    def save_research_memory(self, item: dict[str, Any]) -> tuple[str, str]:
        memory_id = item.get("memory_id") or f"rm_{uuid.uuid4().hex[:16]}"
        with self.connect() as conn:
            if not item.get("memory_id"):
                duplicate = conn.execute(
                    "SELECT memory_id FROM research_memories WHERE namespace=? AND topic=? AND content=? AND claim_origin=? LIMIT 1",
                    (
                        item["namespace"],
                        item["topic"],
                        item["content"],
                        item["claim_origin"],
                    ),
                ).fetchone()
                if duplicate:
                    return str(duplicate[0]), "unchanged"
            old = conn.execute(
                "SELECT * FROM research_memories WHERE memory_id=?", (memory_id,)
            ).fetchone()
            if old and old["namespace"] != item["namespace"]:
                raise ValueError("Research memory namespace mismatch")
            version = int(old["version"]) + 1 if old else 1
            action = "updated" if old else "created"
            values = (
                memory_id,
                item["namespace"],
                item["topic"],
                item["content"],
                item["memory_type"],
                item["status"],
                item["claim_origin"],
                json.dumps(item.get("source_chunk_ids", [])),
                item.get("source_conversation_id"),
                item.get("source_task_id"),
                json.dumps(item.get("source_message_ids", [])),
                version,
            )
            if old:
                conn.execute(
                    "UPDATE research_memories SET topic=?,content=?,memory_type=?,status=?,claim_origin=?,source_chunk_ids_json=?,source_conversation_id=?,source_task_id=?,source_message_ids_json=?,version=?,updated_at=CURRENT_TIMESTAMP WHERE memory_id=?",
                    values[2:] + (memory_id,),
                )
            else:
                conn.execute(
                    "INSERT INTO research_memories(memory_id,namespace,topic,content,memory_type,status,claim_origin,source_chunk_ids_json,source_conversation_id,source_task_id,source_message_ids_json,version) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    values,
                )
            conn.execute(
                "INSERT INTO research_memory_revisions(memory_id,version,snapshot_json) VALUES(?,?,?)",
                (
                    memory_id,
                    version,
                    json.dumps(
                        item | {"memory_id": memory_id, "version": version},
                        ensure_ascii=False,
                    ),
                ),
            )
        return memory_id, action

    def cached_memory_embeddings(
        self, keys: list[str], model_id: str
    ) -> dict[str, dict[str, Any]]:
        if not keys:
            return {}
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM memory_embeddings WHERE model_id=? AND memory_key IN ({','.join('?' for _ in keys)})",
                (model_id, *keys),
            ).fetchall()
        return {row["memory_key"]: dict(row) for row in rows}

    def cache_memory_embedding(
        self, key: str, model_id: str, content_hash: str, vector: list[float]
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO memory_embeddings(memory_key,model_id,content_hash,vector_json) VALUES(?,?,?,?) ON CONFLICT(memory_key) DO UPDATE SET model_id=excluded.model_id,content_hash=excluded.content_hash,vector_json=excluded.vector_json,updated_at=CURRENT_TIMESTAMP",
                (key, model_id, content_hash, json.dumps(vector)),
            )

    def historical_leads(
        self, question: str, *, exclude_task_id: str | None = None, limit: int = 5
    ) -> list[dict[str, Any]]:
        # Tiny private corpus: deterministic character-bigram ranking suffices and sends no history to a model.
        terms = set(re.findall(r"[\u4e00-\u9fff]{2}|[A-Za-z]{3,}", question.lower()))
        if not terms:
            return []
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT e.*,t.question,t.status AS task_status FROM evidence e
                JOIN research_tasks t USING(task_id) WHERE e.verification!='rejected' AND e.task_id!=?
                ORDER BY e.created_at DESC LIMIT 300""",
                (exclude_task_id or "",),
            ).fetchall()
        ranked = []
        for row in rows:
            item = dict(row)
            haystack = (item["relevance"] + " " + item["question"]).lower()
            score = sum(term in haystack for term in terms)
            if score:
                item["relevance_score"] = score
                ranked.append(item)
        return sorted(
            ranked, key=lambda item: (-item["relevance_score"], item["evidence_id"])
        )[:limit]
