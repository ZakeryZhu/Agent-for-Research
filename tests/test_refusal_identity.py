"""Refusals survive changes in client presentation, never replace user choices."""

from copy import deepcopy

import pytest

from zotero_research.client_interaction import (
    acp_permission,
    claude_request,
    codex_request,
)
from zotero_research.client_permissions import TurnPermissions, refusal_arguments
from zotero_research.client_requests import TurnDecisions


@pytest.fixture
def turn():
    prompts = []
    decisions = TurnDecisions()
    policy = TurnPermissions("full")
    policy.refused = decisions.refused

    def refuse(prompt):
        assert "_operation" not in prompt
        prompts.append(prompt)
        return {"option": "reject"}

    return policy, lambda request: decisions.ask(refuse, request), prompts


def acp(turn, call):
    policy, ask, _ = turn
    params = {
        "toolCall": call,
        "options": [
            {"optionId": "allow", "kind": "allow_once"},
            {"optionId": "reject", "kind": "reject_once"},
        ],
    }
    return acp_permission(params, ask, {}, policy)["result"]["outcome"]


@pytest.mark.parametrize(
    "review",
    [
        {"requiresConfirmation": True},
        {"destructiveHint": True},
        {"_meta": {"toolAnnotations": {"readOnlyHint": False}}},
        {"annotations": {"requiresUserConfirmation": True}},
    ],
)
@pytest.mark.parametrize("client", ["claude", "acp", "codex"])
def test_refusal_survives_review_marker_removal(turn, client, review):
    policy, ask, prompts = turn

    def search(query, flags):
        args = {"query": query, **flags}
        if client == "claude":
            request = {
                "subtype": "can_use_tool",
                "tool_name": "WebSearch",
                "input": args,
            }
            result = claude_request({"request": request}, ask, policy)
            return result["response"]["response"]["behavior"]
        if client == "acp":
            result = acp(turn, {"kind": "search", "name": "WebSearch", "args": args})
            return result.get("optionId", result["outcome"])
        params = {
            "mode": "form",
            "requestedSchema": {"type": "object", "properties": {}},
            "serverName": "agent_for_research",
            "_meta": {
                "codex_approval_kind": "mcp_tool_call",
                "tool_name": "library_search",
                "tool_params": args,
                "tool_annotations": {"readOnlyHint": True},
            },
        }
        msg = {"method": "mcpServer/elicitation/request", "params": params}
        return codex_request(msg, ask, {}, policy)["result"]["action"]

    assert search("water", review) in ("decline", "deny", "reject")
    assert search("water", {}) in ("cancel", "cancelled", "deny")
    assert search("soil", {}) in ("accept", "allow")
    assert len(prompts) == 1


@pytest.mark.parametrize("wrapped_first", [False, True])
@pytest.mark.parametrize(
    "title",
    [
        "agent_for_research: library_status",
        "agent_for_research/library_status",
        "mcp__agent_for_research__library_status",
    ],
)
def test_acp_negative_choice_applies_to_both_research_encodings(
    turn, wrapped_first, title
):
    wrapped = {
        "name": "call_mcp_tool",
        "title": "MCP Tool library_status",
        "args": {
            "ServerName": "agent_for_research",
            "ToolName": "library_status",
            "Arguments": {},
        },
    }
    qualified = {"title": title, "rawInput": {}}
    first, second = (wrapped, qualified) if wrapped_first else (qualified, wrapped)
    assert acp(turn, {**first, "requiresHumanApproval": True})["optionId"] == "reject"
    assert acp(turn, second) == {"outcome": "cancelled"}
    assert len(turn[2]) == 1
    other_server = {**wrapped, "args": {**wrapped["args"], "ServerName": "other"}}
    assert acp(turn, other_server)["optionId"] == "reject"
    assert len(turn[2]) == 2
    assert (
        acp(turn, {"title": "agent_for_research: library_list", "rawInput": {}})[
            "optionId"
        ]
        == "allow"
    )


def test_refusal_key_preserves_business_fields_and_does_not_modify_native_input():
    original = {
        "query": "water",
        "payload": {"requiresConfirmation": True},
        "_meta": {
            "destination": "example.org",
            "annotations": {"destructiveHint": True},
        },
        "requiresConfirmation": True,
    }
    wire = deepcopy(original)
    assert refusal_arguments(wire) == {
        "query": "water",
        "payload": {"requiresConfirmation": True},
        "_meta": {"destination": "example.org"},
    }
    assert wire == original
