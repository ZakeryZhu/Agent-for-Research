"""Client decisions honor saved modes, one-time protocol choices and legacy grants."""

import pytest

from zotero_research import client_settings
from zotero_research.client_interaction import (
    acp_permission,
    claude_request,
    codex_request,
)
from zotero_research.client_permissions import TurnPermissions
from zotero_research.client_process import ClientError


def chooser(choice, seen):
    def choose(request):
        seen.append(request)
        assert choice in ids(request)
        return {"option": choice}

    return choose


def ids(request):
    return [o["id"] for o in request["options"]]


def mcp(server="cua_repl", tool="js", **meta):
    return {
        "method": "mcpServer/elicitation/request",
        "params": {
            "serverName": server,
            "mode": "form",
            "message": "Allow this tool?",
            "requestedSchema": {"type": "object", "properties": {}},
            "_meta": {
                "codex_approval_kind": "mcp_tool_call",
                "persist": ["session", "always"],
                "tool_name": tool,
                "tool_params": {"title": "Look up a paper"},
                **meta,
            },
        },
    }


@pytest.mark.parametrize("persist", ["session", ["session", "always"]])
def test_codex_native_session_is_an_explicit_response_not_a_cached_grant(persist):
    seen, policy = [], TurnPermissions("ask")
    msg = mcp(
        "agent_for_research",
        "library_search",
        tool_params={"query": "Look up a paper"},
        tool_annotations={"readOnlyHint": True},
        persist=persist,
    )
    for choice, expected in [
        ("session", {"action": "accept", "_meta": {"persist": "session"}}),
        ("allow", {"action": "accept"}),
        ("reject", {"action": "decline"}),
        ("cancel", {"action": "cancel"}),
    ]:
        result = codex_request(msg, chooser(choice, seen), {}, policy)
        assert result["result"] == expected
        assert ids(seen[-1]) == ["allow", "session", "reject", "cancel"]
        assert "agent_for_research / library_search" in seen[-1]["title"]
        assert "Look up" in seen[-1]["detail"]
    assert len(seen) == 4


@pytest.mark.parametrize(
    "changes",
    [
        {"persist": None},
        {"persist": "always"},
        {"persist": "session-and-always"},
        {"codex_sensitive_action": True},
        {"codex_requires_user_input": True},
        {"codex_strict_auto_review": True},
        {"tool_annotations": {"destructiveHint": True}},
    ],
)
def test_no_session_for_unoffered_or_sensitive_actions(changes):
    seen = []
    msg = mcp(
        "agent_for_research",
        "library_status",
        tool_params={},
        **({"tool_annotations": {"readOnlyHint": True}} | changes),
    )
    codex_request(msg, chooser("reject", seen), {}, TurnPermissions("ask"))
    assert ids(seen[0]) == ["allow", "reject", "cancel"]
    with pytest.raises(ClientError):
        codex_request(msg, lambda _: {"option": "session"}, {})


def test_browser_origin_and_form_questions_never_imply_consent():
    seen = []
    msg = mcp(codex_approval_kind="browser_auth", origin="https://example.org")
    codex_request(msg, chooser("reject", seen), {}, TurnPermissions("ask"))
    assert "https://example.org" in seen[-1]["action"] and "session" not in ids(
        seen[-1]
    )
    msg["params"]["requestedSchema"]["properties"] = {"text": {"type": "string"}}
    codex_request(msg, chooser("cancel", seen), {})
    assert ids(seen[-1]) == ["submit", "cancel"]
    assert seen[-1]["questions"][0]["id"] == "text"
    msg = mcp(codex_approval_kind="other")
    codex_request(msg, chooser("cancel", seen), {})
    assert ids(seen[-1]) == ["submit", "cancel"]


