"""Reuse measured input sizes only for an identical, append-only wire prefix.

Hashes and numeric usage are persisted, never prompts or credentials. This is
input accounting, not a provider cache estimate and not a history rewrite.
"""

import hashlib
import json
import math


def digest(value):
    return hashlib.sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode()
    ).hexdigest()


def signatures(messages):
    return [
        digest(
            dict(
                role=m.type,
                content=m.content,
                tools=getattr(m, "tool_calls", []),
                call=getattr(m, "tool_call_id", None),
                name=getattr(m, "name", None),
                extra=m.additional_kwargs,
            )
        )
        for m in messages
    ]


class InputAnchor:
    def __init__(self, store, task_id, identity):
        self.store, self.task_id, self.identity = store, task_id, identity
        task = store.get_task(task_id) or {}
        self.conversation = task.get("conversation_id")
        with store.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS conversation_input_anchors (
                conversation_id TEXT, identity TEXT, schema_hash TEXT, task_id TEXT,
                hashes_json TEXT NOT NULL, input_tokens INTEGER NOT NULL,
                PRIMARY KEY(conversation_id,identity,schema_hash))""")
            self.saved = (
                {
                    r["schema_hash"]: dict(r)
                    for r in db.execute(
                        "SELECT * FROM conversation_input_anchors WHERE conversation_id=? AND identity=?",
                        (self.conversation, identity),
                    )
                }
                if self.conversation
                else {}
            )
        self.last_diagnostics = None

    def schema(self, model):
        kwargs = getattr(model, "kwargs", {})
        return digest(
            {
                key: kwargs.get(key)
                for key in (
                    "tools",
                    "tool_choice",
                    "functions",
                    "response_format",
                    "parallel_tool_calls",
                )
            }
        )

    def estimate(self, messages, model, estimator, fallback):
        self.last_diagnostics = None
        saved = self.saved.get(self.schema(model)) if model is not None else None
        if not saved or not messages:
            return fallback
        old = json.loads(saved["hashes_json"])
        if (
            not old
            or len(messages) < len(old)
            or signatures(messages[: len(old)]) != old
        ):
            return fallback
        # Keep the established 15% margin on provider-measured prefix tokens;
        # new material still uses the conservative, model-specific estimator.
        extra = max(
            0, estimator.messages(messages[len(old) :]) - estimator.messages([])
        )
        measured = math.ceil(saved["input_tokens"] * 1.15) + extra
        self.last_diagnostics = dict(
            method="measured_prefix_plus_estimated_append",
            prefix_tokens=saved["input_tokens"],
            prefix_messages=len(old),
            appended_estimate=extra,
            margin=0.15,
            unanchored_estimate=fallback,
        )
        return min(fallback, measured)

    def observe(self, messages, model, input_tokens):
        if not self.conversation or type(input_tokens) is not int or input_tokens <= 0:
            return
        key = self.schema(model)
        row = dict(
            conversation_id=self.conversation,
            identity=self.identity,
            schema_hash=key,
            task_id=self.task_id,
            hashes_json=json.dumps(signatures(messages)),
            input_tokens=input_tokens,
        )
        with self.store.connect() as db:
            db.execute(
                """INSERT INTO conversation_input_anchors VALUES(
                :conversation_id,:identity,:schema_hash,:task_id,:hashes_json,:input_tokens)
                ON CONFLICT(conversation_id,identity,schema_hash) DO UPDATE SET
                task_id=excluded.task_id,hashes_json=excluded.hashes_json,input_tokens=excluded.input_tokens""",
                row,
            )
        self.saved[key] = row
