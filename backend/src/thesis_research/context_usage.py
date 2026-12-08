"""Small, read-only projection of the latest main-model request's occupancy.

Task usage is cumulative billing, not context occupancy. Auxiliary prompts
(summaries, reranking, citation repair) must never reset this indicator.
"""

import json
from typing import TypeGuard


def _count(value: object) -> TypeGuard[int]:
    return type(value) is int and 0 <= value <= 100_000_000


class ContextUsage:
    def __init__(self, task_id):
        self.task_id = task_id
        self.model = {}
        self.value = None
        self.kind = None

    def accept(self, event):
        d = event.get("details") or {}
        if event.get("action") == "范围快照":
            main = d.get("roles", {}).get("main", {})
            # Deliberate allow-list: never send credentials or source contents.
            self.model = {
                k: main.get(k)
                for k in (
                    "id",
                    "model",
                    "model_choice",
                    "provider",
                    "base_url",
                    "api_protocol",
                    "tokenizer_encoding",
                )
            }
            return False
        kind = d.get("kind")
        if kind not in {"main", "final"}:
            return False
        if event.get("action") == "请求输入压力":
            window, prompt = d.get("W"), d.get("P")
            if not (_count(window) and window > 0 and _count(prompt)):
                return False
            self.kind = kind
            self.value = dict(
                task_id=self.task_id,
                model=self.model,
                window_tokens=window,
                input_tokens=prompt,
                output_tokens=None,
                basis="estimate",
                trigger_tokens=d.get("T"),
                output_reserve=d.get("O"),
            )
        elif event.get("action") == "模型调用" and self.value and kind == self.kind:
            usage = d.get("usage") or {}
            prompt, output = usage.get("input_tokens"), usage.get("output_tokens")
            window = self.value["window_tokens"]
            if not (
                _count(prompt)
                and _count(output)
                and _count(window)
                and prompt + output <= window
            ):
                return False
            self.value = self.value | dict(
                input_tokens=prompt, output_tokens=output, basis="provider"
            )
        else:
            return False
        self.value = self.value | dict(event_id=event.get("event_id", 0))
        return True


def conversation_context_usage(store, conversation):
    """Read only metrics for the latest main request, not all history/tool text."""
    with store.connect() as conn:
        latest = conn.execute(
            """SELECT e.task_id FROM task_events e
            JOIN research_tasks t ON t.task_id=e.task_id
            WHERE t.conversation_id=? AND e.action='请求输入压力'
              AND json_extract(e.details_json,'$.kind') IN ('main','final')
            ORDER BY e.event_id DESC LIMIT 1""",
            (conversation,),
        ).fetchone()
        if not latest:
            return None
        rows = conn.execute(
            """SELECT event_id,action,details_json FROM task_events
            WHERE task_id=? AND action IN ('范围快照','请求输入压力','模型调用')
            ORDER BY event_id""",
            (latest["task_id"],),
        ).fetchall()
    state = ContextUsage(latest["task_id"])
    for row in rows:
        state.accept(dict(row) | {"details": json.loads(row["details_json"])})
    return state.value
