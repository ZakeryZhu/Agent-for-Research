"""Native Claude and ACP choices tested without running an external client."""

import threading

import pytest

from zotero_research.client_adapters import ClientTurn

from zotero_research.client_interaction import (
    acp_permission,
    claude_request,
    merge_acp_call,
)
from zotero_research.client_permissions import TurnPermissions
from zotero_research.client_process import ClientError


TOOL = "mcp__agent_for_research__library_status"
SESSION = {
    "type": "addRules",
    "rules": [{"toolName": TOOL}],
    "behavior": "allow",
    "destination": "session",
}
CLAUDE = {
    "subtype": "can_use_tool",
    "tool_name": TOOL,
    "input": {},
    "permission_suggestions": [SESSION],
}
ONCE = {"kind": "allow_once", "optionId": "ok-1"}
DENY = {"kind": "reject_once", "optionId": "no-2"}
ALWAYS = {"kind": "allow_always", "optionId": "ok-3"}
NEVER = {"kind": "reject_always", "optionId": "no-4"}
READ = {
    "name": "call_mcp_tool",
    "title": "MCP Tool library_status",
    "kind": "execute",
    "toolCallId": "call-1",
    "rawInput": {
        "ServerName": "agent_for_research",
        "ToolName": "library_status",
        "Arguments": {},
    },
}


def unexpected(_):
    pytest.fail("Unexpected approval request")


def claude(request, ask, mode="full", **envelope):
    return claude_request({"request": request, **envelope}, ask, TurnPermissions(mode))[
        "response"
    ]["response"]


def acp(call, ask, mode="full", *, previous=None, options=None, **params):
    return acp_permission(
        {
            "toolCall": call,
            "options": [ONCE, DENY, ALWAYS, NEVER] if options is None else options,
            **params,
        },
        ask,
        {"call-1": previous} if previous else {},
        TurnPermissions(mode),
    )["result"]["outcome"]


def deny(prompt):
    ids = [o["id"] for o in prompt["options"]]
    assert (
        "session" not in ids and "task_similar" not in ids and "task_reads" not in ids
    )
    if "no-2" in ids:
        assert prompt["denial_ids"] == ["no-2"]
        assert "no-4" not in ids and "ok-3" not in ids
        return {"option": "no-2"}
    assert "reject" in ids
    return {"option": "reject"}


@pytest.mark.parametrize("mode", ["auto", "full"])
def test_native_research_and_search_grants_never_save_rules(mode):
    for _ in range(2):
        for request in [
            CLAUDE,
            {
                "subtype": "can_use_tool",
                "tool_name": "WebSearch",
                "input": {"query": "water"},
            },
        ]:
            assert claude(request, unexpected, mode) == {
                "behavior": "allow",
                "updatedInput": request["input"],
            }
        for call in [
            READ,
            {"name": "search_web", "kind": "search", "args": {"Query": "water"}},
            {
                "title": "web_search",
                "kind": "other",
                "rawInput": {"queries": ["water"]},
            },
        ]:
            assert acp({"toolCallId": "call-1"}, unexpected, mode, previous=call) == {
                "outcome": "selected",
                "optionId": "ok-1",
            }


def test_claude_session_is_only_an_explicit_exact_native_read_choice():
    def session(prompt):
        assert [o["id"] for o in prompt["options"]] == ["allow", "session", "reject"]
        assert prompt["scope_note"]
        return {"option": "session"}

    assert claude(CLAUDE, session, "ask") == {
        "behavior": "allow",
        "updatedInput": {},
        "updatedPermissions": [SESSION],
    }
    for suggestions in (
        [],
        [SESSION | {"destination": "userSettings"}],
        [SESSION | {"type": "setMode"}],
        [SESSION | {"rules": [{"toolName": "mcp__agent_for_research__*"}]}],
        [SESSION | {"rules": [{"toolName": "Bash"}]}],
        [SESSION, SESSION],
    ):
        assert (
            claude(CLAUDE | {"permission_suggestions": suggestions}, deny, "ask")[
                "behavior"
            ]
            == "deny"
        )


@pytest.mark.parametrize("mode", ["auto", "full", "native", "task"])
def test_claude_and_acp_mandatory_reviews_are_individual(mode):
    for flag in [
        {"_meta": {"isSensitive": True}},
        {"requiresHumanApproval": True},
        {"requires_user_input": True},
        {"tool_annotations": {"destructiveHint": True}},
        {"additionalPermissions": {"network": {"enabled": True}}},
    ]:
        assert claude(CLAUDE, deny, mode, **flag)["behavior"] == "deny"
        assert claude(CLAUDE | flag, deny, mode)["behavior"] == "deny"
        assert acp(READ, deny, mode, **flag)["optionId"] == "no-2"
        assert acp(READ | flag, deny, mode)["optionId"] == "no-2"
        assert acp(READ, deny, mode, options=[ONCE | flag, DENY])["optionId"] == "no-2"


