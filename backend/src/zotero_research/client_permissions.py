"""Apply the saved client policy to each request. Legacy grants last one turn."""

from dataclasses import dataclass, field
import json
from typing import Callable

from .client_process import ClientError
from .client_actions import Action
from .tool_contracts import CITATION_TOOLS, PUBLIC_PAPER, validate_arguments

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
        # Explicit citation questions only. The backend checks the live scope and
        # bounds every argument. No arbitrary URL, write or browser command.
        *CITATION_TOOLS,
        PUBLIC_PAPER.name,
    }
)


def summary(value) -> str:
    return (
        value
        if isinstance(value, str)
        else json.dumps(value, ensure_ascii=False, indent=2)
    )


_REVIEW = frozenset(
    {
        "codex_strict_auto_review",
        "codex_sensitive_action",
        "codex_requires_user_input",
        "requiresUserInput",
        "requires_user_input",
        "requiresHumanApproval",
        "requires_human_approval",
        "requiresConfirmation",
        "requires_confirmation",
        "isSensitive",
        "is_sensitive",
        "destructiveHint",
        "destructive_hint",
        "dangerouslyDisableSandbox",
        "requiresUserConfirmation",
        "requires_user_confirmation",
    }
)
_EXPANSION = frozenset(
    {
        "additionalPermissions",
        "additional_permissions",
        "grantRoot",
        "grant_root",
        "networkApprovalContext",
        "proposedNetworkPolicyAmendments",
    }
)


def requires_review(*records: dict) -> bool:
    """A restrictive flag on any layer wins over a read hint on another."""
    pending = list(records)
    while pending:
        data = pending.pop()
        if not isinstance(data, dict):
            return True
        if any(data.get(k, False) is not False for k in _REVIEW):
            return True
        if any(
            data.get(k, True) is not True for k in ("readOnlyHint", "read_only_hint")
        ):
            return True
        if any(data.get(k) is not None for k in _EXPANSION):
            return True
        for name in ("_meta", "annotations", "tool_annotations", "toolAnnotations"):
            if name in data:
                pending.append(data[name])
    return False


def refusal_arguments(arguments):
    """Drop review markers for matching refusals only, never for authorization."""
    if not isinstance(arguments, dict):
        return arguments
    result = {}
    for key, value in arguments.items():
        if key in _REVIEW or key in ("readOnlyHint", "read_only_hint"):
            continue
        # Only recurse through protocol metadata. Nested business arguments
        # (even ones named like review flags) must retain their wire values.
        if key in (
            "_meta",
            "annotations",
            "tool_annotations",
            "toolAnnotations",
        ) and isinstance(value, dict):
            value = refusal_arguments(value)
            if not value:
                continue
        result[key] = value
    return result


def verified_read(tool, arguments) -> bool:
    if (
        not isinstance(tool, str)
        or tool not in READ_TOOLS
        or not isinstance(arguments, dict)
    ):
        return False
    try:
        validate_arguments(tool, arguments)
        if tool == PUBLIC_PAPER.name:
            from .public_pdf import public_url

            return bool(public_url(arguments["url"]))
    except ValueError:
        return False
    return True


@dataclass
class TurnPermissions:
    mode: str = "native"
    metadata_only: bool = field(default=False, kw_only=True)
    # Only the workspace can read or record an explicit profile-level grant.
    browser_access: Callable[[str, bool], bool] | None = None
    refused: Callable[[dict], bool] | None = field(default=None, init=False)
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
        # An earlier refusal also covers a retry stripped of review flags.
        if self.refused and self.refused(request):
            return ask(request)["option"]
        # The adapter supplies an unambiguous one-shot response only for actions
        # the client delegated to us. Never persist a rule in the client itself.
        if self.mode in ("auto", "full"):
            if read_once and ids.count(read_once) == 1:
                return read_once
            if (
                once
                and ids.count(once) == 1
                and action
                and (
                    self.mode == "full"
                    or action.scope[0]
                    in {
                        "search",
                        "WebFetch",
                        "web_fetch",
                        "read_url_content",
                        "process_status",
                    }
                )
            ):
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
