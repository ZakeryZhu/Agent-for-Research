"""Ephemeral, task-scoped client questions; no answer is granted by default."""

from copy import deepcopy
import json
import math
import threading
import time
import uuid

from .client_process import ClientCancelled, ClientError


class ClientRequests:
    def __init__(self):
        self.condition = threading.Condition()
        self.pending: dict[str, dict] = {}

    def current(self, task_id: str) -> dict | None:
        with self.condition:
            item = self.pending.get(task_id)
            return (
                deepcopy(item["request"]) if item and item["answer"] is None else None
            )

    def ask(self, task_id: str, cancelled: threading.Event, request: dict) -> dict:
        request = deepcopy(request) | {"id": uuid.uuid4().hex}
        item = {"request": request, "answer": None}
        deadline = time.monotonic() + 1800
        with self.condition:
            if task_id in self.pending:
                raise ClientError("客户端已有待处理的问题。")
            self.pending[task_id] = item
            try:
                while item["answer"] is None:
                    if cancelled.is_set():
                        raise ClientCancelled()
                    if time.monotonic() >= deadline:
                        raise ClientError("客户端问题等待超时，请重试。")
                    self.condition.wait(0.1)
                if cancelled.is_set():
                    raise ClientCancelled()
                return item["answer"]
            finally:
                self.pending.pop(task_id, None)

    def answer(self, task_id: str, request_id: str, answer: dict) -> None:
        with self.condition:
            item = self.pending.get(task_id)
            if (
                not item
                or item["request"]["id"] != request_id
                or item["answer"] is not None
            ):
                raise KeyError("客户端问题已结束。")
            request = item["request"]
            options = {o["id"] for o in request.get("options", [])}
            choice = answer.get("option")
            values = answer.get("answers", {})
            if (
                not isinstance(choice, str)
                or choice not in options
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
            item["answer"] = {"option": choice, "answers": deepcopy(values)}
            self.condition.notify_all()
