"""Ephemeral, task-scoped client questions; no answer is granted by default."""

from copy import deepcopy
import hashlib
import json
import math
import threading
import time
import uuid
from typing import Callable

from .client_process import ClientCancelled, ClientError


def _prompt_key(request: dict) -> bytes:
    # For negative decisions and repeat hints ONLY. No positive decision is
    # ever inferred from display text, or carried to another turn.
    detail = request.get("detail")
    if isinstance(detail, str):
        try:
            detail = json.loads(detail)
        except ValueError:
            pass
    if isinstance(detail, dict):
        detail = {
            k: v
            for k, v in detail.items()
            if k not in {"toolCallId", "itemId", "requestId", "approvalId", "turnId"}
        }
    key = request.get(
        "_operation",
        [request.get("title"), request.get("action"), detail, request.get("questions")],
    )
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).digest()


class TurnDecisions:
    """A denial is final for this operation in one turn. A grant is not cached."""

    def __init__(self):
        self._counts: dict[bytes, int] = {}
        self._declined: dict[bytes, int] = {}

    def refused(self, request: dict) -> bool:
        return bool(self._declined) and _prompt_key(request) in self._declined

    def ask(
        self,
        prompt: Callable[[dict], dict],
        request: dict,
    ) -> dict:
        if "questions" in request:
            return prompt(request)
        key = _prompt_key(request)
        request = {k: v for k, v in request.items() if k != "_operation"}
        count = self._counts[key] = self._counts.get(key, 0) + 1
        # Native ACP option IDs are opaque. Even an ID named "reject" could
        # mean allow. On a retry send only our own cancellation, never its ID.
        refused = request.get("denial_ids", ["reject"])
        if key in self._declined:
            self._declined[key] += 1
            if self._declined[key] > 2:
                raise ClientError(
                    "客户端重复请求同一权限，已停止本轮任务。请检查客户端授权设置后重试。"
                )
            ids = [option["id"] for option in request["options"]]
            # Codex command cancellation can interrupt the entire turn. Use
            # decline there, and cancel individual ACP or elicitation requests.
            if "cancel" in ids and (
                "denial_ids" in request
                or request.get("access_request")
                or "reject" not in ids
            ):
                choice = "cancel"
            elif "reject" in refused and "reject" in ids:
                choice = "reject"
            else:
                raise ClientCancelled()
            return {"option": choice, "answers": {}}
        if count > 1:
            request = {
                **request,
                "repeat": True,
                "repeat_count": count,
            }
        answer = prompt(request)
        if answer["option"] == "cancel" or answer["option"] in refused:
            self._declined[key] = 0
        return answer


class ClientRequests:
    def __init__(self):
        self.condition = threading.Condition()
        self.pending: dict[str, dict] = {}

    def current(self, task_id: str) -> dict | None:
        with self.condition:
            item = self.pending.get(task_id)
            if (
                not item
                or item["answer"] is not None
                or item["cancelled"].is_set()
                or time.monotonic() >= item["deadline"]
            ):
                return None
            return deepcopy(item["request"])

    def defer(self, task_id: str, cancelled: threading.Event, request: dict):
        """Present a non-blocking question while the native turn keeps running."""
        item = self._open(task_id, cancelled, request)

        def poll(*, close=False):
            with self.condition:
                if self.pending.get(task_id) is not item:
                    return None
                expired = cancelled.is_set() or time.monotonic() >= item["deadline"]
                if close or expired or item["answer"] is not None:
                    self.pending.pop(task_id)
                return None if expired else item["answer"]

        return poll

    def _open(self, task_id, cancelled, request):
        item = {
            "request": deepcopy(request) | {"id": uuid.uuid4().hex},
            "answer": None,
            "cancelled": cancelled,
            "deadline": time.monotonic() + 1800,
        }
        with self.condition:
            if task_id in self.pending:
                raise ClientError("客户端已有待处理的问题。")
            self.pending[task_id] = item
        return item

    def ask(
        self,
        task_id: str,
        cancelled: threading.Event,
        request: dict,
        *,
        check: Callable[[], None] | None = None,
    ) -> dict:
        item = self._open(task_id, cancelled, request)
        deadline = item["deadline"]
        with self.condition:
            try:
                while True:
                    if cancelled.is_set():
                        raise ClientCancelled()
                    if check:
                        check()
                    if time.monotonic() >= deadline:
                        raise ClientError("客户端问题等待超时，请重试。")
                    if item["answer"] is not None:
                        return item["answer"]
                    self.condition.wait(0.1)
            finally:
                self.pending.pop(task_id, None)

    def answer(self, task_id: str, request_id: str, answer: dict) -> None:
        with self.condition:
            item = self.pending.get(task_id)
            if (
                not item
                or item["cancelled"].is_set()
                or time.monotonic() >= item["deadline"]
                or item["request"]["id"] != request_id
                or item["answer"] is not None
            ):
                raise KeyError("客户端问题已结束。")
            request = item["request"]
            options = [o["id"] for o in request.get("options", [])]
            choice = answer.get("option")
            values = answer.get("answers", {})
            if (
                not isinstance(choice, str)
                or options.count(choice) != 1
                or not isinstance(values, dict)
            ):
                raise ValueError("客户端回答无效。")
            fields = {q["id"]: q for q in request.get("questions", [])}
            if set(values) - fields.keys():
                raise ValueError("客户端回答包含未知问题。")
            if choice not in {"reject", "cancel"}:
                for key, field in fields.items():
                    value = values.get(key, "")
                    if not isinstance(value, str) or len(value) > 30000:
                        raise ValueError("客户端回答无效或过长。")
                    if field.get("required", True) and not value.strip():
                        raise ValueError("请先回答客户端的问题。")
                    if value.strip():
                        try:
                            kind = field.get("type", "string")
                            if kind == "integer":
                                int(value)
                            elif kind == "number":
                                if not math.isfinite(float(value)):
                                    raise ValueError()
                            elif kind == "boolean" and value.lower() not in {
                                "true",
                                "false",
                            }:
                                raise ValueError()
                            elif kind in {"json", "object", "array"}:
                                parsed = json.loads(value)
                                if kind == "object" and not isinstance(parsed, dict):
                                    raise ValueError()
                                if kind == "array" and not isinstance(parsed, list):
                                    raise ValueError()
                            if field.get("strict_options") and value not in {
                                option["label"] for option in field.get("options", [])
                            }:
                                raise ValueError()
                        except (ValueError, TypeError):
                            raise ValueError("客户端回答格式无效，请重试。") from None
            item["answer"] = {
                "option": choice,
                "answers": {} if choice in {"reject", "cancel"} else deepcopy(values),
            }
            self.condition.notify_all()
