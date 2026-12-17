"""Codex app-server wire decisions using synthetic, non-executing requests."""

import pytest

from zotero_research.client_interaction import codex_request
from zotero_research.client_permissions import TurnPermissions
from zotero_research.client_process import ClientError
from zotero_research.codex_approval import (
    ACCESS_NOTE,
    ONCE_NOTE,
    REVIEW_NOTE,
    UNKNOWN_NOTE,
)

ORIGIN = "https://search.example.org"


def origin_request(**meta):
    return {
        "method": "mcpServer/elicitation/request",
        "params": {
            "serverName": "cua_repl",
            "mode": "form",
            "message": "Allow Codex to use Google Chrome?",
            "requestedSchema": {"type": "object", "properties": {}},
            "_meta": {
                "codex_approval_kind": "browser_auth",
                "persist": ["session", "always"],
                "tool_name": "access_browser_origin",
                "tool_params": {"origin": ORIGIN},
                **meta,
            },
        },
    }


def command_request(**params):
    return {
        "method": "item/commandExecution/requestApproval",
        "params": {
            "command": 'open "https://search.example.org/find?q=paper"',
            "availableDecisions": ["accept", "acceptForSession", "decline", "cancel"],
            **params,
        },
    }


def answer(msg, choice, *, mode="full", items=None, policy=None):
    requests = []

    def ask(request):
        requests.append(request)
        return {"option": choice}

    reply = codex_request(msg, ask, items or {}, policy or TurnPermissions(mode))
    assert len(requests) == 1
    return reply["result"], requests[0]


def ids(prompt):
    return [option["id"] for option in prompt["options"]]


@pytest.mark.parametrize("mode", ["ask", "auto", "full", "native", "task"])
@pytest.mark.parametrize("kind", ["browser_auth", "mcp_tool_call"])
@pytest.mark.parametrize("missing", ["serverName", "tool_name", "tool_params"])
def test_display_data_cannot_supply_missing_identity(mode, kind, missing):
    msg = origin_request(
        codex_approval_kind=kind, origin=ORIGIN, tool_params_display={"origin": ORIGIN}
    )
    params = msg["params"]
    del (params if missing == "serverName" else params["_meta"])[missing]
    result, prompt = answer(msg, "allow", mode=mode)
    assert result == {"action": "accept"}
    assert ids(prompt) == ["allow", "reject", "cancel"]
    assert prompt["access_request"] is True
    assert prompt["scope_note"] == UNKNOWN_NOTE
    with pytest.raises(ClientError):
        answer(msg, "session", mode=mode)


@pytest.mark.parametrize("kind", ["browser_auth", "mcp_tool_call"])
@pytest.mark.parametrize("environment", [None, "local"])
def test_verified_origin_gets_one_shot_only_in_full(kind, environment):
    msg = origin_request(codex_approval_kind=kind)
    msg["params"]["environmentId"] = environment

    def unexpected(_):
        pytest.fail("verified origin requires no further prompt in full mode")

    assert codex_request(msg, unexpected, {}, TurnPermissions("full")) == {
        "result": {"action": "accept"}
    }
    result, _ = answer(msg, "reject", mode="auto")
    assert result == {"action": "decline"}


@pytest.mark.parametrize("environment", [None, "local", "remote", "", False])
@pytest.mark.parametrize("kind", ["origin", "command", "library"])
def test_local_environment_alias_applies_to_all_supported_approvals(environment, kind):
    if kind == "origin":
        msg = origin_request()
    elif kind == "command":
        msg = command_request(command="curl -I https://example.org")
    else:
        msg = origin_request(
            codex_approval_kind="mcp_tool_call",
            tool_name="library_search",
            tool_params={"query": "linguistics"},
            tool_annotations={"readOnlyHint": True},
        )
        msg["params"]["serverName"] = "agent_for_research"
    msg["params"]["environmentId"] = environment
    seen = []

    def ask(request):
        seen.append(request)
        return {"option": "reject"}

    response = codex_request(msg, ask, {}, TurnPermissions("full"))["result"]
    assert bool(seen) is (environment not in (None, "local"))
    key = "decision" if kind == "command" else "action"
    assert response[key] == ("decline" if seen else "accept")


@pytest.mark.parametrize("persist", ["session", ["session", "always"]])
@pytest.mark.parametrize("mode", ["ask", "auto"])
def test_origin_native_session_requires_explicit_choice_and_is_not_cached(
    persist, mode
):
    msg = origin_request(persist=persist)
    policy = TurnPermissions(mode)
    result, prompt = answer(msg, "session", policy=policy)
    assert result == {"action": "accept", "_meta": {"persist": "session"}}
    assert prompt["action"] == ORIGIN and prompt["scope_note"] == ACCESS_NOTE
    assert ids(prompt) == ["allow", "session", "reject", "cancel"]
    result, _ = answer(msg, "reject", policy=policy)
    assert result == {"action": "decline"}


