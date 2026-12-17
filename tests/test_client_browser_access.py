"""Computer Use app consent is distinct from site access and from running JavaScript."""

import sys
import pytest

from test_client_interaction import wait_request
from test_client_workspace import client_runtime as client_runtime, ask, finish
from test_research_tools import literature as literature
from zotero_research import client_settings, client_workspace
from zotero_research.client_interaction import codex_request
from zotero_research.client_permissions import TurnPermissions
from zotero_research.client_process import ClientError


def challenge(app="chrome.exe", n=1, server="node_repl", environment=None):
    name = client_settings.BROWSER_APPS[app]
    return {
        "id": n,
        "method": "mcpServer/elicitation/request",
        "params": {
            "threadId": "session",
            "turnId": "turn-" + str(n),
            "serverName": server,
            "environmentId": environment,
            "mode": "form",
            "_meta": {
                "callId": "call-" + str(n),
                "codex_approval_kind": "mcp_tool_call",
                "connector_id": "computer-use",
                "connector_name": "Computer Use",
                "riskLevel": "high",
                "persist": ["session", "always"],
                "tool_params": {"app": app},
                "tool_params_display": [
                    {"display_name": "App", "name": "app", "value": name}
                ],
                "x-codex-turn-metadata": {"node_repl_auto_review_required": True},
            },
            "message": f"Allow Codex to use {name}?",
            "requestedSchema": {"type": "object", "properties": {}},
        },
    }


def invoke(policy, prompt, message=None):
    return codex_request(message or challenge(), prompt, {}, policy)["result"]


def unexpected(*args):
    pytest.fail("Unexpected grant or prompt")


def permissions(directory, kind="codex", path=sys.executable):
    row = client_settings.read(directory)["clients"][kind]
    scope = client_settings.permission_scope(row)

    def store(app, remember):
        return client_settings.browser_access(
            directory, kind, path, scope, app, remember
        )

    return TurnPermissions(row["permission_mode"], browser_access=store)


def choose(option):
    def answer(request):
        assert option in {o["id"] for o in request["options"]}
        return {"option": option}

    return answer


@pytest.mark.parametrize("mode", ["ask", "auto", "full", "task", "native"])
@pytest.mark.parametrize("browser", list(client_settings.BROWSER_APPS))
@pytest.mark.parametrize("server", ["node_repl", "cua_repl"])
@pytest.mark.parametrize("environment", [None, "local"])
def test_explicit_browser_grant_survives_reopen_and_is_individually_revocable(
    tmp_path, mode, browser, server, environment
):
    def update(**payload):
        return client_settings.save(tmp_path, {"clients": {"codex": payload}})[
            "clients"
        ]["codex"]

    row = update(permission_mode=mode, confirm_full_access=True)
    policy = permissions(tmp_path)
    req = challenge(browser, server=server, environment=environment)
    assert invoke(policy, choose("allow"), req) == {"action": "accept"}
    assert invoke(policy, choose("session"), req) == {
        "action": "accept",
        "_meta": {"persist": "session"},
    }
    assert invoke(policy, choose("remember_browser"), req) == {"action": "accept"}
    assert update(model="other-model")["allowed_browsers"] == {
        browser: client_settings.BROWSER_APPS[browser]
    }
    for i in range(2, 14):
        assert invoke(
            permissions(tmp_path),
            unexpected,
            challenge(browser, i, server, environment),
        ) == {"action": "accept"}
    other = "msedge.exe" if browser != "msedge.exe" else "chrome.exe"
    assert invoke(policy, choose("remember_browser"), challenge(other)) == {
        "action": "accept"
    }
    assert invoke(
        permissions(tmp_path, path="another-binary"), choose("reject"), req
    ) == {"action": "decline"}
    for kind in ("claude", "antigravity", "deepseek"):
        assert not permissions(tmp_path, kind).browser_access(browser, False)
    saved = update(
        revoke_browser=browser, expected_permission_revision=row["permission_revision"]
    )
    assert list(saved["allowed_browsers"]) == [other]
    with pytest.raises(ClientError, match="已更改"):
        invoke(policy, unexpected, req)
    with pytest.raises(ClientError, match="其他窗口"):
        update(
            revoke_browser=other,
            expected_permission_revision=row["permission_revision"],
        )
    update(
        browser_grants={browser: sys.executable}, allowed_browsers={browser: "Injected"}
    )
    assert invoke(permissions(tmp_path), choose("reject"), req) == {"action": "decline"}
    assert invoke(permissions(tmp_path), unexpected, challenge(other)) == {
        "action": "accept"
    }
    assert not update(enabled=False)["allowed_browsers"]


