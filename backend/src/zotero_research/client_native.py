"""Native client session settings. Approval requests always go back to the user."""

from typing import Callable

from .client_process import ClientError

FOLLOW = "follow"
FULL = {"danger-full-access", "turbo", "bypassPermissions", "fullAccess"}
MODES = {
    "codex": ("user", "auto_review", "danger-full-access"),
    "antigravity": ("request-review", "turbo"),
    "claude": (
        "default",
        "acceptEdits",
        "plan",
        "auto",
        "dontAsk",
        "bypassPermissions",
    ),
    "deepseek": ("read-only", "workspace-write", "danger-full-access"),
    "workbuddy": ("default-sandbox", "fullAccess"),
}


def choices(kind):
    return (FOLLOW, *MODES[kind])


def selected(kind, value):
    if value in choices(kind):
        return value
    # The previous "full" authorized some research actions only. It was
    # never consent to switch off the client's file or command sandbox.
    if value in ("full", "task", "native", "auto", "ask"):
        if value == "ask":
            return {
                "codex": "user",
                "antigravity": "request-review",
                "claude": "default",
                "deepseek": "workspace-write",
                "workbuddy": "default-sandbox",
            }[kind]
        return FOLLOW
    raise ClientError("该客户端未提供这个权限选项，请检查客户端直连设置。")


class Forward:
    """Protocol translations may format the question, never answer it."""

    mode = "forward"
    metadata_only = False
    browser_access = None
    refused: Callable[[dict], bool] | None = None

    def choose(self, ask, request, **_):
        return ask(request)["option"]


def codex_options(mode):
    if mode == FOLLOW:
        return {}
    if mode == "danger-full-access":
        return {"sandbox": mode, "approvalPolicy": "never"}
    if mode not in ("user", "auto_review"):
        raise ClientError("未知 Codex 权限模式。")
    return {
        "sandbox": "workspace-write",
        "approvalPolicy": "on-request",
        "approvalsReviewer": mode,
    }


def verify_codex(response, options):
    for key, expected in options.items():
        actual = response.get(key)
        if key == "sandbox" and isinstance(actual, dict):
            actual = {
                "workspaceWrite": "workspace-write",
                "dangerFullAccess": "danger-full-access",
            }.get(str(actual.get("type")), actual.get("type"))
        if actual != expected:
            raise ClientError(
                "Codex 回报的权限与选择不一致，请检查客户端的策略和版本。"
            )


def stream_flags(kind, mode):
    if mode == FOLLOW:
        return []
    if mode not in MODES[kind]:
        raise ClientError("客户端未提供这个权限选项。")
    # WorkBuddy's desktop composer calls the standard sandbox preset
    # bypassPermissions. fullAccess is a separate native profile.
    return [
        "--permission-mode",
        "bypassPermissions" if mode == "default-sandbox" else mode,
    ]
