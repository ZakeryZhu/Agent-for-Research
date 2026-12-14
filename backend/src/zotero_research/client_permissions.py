"""Approval choices belong to one client task, never to the profile or chat."""

from dataclasses import dataclass, field
import json
from typing import Callable

from .client_process import ClientError
from .tool_contracts import validate_arguments

Ask = Callable[[dict], dict]
CHOICES = [{"id": "allow", "label": "允许本次"}, {"id": "reject", "label": "拒绝"}]
MODES = ("native", "ask", "task")
# New tools must be reviewed before they can inherit a read grant.
READ_TOOLS = frozenset(
    {
        "library_status",
        "library_list",
        "library_search",
        "document_read",
        "chunk_read",
        "citation_get",
    }
)


def summary(value) -> str:
    return (
        value
        if isinstance(value, str)
        else json.dumps(value, ensure_ascii=False, indent=2)
    )


def verified_read(tool, arguments) -> bool:
    if (
        not isinstance(tool, str)
        or tool not in READ_TOOLS
        or not isinstance(arguments, dict)
    ):
        return False
    try:
        validate_arguments(tool, arguments)
    except ValueError:
        return False
    return True


@dataclass
class TurnPermissions:
    mode: str = "native"
    _reads: bool = field(default=False, init=False)

    def choose(
        self,
        ask: Ask,
        request: dict,
        *,
        read_once: str | None = None,
        native_read: bool = False,
    ) -> str:
        """Reuse only a verified research read and only as a one-shot decision."""
        options = request["options"]
        ids = [o["id"] for o in options]
        scoped = bool(read_once and ids.count(read_once) == 1)
        remember = scoped and self.mode == "task" and "task_reads" not in ids
        if (
            read_once
            and scoped
            and ((self.mode == "native" and native_read) or (remember and self._reads))
        ):
            return read_once
        if remember:
            request = {
                **request,
                "scope_note": "仅本轮任务可重复使用六个只读文献工具，范围限于已授权文献。",
                "options": [
                    options[0],
                    {"id": "task_reads", "label": "本轮允许只读文献工具"},
                    *options[1:],
                ],
            }
        choice = ask(request)["option"]
        if choice == "task_reads" and remember and read_once:
            self._reads = True
            return read_once
        if ids.count(choice) != 1:
            raise ClientError("客户端回答无效。")
        return choice