@pytest.mark.parametrize(
    "persist", [None, "always", ["session", "session"], [True, "session"]]
)
def test_one_shot_note_when_no_unambiguous_session_is_offered(persist):
    _, prompt = answer(origin_request(persist=persist), "allow", mode="ask")
    assert prompt["scope_note"] == ONCE_NOTE
    assert "session" not in ids(prompt)


@pytest.mark.parametrize(
    "changes",
    [
        {"tool_name": "js", "tool_params": {"code": "doSomething()"}},
        {"connector_id": "unknown"},
        {"origin": "https://other.example.org"},
        {"tool_params": {"origin": ORIGIN + "/path"}},
        {"tool_params": {"origin": ORIGIN, "script": "doSomething()"}},
        {"tool_params": {"origin": "http://localhost"}},
        {"tool_annotations": {"destructiveHint": True}},
        {"tool_annotations": []},
        {"requiresHumanApproval": True},
        {"additionalPermissions": {"network": {"enabled": True}}},
        {"codex_strict_auto_review": True},
        {"codex_sensitive_action": True},
    ],
)
@pytest.mark.parametrize("kind", ["browser_auth", "mcp_tool_call"])
def test_full_cannot_expand_site_access_to_unknown_or_sensitive_operations(
    kind, changes
):
    msg = origin_request(codex_approval_kind=kind, **changes)
    result, prompt = answer(msg, "reject")
    assert result == {"action": "decline"}
    assert ids(prompt) == ["allow", "reject", "cancel"]
    assert prompt["scope_note"] in (UNKNOWN_NOTE, REVIEW_NOTE)


def test_top_level_and_prior_item_restrictions_survive_merge():
    msg = origin_request()
    msg["_meta"] = {"requiresHumanApproval": True}
    _, prompt = answer(msg, "reject")
    assert prompt["scope_note"] == REVIEW_NOTE
    msg = command_request(itemId="cmd", _meta={"isSensitive": False})
    result, prompt = answer(
        msg, "reject", items={"cmd": {"_meta": {"isSensitive": True}}}
    )
    assert result == {"decision": "decline"}
    assert "session" not in ids(prompt)


@pytest.mark.parametrize("request_type", [origin_request, command_request])
def test_retry_cannot_evade_refusal_by_dropping_review_flags(request_type):
    msg = request_type()
    msg["params"]["requiresHumanApproval"] = True
    _, prompt = answer(msg, "reject")
    policy = TurnPermissions("full")
    policy.refused = lambda retry: retry["_operation"] == prompt["_operation"]
    msg["params"].pop("requiresHumanApproval")
    msg["params"]["message"] = "Reworded request"
    _, retry = answer(msg, "reject", policy=policy)
    assert retry["_operation"] == prompt["_operation"]


@pytest.mark.parametrize(
    "change",
    [
        {"additionalPermissions": {}},
        {"kind": "writeStdin"},
        {"command": "arbitrary shell script"},
        {"command": ["not", "a", "string"]},
        {"grantRoot": "/tmp"},
        {"tool_annotations": {"destructiveHint": True}},
        {"availableDecisions": ["accept", "accept", "acceptForSession", "decline"]},
    ],
)
def test_command_scope_must_be_concrete_and_unambiguous(change):
    result, prompt = answer(command_request(**change), "reject")
    assert result == {"decision": "decline"}
    assert "session" not in ids(prompt)
    assert not prompt.get("access_request")


def test_command_session_maps_to_decision_and_permission_request_never_escalates():
    result, _ = answer(command_request(), "session", mode="ask")
    assert result == {"decision": "acceptForSession"}
    msg = command_request(permissions={"network": {"enabled": True}})
    msg["method"] = "item/permissions/requestApproval"
    result, prompt = answer(msg, "allow")
    assert result == {"permissions": msg["params"]["permissions"], "scope": "turn"}
    assert ids(prompt) == ["allow", "reject"]


def test_unrecognized_approval_and_real_questions_remain_manual_input():
    msg = origin_request(codex_approval_kind="unknown")
    _, prompt = answer(msg, "cancel")
    assert ids(prompt) == ["submit", "cancel"]
    assert not prompt.get("access_request")
    msg = origin_request()
    msg["params"]["requestedSchema"]["properties"]["city"] = {"type": "string"}
    _, prompt = answer(msg, "cancel")
    assert prompt["questions"][0]["id"] == "city"
    assert not prompt.get("access_request")