def test_claude_unknown_edits_and_questions_do_not_inherit_access():
    for name, args in [
        ("ExitPlanMode", {}),
        ("Write", {"file_path": "sample", "content": "data"}),
        ("unknown", {}),
        ("mcp__other__library_status", {}),
        ("agent_for_research: library_status", {}),
    ]:
        assert (
            claude(CLAUDE | {"tool_name": name, "input": args}, deny)["behavior"]
            == "deny"
        )
    for conflict in (
        {"toolName": "other"},
        {"serverName": "other"},
        {"name": "WebSearch"},
    ):
        assert claude(CLAUDE | conflict, deny)["behavior"] == "deny"
    for malformed in (None, [], {"questions": []}, {"questions": [{}]}):
        with pytest.raises(ClientError):
            claude(
                CLAUDE | {"tool_name": "AskUserQuestion", "input": malformed},
                unexpected,
            )
    assert claude(
        {
            "subtype": "elicitation",
            "requestedSchema": {"properties": {"question": {"type": "string"}}},
        },
        lambda prompt: {"option": "cancel"},
    ) == {"action": "cancel"}


def test_acp_sensitive_or_conflicting_earlier_updates_are_sticky():
    for prior in [
        {"_meta": {"requiresHumanApproval": True}},
        {"rawInput": READ["rawInput"] | {"ServerName": "other"}},
        {"name": "write_file"},
        {"status": "completed"},
        {"toolCallId": "another"},
    ]:
        merged = merge_acp_call(READ | prior, READ | {"_meta": {}, "status": "pending"})
        latest = merge_acp_call(merged, {"requiresHumanApproval": False})
        assert (
            acp({"toolCallId": "call-1"}, deny, previous=latest)["optionId"] == "no-2"
        )


def test_acp_missing_or_contradictory_data_cannot_grant_access():
    for call in (
        {"title": "agent_for_research: library_status"},
        {"title": "WebSearch", "kind": "other", "args": {"query": "water"}},
        {"name": "search_web", "kind": "fetch", "args": {"Query": "water"}},
        {
            "name": "search_web",
            "title": "MCP Tool web_search",
            "args": {"Query": "water"},
        },
        {"name": "write_file", "kind": "edit", "args": {"file_path": "doc"}},
        READ | {"serverName": "other"},
        READ | {"tool_name": "write_file"},
        READ | {"kind": "move"},
        READ | {"sessionId": "foreign"},
        READ | {"input": {"name": "other"}},
        READ | {"args": READ["rawInput"] | {"ServerName": "other"}},
        READ | {"rawInput": READ["rawInput"] | {"extra": True}},
        READ | {"rawInput": READ["rawInput"] | {"Arguments": {"namespace": "outside"}}},
    ):
        assert acp(call, deny, sessionId="active")["optionId"] == "no-2"
    for options in (
        [None, ONCE, DENY],
        [ALWAYS, DENY],
        [ONCE, ONCE, DENY],
        [ONCE, ONCE | {"optionId": "second"}, DENY],
        [ONCE, ALWAYS | {"optionId": "ok-1"}, DENY],
        [ONCE, {"kind": "allow_session", "optionId": "invalid"}, DENY],
    ):
        assert acp(READ, deny, options=options)["optionId"] == "no-2"
    for options in ([], [ALWAYS], [None], {"options": [ONCE]}):
        assert acp(READ, unexpected, options=options) == {"outcome": "cancelled"}


def test_acp_persistence_is_never_disguised_as_a_session():
    def refuse(prompt):
        assert prompt["denial_ids"] == ["no-2", "no-4"]
        assert [o["label"] for o in prompt["options"]] == [
            "始终允许",
            "拒绝",
            "始终拒绝",
            "取消",
        ]
        assert prompt["scope_note"]
        return {"option": "no-4"}

    assert acp(READ, refuse, "native", options=[ALWAYS, DENY, NEVER]) == {
        "outcome": "selected",
        "optionId": "no-4",
    }


@pytest.mark.parametrize("client", ["claude", "antigravity", "deepseek"])
def test_turn_denial_survives_changed_ids_and_removed_review_flags(tmp_path, client):
    prompts = []

    def prompt(request):
        assert "_operation" not in request
        prompts.append(request)
        return deny(request)

    def new_turn():
        return ClientTurn(
            executable=client,
            cwd=tmp_path,
            model="test",
            session="resumed",
            mcp={},
            prompt="test",
            cancelled=threading.Event(),
            on_delta=unexpected,
            on_session=unexpected,
            on_status=unexpected,
            on_request=prompt,
            permissions=TurnPermissions("full"),
        )

    def search(turn, number, term="water"):
        review = {"requiresHumanApproval": True} if number == 1 else {}
        identifier = f"call-{number}"
        if client == "claude":
            result = claude_request(
                {
                    "request_id": identifier,
                    "request": {
                        "subtype": "can_use_tool",
                        "tool_name": "WebSearch",
                        "description": f"Try {number}",
                        "input": {"query": term},
                        **review,
                    },
                },
                turn.ask,
                turn.permissions,
            )
            return result["response"]["response"]["behavior"] == "allow"
        data = (
            {"name": "search_web", "kind": "search", "args": {"Query": term}}
            if client == "antigravity"
            else {
                "title": "web_search",
                "kind": "other",
                "rawInput": {"queries": [term]},
            }
        )
        # Retry with a new native ID for the one-shot allow option.
        result = acp_permission(
            {
                "toolCall": {"toolCallId": identifier},
                "options": [ONCE | {"optionId": f"allow-{number}"}, DENY],
                **review,
            },
            turn.ask,
            {identifier: data},
            turn.permissions,
        )
        response = result["result"]["outcome"]
        return response.get("optionId") == f"allow-{number}"

    turn = new_turn()
    assert not search(turn, 1)
    assert not search(turn, 2)
    assert search(turn, 3, "soil")
    assert search(new_turn(), 4)
    assert len(prompts) == 1