def test_old_codex_fixed_tool_question_maps_only_explicit_native_choices():
    seen = []
    qid = "mcp_tool_call_approval_1"
    msg = {
        "method": "item/tool/requestUserInput",
        "params": {
            "questions": [
                {
                    "id": qid,
                    "question": "Allow this tool?",
                    "header": "Approve app tool call?",
                    "options": [
                        {"label": label}
                        for label in ("Allow", "Allow for this session", "Cancel")
                    ],
                }
            ]
        },
    }
    codex_request(msg, chooser("cancel", seen), {}, TurnPermissions("ask"))
    assert ids(seen[-1]) == ["allow", "cancel"]
    msg["params"].update(
        serverName="agent_for_research",
        _meta={
            "codex_approval_kind": "mcp_tool_call",
            "tool_name": "library_status",
            "tool_params": {},
            "tool_annotations": {"readOnlyHint": True},
        },
    )
    r = codex_request(msg, chooser("session", seen), {})
    assert r["result"]["answers"][qid]["answers"] == ["Allow for this session"]
    assert ids(seen[-1]) == ["allow", "session", "cancel"]


def test_codex_permissions_use_correct_scope_and_command_decisions():
    seen = []
    perms = {"network": {"enabled": True}}
    msg = {
        "method": "item/permissions/requestApproval",
        "params": {"permissions": perms},
    }
    for choice, scope in [
        ("allow", "turn"),
        ("reject", "turn"),
    ]:
        r = codex_request(msg, chooser(choice, seen), {})
        assert r["result"] == {
            "scope": scope,
            "permissions": perms if choice == "allow" else {},
        }
    codex_request(msg, chooser("allow", seen), {}, TurnPermissions("ask"))
    assert ids(seen[-1]) == ["allow", "reject"]
    msg = {"method": "item/fileChange/requestApproval", "params": {"itemId": "a"}}
    codex_request(msg, chooser("reject", seen), {})
    assert "session" not in ids(seen[-1])
    cmd = {
        "method": "item/commandExecution/requestApproval",
        "params": {
            "availableDecisions": [
                "accept",
                "decline",
                "acceptForSession",
                {
                    "acceptWithExecpolicyAmendment": {
                        "execpolicy_amendment": ["example"]
                    }
                },
            ]
        },
    }
    codex_request(cmd, chooser("reject", seen), {}, TurnPermissions("ask"))
    assert ids(seen[-1]) == ["allow", "reject"]
    cmd["params"]["kind"] = "humanCommand"
    codex_request(cmd, chooser("reject", seen), {})
    assert ids(seen[-1]) == ["allow", "reject"]
    cmd["params"] = {"availableDecisions": ["decline", "cancel"]}
    codex_request(cmd, chooser("reject", seen), {})
    assert ids(seen[-1]) == ["reject", "cancel"]
    assert codex_request({"method": "execCommandApproval"}, chooser("allow", seen), {})[
        "result"
    ] == {"decision": "approved"}


def read(
    client,
    policy,
    answer,
    *,
    server="agent_for_research",
    tool="library_status",
    args=None,
):
    args = {} if args is None else args
    if client == "codex":
        value = codex_request(
            mcp(
                server, tool, tool_params=args, tool_annotations={"readOnlyHint": True}
            ),
            answer,
            {},
            policy,
        )
        return value["result"] == {"action": "accept"}
    if client == "claude":
        value = claude_request(
            {
                "request": {
                    "subtype": "can_use_tool",
                    "tool_name": f"mcp__{server}__{tool}",
                    "input": args,
                }
            },
            answer,
            policy,
        )
        response = value["response"]["response"]
        assert "updatedPermissions" not in response
        return response["behavior"] == "allow"
    target = {"ServerName": server, "ToolName": tool, "Arguments": args}
    call = (
        {
            "kind": "execute",
            "name": "call_mcp_tool",
            "title": f"MCP Tool {tool}",
            "rawInput": target,
        }
        if client == "antigravity"
        else {"title": f"{server}: {tool}", "rawInput": args}
    )
    value = acp_permission(
        {
            "toolCall": call,
            "options": [
                {"optionId": "allow", "kind": "allow_once"},
                {"optionId": "always", "kind": "allow_always"},
                {"optionId": "reject", "kind": "reject_once"},
            ],
        },
        answer,
        {},
        policy,
    )
    return value["result"]["outcome"]["optionId"] == "allow"


