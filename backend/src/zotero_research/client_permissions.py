"""Apply the saved client policy to each request. Legacy grants last one turn."""

from dataclasses import dataclass, field
import json
from typing import Callable

from .client_process import ClientError
from .client_actions import Action
from .tool_contracts import validate_arguments

Ask = Callable[[dict], dict]
CHOICES = [{"id": "allow", "label": "允许本次"}, {"id": "reject", "label": "拒绝"}]
MODES = ("ask", "auto", "full")
LEGACY_MODES = ("native", "task")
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


def requires_review(*records: dict) -> bool:
    """Respect explicit client review flags on the request and its metadata."""
    for record in records:
        for data in (record, record.get("_meta", {})):
            if not isinstance(data, dict) or any(
                data.get(key)
                for key in (
                    "codex_strict_auto_review",
                    "codex_sensitive_action",
                    "codex_requires_user_input",
                    "requiresUserInput",
                    "requiresHumanApproval",
                    "isSensitive",
                    "requires_user_input",
                    "requires_human_approval",
                    "is_sensitive",
                )
            ):
                return True
    return False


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
    _grants: set[tuple[str, ...]] = field(default_factory=set, init=False)

    def choose(
        self,
        ask: Ask,
        request: dict,
        *,
        read_once: str | None = None,
        native_read: bool = False,
        action: Action | None = None,
        once: str | None = None,
        context: tuple[str, ...] = (),
    ) -> str:
        """Return a native one-shot choice. Never send a private option to a client."""
        options = request["options"]
        ids = [o["id"] for o in options]
        # The adapter supplies an unambiguous one-shot response only for actions
        # the client delegated to us. Never persist a rule in the client itself.
        if self.mode in ("auto", "full"):
            if read_once and ids.count(read_once) == 1:
                return read_once
            if once and ids.count(once) == 1 and (action or self.mode == "full"):
                return once
        grant = None
        if action:
            request = {**request, "title": action.title, "action": action.target}
            if (
                self.mode == "task"
                and once
                and ids.count(once) == 1
                and "task_similar" not in ids
                and not read_once
            ):
                grant = (*context, *action.scope)
                if grant in self._grants:
                    return once
                pos = ids.index(once) + 1
                request["options"] = [
                    *options[:pos],
                    {"id": "task_similar", "label": "本轮允许同类操作"},
                    *options[pos:],
                ]
                request["scope_note"] = action.note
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
        if choice == "task_similar" and grant and once:
            self._grants.add(grant)
            return once
        if choice == "task_reads" and remember and read_once:
            self._reads = True
            return read_once
        if ids.count(choice) != 1:
            raise ClientError("客户端回答无效。")
        return choice