@pytest.mark.parametrize(
    "change",
    [
        {"serverName": "unrelated"},
        {"environmentId": "remote"},
        {"threadId": None},
        {"turnId": ""},
        {"requiresHumanApproval": True},
        {"message": "Allow Codex to use Microsoft Edge?"},
        {"command": "delete"},
        {"_meta": {"tool_name": "js"}},
        {"_meta": {"connector_id": "spoof"}},
        {"_meta": {"connector_name": "Other"}},
        {"_meta": {"callId": None}},
        {"_meta": {"tool_params": {"app": "chrome.exe", "script": "arbitrary"}}},
        {"_meta": {"tool_params": {"app": "msedge.exe"}}},
        {"_meta": {"tool_params": {"app": "malware/chrome.exe"}}},
        {"_meta": {"tool_params_display": []}},
        {"_meta": {"codex_sensitive_action": True}},
        {"_meta": {"codex_strict_auto_review": True}},
        {"_meta": {"x-codex-turn-metadata": {"requiresUserInput": True}}},
        {"_meta": {"origin": "https://example.org"}},
        {"_meta": {"persist": ["always", "always"]}},
        {"_meta": {"persist": []}},
        {"_meta": {"persist": None}},
        {"_meta": {"persist": ["session", {}]}},
        {"_meta": {"riskLevel": "critical"}},
    ],
)
@pytest.mark.parametrize("server", ["node_repl", "cua_repl"])
@pytest.mark.parametrize("environment", [None, "local"])
def test_unverified_requests_never_use_or_offer_a_stored_grant(
    change, server, environment
):
    req = challenge(server=server, environment=environment)
    if "_meta" in change:
        req["params"]["_meta"].update(change["_meta"])
    else:
        req["params"].update(change)

    def reject(request):
        assert {o["id"] for o in request["options"]} == {"allow", "reject", "cancel"}
        return {"option": "reject"}

    assert invoke(TurnPermissions("full", browser_access=unexpected), reject, req) == {
        "action": "decline"
    }


def test_client_offers_only_session():
    req = challenge()
    req["params"]["_meta"]["persist"] = ["session"]
    policy = TurnPermissions("full", browser_access=unexpected)
    assert invoke(policy, choose("session"), req)["_meta"] == {"persist": "session"}
    with pytest.raises(ClientError):
        invoke(policy, lambda _: {"option": "remember_browser"}, req)


def test_grant_is_shared_by_local_browser_transports_only(tmp_path):
    policy = permissions(tmp_path)
    invoke(
        policy,
        choose("remember_browser"),
        challenge(server="cua_repl", environment="local"),
    )
    for server in ("cua_repl", "node_repl"):
        for environment in (None, "local"):
            assert invoke(
                permissions(tmp_path),
                unexpected,
                challenge(server=server, environment=environment),
            ) == {"action": "accept"}
        for environment in ("remote", "", "local-other", False, 0):
            assert invoke(
                permissions(tmp_path),
                choose("reject"),
                challenge(server=server, environment=environment),
            ) == {"action": "decline"}


def test_approval_broker_multiple_calls_conversations_and_revoke(
    client_runtime, monkeypatch
):
    rt, _ = client_runtime
    replies = []

    def runner(turn):
        for n in range(6):
            result = invoke(turn.permissions, turn.ask, challenge(n=n))
            replies.append(result)
            if result["action"] != "accept":
                break
        return "completed"

    monkeypatch.setitem(client_workspace.RUNNERS, "codex", runner)
    broker = rt.chat.client_requests
    cid = rt.store.create_conversation()
    first = ask(rt, cid)
    ui = wait_request(broker, first)
    assert {o["id"] for o in ui["options"]} == {
        "allow",
        "session",
        "remember_browser",
        "reject",
        "cancel",
    }
    assert ui["action"] == "Google Chrome"
    broker.answer(first, ui["id"], {"option": "remember_browser"})
    assert finish(rt, first)["status"] == "completed"
    for conversation in (cid, rt.store.create_conversation()):
        assert finish(rt, ask(rt, conversation))["status"] == "completed"
    assert replies == [{"action": "accept"}] * 18
    saved = client_settings.public(rt.directory)["clients"]["codex"]
    assert saved["allowed_browsers"] == {"chrome.exe": "Google Chrome"}
    client_settings.save(
        rt.directory,
        {
            "clients": {
                "codex": {
                    "revoke_browser": "chrome.exe",
                    "expected_permission_revision": saved["permission_revision"],
                }
            }
        },
    )
    last = ask(rt, cid)
    again = wait_request(broker, last)
    broker.answer(last, again["id"], {"option": "reject"})
    assert finish(rt, last)["status"] == "completed"
    assert replies[-1] == {"action": "decline"}