@pytest.mark.parametrize("client", list(client_settings.CLIENTS))
def test_four_clients_task_reads_verified_again_on_every_call(client):
    policy, seen = TurnPermissions("task"), []
    assert read(client, policy, chooser("allow", seen))
    assert not read(client, policy, chooser("reject", seen))
    assert read(client, policy, chooser("task_reads", seen))
    assert "always" not in ids(seen[-1])
    assert read(
        client,
        policy,
        lambda _: pytest.fail("repeat prompt"),
        tool="library_search",
        args={"query": "water"},
    )
    assert len(seen) == 3
    for invalid in [
        {"server": "other"},
        {"tool": "write_file"},
        {"args": {"namespace": "other"}},
    ]:
        assert not read(client, policy, chooser("reject", seen), **invalid)
        assert "task_reads" not in ids(seen[-1])
    assert not read(client, TurnPermissions("task"), chooser("reject", seen))
    assert len(seen) == 7
    strict = TurnPermissions("ask")
    for _ in range(2):
        assert not read(client, strict, chooser("reject", seen))
        choices = {"allow", "reject", "cancel"}
        if client == "codex":
            choices.add("session")
        assert set(ids(seen[-1])) <= choices
    assert len(seen) == 9


def test_mode_round_trip_legacy_update_and_bad_mode_do_not_relax_choice(tmp_path):
    cfg = client_settings.read(tmp_path)
    assert all(c["permission_mode"] == "follow" for c in cfg["clients"].values())
    cfg["clients"]["antigravity"]["permission_mode"] = "request-review"
    cfg["clients"]["codex"]["permission_mode"] = "auto_review"
    client_settings.save(tmp_path, cfg)
    del cfg["clients"]["antigravity"]["permission_mode"]
    client_settings.save(tmp_path, cfg)
    for invalid in ("always", None, [], True):
        cfg["clients"]["codex"]["permission_mode"] = invalid
        with pytest.raises(ClientError):
            client_settings.save(tmp_path, cfg)
    saved = client_settings.read(tmp_path)["clients"]
    assert saved["codex"]["permission_mode"] == "auto_review"
    assert saved["antigravity"]["permission_mode"] == "request-review"
    assert saved["claude"]["permission_mode"] == "follow"


@pytest.mark.parametrize("client", list(client_settings.CLIENTS))
@pytest.mark.parametrize("mode", ["auto", "full"])
def test_citation_lookup_by_chunk_uses_the_same_read_policy(client, mode):
    seen = []
    policy = TurnPermissions(mode)
    arguments = {"chunk_id": "doc_0123456789abcdef_chunk_0000"}
    assert read(
        client, policy, chooser("reject", seen), tool="citation_get", args=arguments
    )
    assert not seen
    assert not read(
        client,
        policy,
        chooser("reject", seen),
        tool="citation_get",
        args={**arguments, "namespace": "other"},
    )
    assert len(seen) == 1


@pytest.mark.parametrize("client", list(client_settings.CLIENTS))
def test_one_setting_applies_to_new_and_resumed_turns_and_can_be_revoked(
    tmp_path, client
):
    cfg = client_settings.read(tmp_path)
    row = cfg["clients"][client]
    mode = client_settings.choices(client)[1]
    row["permission_mode"] = mode
    client_settings.save(tmp_path, cfg)
    from zotero_research.client_native import Forward

    seen = []
    for _ in range(3):
        assert (
            client_settings.read(tmp_path)["clients"][client]["permission_mode"] == mode
        )
        policy = Forward()
        assert (
            policy.choose(
                chooser("reject", seen),
                {"options": [{"id": "allow"}, {"id": "reject"}]},
                read_once="allow",
            )
            == "reject"
        )
    assert len(seen) == 3
    row["permission_mode"] = "follow"
    client_settings.save(tmp_path, cfg)
    assert (
        client_settings.read(tmp_path)["clients"][client]["permission_mode"] == "follow"
    )


def test_upgrade_keeps_old_values_and_full_access_requires_specific_confirmation(
    tmp_path, monkeypatch
):
    # A standalone CLI has no desktop default. Never import the developer's profile.
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "no-desktop"))
    cfg = client_settings.read(tmp_path)
    rows = cfg["clients"]
    rows["codex"]["permission_mode"] = "user"
    rows["antigravity"]["permission_mode"] = "request-review"
    first = client_settings.save(tmp_path, cfg)
    for k, row in first["clients"].items():
        assert row["permission_modes"] == list(client_settings.choices(k))
    rows["claude"]["permission_mode"] = "bypassPermissions"
    rows["codex"]["confirm_full_access"] = True
    for invalid in (1, False, "true", None):
        rows["claude"]["confirm_full_access"] = invalid
        with pytest.raises(ClientError):
            client_settings.save(tmp_path, cfg)
        assert (
            client_settings.read(tmp_path)["clients"]["claude"]["permission_mode"]
            == "follow"
        )
    rows["claude"]["confirm_full_access"] = True
    client_settings.save(tmp_path, cfg)
    saved = client_settings.read(tmp_path)
    assert all("confirm_full_access" not in r for r in saved["clients"].values())
    # Saving another client or an older XPI payload needs no repeated approval.
    saved["clients"]["deepseek"]["permission_mode"] = "read-only"
    del saved["clients"]["claude"]["permission_mode"]
    client_settings.save(tmp_path, saved)
    result = client_settings.read(tmp_path)["clients"]
    assert {k: v["permission_mode"] for k, v in result.items()} == {
        "codex": "user",
        "antigravity": "request-review",
        "claude": "bypassPermissions",
        "deepseek": "read-only",
        "workbuddy": "follow",
    }


@pytest.mark.parametrize("mode", ["auto", "full"])
def test_client_reserved_prompts_stay_manual(mode):
    seen = []
    policy = TurnPermissions(mode)
    for attr in (
        "codex_sensitive_action",
        "codex_strict_auto_review",
        "codex_requires_user_input",
    ):
        call = mcp(
            "agent_for_research",
            "library_status",
            tool_annotations={"readOnlyHint": True},
            tool_params={},
            **{attr: True},
        )
        assert codex_request(call, chooser("reject", seen), {}, policy)["result"] == {
            "action": "decline"
        }
    auth = mcp(codex_approval_kind="browser_auth")
    assert codex_request(auth, chooser("cancel", seen), {}, policy)["result"] == {
        "action": "cancel"
    }
    extra = {
        "method": "item/permissions/requestApproval",
        "params": {"permissions": {"network": {"enabled": True}}},
    }
    assert codex_request(extra, chooser("reject", seen), {}, policy)["result"] == {
        "permissions": {},
        "scope": "turn",
    }
    form = mcp()
    form["params"]["requestedSchema"]["properties"] = {"name": {"type": "string"}}
    assert codex_request(form, chooser("cancel", seen), {}, policy)["result"] == {
        "action": "cancel"
    }
    question = {
        "request": {
            "subtype": "can_use_tool",
            "tool_name": "AskUserQuestion",
            "input": {"questions": [{"question": "Which?"}]},
        }
    }
    assert (
        claude_request(question, chooser("cancel", seen), policy)["response"][
            "response"
        ]["behavior"]
        == "deny"
    )
    assert len(seen) == 7


def test_full_access_does_not_auto_approve_js_or_file_changes():
    seen = []
    p = TurnPermissions("full")
    assert codex_request(mcp(), chooser("reject", seen), {}, p)["result"] == {
        "action": "decline"
    }
    msg = {"method": "item/fileChange/requestApproval", "params": {"itemId": "file"}}
    assert codex_request(msg, chooser("reject", seen), {}, p)["result"] == {
        "decision": "decline"
    }
    assert len(seen) == 2
    assert codex_request(msg, chooser("reject", seen), {}, TurnPermissions("auto"))[
        "result"
    ] == {"decision": "decline"}
    assert len(seen) == 3
