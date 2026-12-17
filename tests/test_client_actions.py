"""Protocol-level tests of temporary grants. No script or browser is executed."""

import shlex

import pytest

from zotero_research.client_actions import command_action, tool_action
from zotero_research.client_interaction import (
    acp_permission,
    claude_request,
    codex_request,
)
from zotero_research.client_permissions import TurnPermissions
from zotero_research.client_process import ClientError

ONCE = {"optionId": "yes", "kind": "allow_once", "name": "Allow once"}
NO = {"optionId": "no", "kind": "reject_once", "name": "Reject"}
ALWAYS = {"optionId": "always", "kind": "allow_always", "name": "Always"}
SIMILAR = "task_similar"
URL = "https://search.example.org/find?q=paper&page=1"
CHROME = """osascript <<'EOF'
tell application "Google Chrome"
    activate
    set newTab to make new tab at end of tabs of front window with properties {URL:"<url>"}
    return {URL of newTab, title of newTab}
end tell
EOF"""
BATCH = """for u in \\
  "https://lookup.example.org/a" \\
  "https://lookup.example.org/b=="; do
  curl -sI "$u" | grep -i '^location:'
done"""


def choose(option, seen):
    def answer(request):
        seen.append(request)
        assert option in {o["id"] for o in request["options"]}
        return {"option": option}

    return answer


def unexpected(_):
    pytest.fail("Unexpected prompt")


def command(client, policy, cmd, ask):
    if client == "codex":
        msg = {
            "method": "item/commandExecution/requestApproval",
            "params": {
                "threadId": "chat",
                "turnId": "turn",
                "command": shlex.join(["/bin/zsh", "-lc", cmd]),
                "availableDecisions": [
                    "accept",
                    "acceptForSession",
                    "decline",
                    "cancel",
                ],
            },
        }
        return codex_request(msg, ask, {}, policy)["result"]["decision"]
    if client == "claude":
        msg = {
            "request": {
                "subtype": "can_use_tool",
                "tool_name": "Bash",
                "input": {"command": cmd},
            }
        }
        result = claude_request(msg, ask, policy)["response"]["response"]
        if result["behavior"] == "allow":
            assert result == {"behavior": "allow", "updatedInput": {"command": cmd}}
            return "accept"
        return "decline"
    target = {
        "CommandLine": cmd,
        "WaitMsBeforeAsync": 1000,
        "toolSummary": "Inspect a page",
    }
    call = (
        {
            "toolCallId": "call",
            "title": cmd,
            "kind": "execute",
            "name": "run_command",
            "args": target,
            "rawInput": target.copy(),
        }
        if client == "antigravity"
        else {
            "toolCallId": "call",
            "title": "bash",
            "kind": "other",
            "rawInput": {"command": cmd, "description": "Check a link"},
        }
    )
    params = {
        "sessionId": "agent",
        "toolCall": call if client == "antigravity" else {"toolCallId": "call"},
        "options": [ONCE, NO, ALWAYS],
    }
    response = acp_permission(params, ask, {"call": call}, policy)
    result = response["result"]["outcome"]
    if result["outcome"] == "cancelled":
        return "cancel"
    return {"yes": "accept", "no": "decline"}[result["optionId"]]


@pytest.mark.parametrize("client", ["antigravity", "deepseek", "claude", "codex"])
@pytest.mark.parametrize(
    "template", [CHROME, 'open "<url>"', "Start-Process '<url>'", BATCH]
)
def test_only_verified_search_commands_are_automatic_in_full_mode(client, template):
    seen = []
    reject = "no" if client in ("antigravity", "deepseek") else "reject"
    for url in (URL, "https://pubmed.ncbi.nlm.nih.gov/?term=translation", URL):
        # New policy object for each prompt, including a resumed conversation.
        cmd = template.replace("<url>", url)
        assert command(client, TurnPermissions("full"), cmd, unexpected) == "accept"
        for mode in ("ask", "auto", "full"):
            for suffix in ("", "; echo extra"):
                if mode == "full" and not suffix:
                    continue
                assert (
                    command(
                        client,
                        TurnPermissions(mode),
                        cmd + suffix,
                        choose(reject, seen),
                    )
                    == "decline"
                )
                options = {o["id"] for o in seen[-1]["options"]}
                assert not {"always", "task_similar"} & options
                assert ("session" in options) == (client == "codex" and not suffix)
    assert len(seen) == 15


@pytest.mark.parametrize("mode", ["auto", "full"])
def test_delegation_respects_required_review_and_missing_one_time_choice(mode):
    policy, seen = TurnPermissions(mode), []
    cmd = f'open "{URL}"'
    for change in (
        {"requiresHumanApproval": True},
        {"_meta": {"requiresHumanApproval": True}},
        {"isSensitive": True},
        {"requiresUserInput": True},
        {"options": [NO, ALWAYS]},
        {"options": [ONCE, {"kind": "allow_once", "optionId": "other"}, NO]},
    ):
        params = {
            "options": [ONCE, ALWAYS, NO],
            "toolCall": {
                "name": "run_command",
                "title": cmd,
                "args": {"CommandLine": cmd},
            },
            **change,
        }
        result = acp_permission(params, choose("no", seen), {}, policy)
        assert result["result"]["outcome"]["optionId"] == "no"
        assert "always" not in {o["id"] for o in seen[-1]["options"]}
    for change in (
        {"requires_user_input": True},
        {"blocked_path": "/tmp/x"},
        {"is_sensitive": True},
        {"requires_human_approval": True},
    ):
        msg = {
            "request": {
                "subtype": "can_use_tool",
                "tool_name": "Bash",
                "input": {"command": cmd},
                **change,
            }
        }
        assert (
            claude_request(msg, choose("reject", seen), policy)["response"]["response"][
                "behavior"
            ]
            == "deny"
        )
    for change in (
        {"additionalPermissions": {"network": {"enabled": True}}},
        {"kind": "humanCommand"},
        {"_meta": {"codex_strict_auto_review": True}},
        {"availableDecisions": ["decline"]},
        {"approvalId": "managed"},
    ):
        msg = {
            "method": "item/commandExecution/requestApproval",
            "params": {"command": cmd, **change},
        }
        assert codex_request(msg, choose("reject", seen), {}, policy)["result"] == {
            "decision": "decline"
        }
    assert len(seen) == 15


@pytest.mark.parametrize("client", ["antigravity", "deepseek", "claude", "codex"])
@pytest.mark.parametrize(
    "template",
    [
        CHROME,
        'open -a "Google Chrome" "<url>"',
        "Start-Process '<url>'",
        "xdg-open '<url>'",
        'curl -sI "<url>"',
    ],
)
def test_same_task_explicit_opt_in_fresh_approval_for_changed_scope(client, template):
    seen = []
    cli = client in ("antigravity", "deepseek")
    once, reject = ("yes", "no") if cli else ("allow", "reject")
    cmd = template.replace("<url>", URL)
    policy = TurnPermissions("task")
    assert command(client, policy, cmd, choose(once, seen)) == "accept"
    assert command(client, policy, cmd, choose(reject, seen)) == "decline"
    assert command(client, policy, cmd, choose(SIMILAR, seen)) == "accept"
    assert len(seen) == 3
    assert all(
        "search.example.org" in msg["action"] and msg["scope_note"] for msg in seen
    )
    assert (
        command(
            client,
            policy,
            cmd.replace("paper", "journal").replace("page=1", "page=2"),
            unexpected,
        )
        == "accept"
    )
    for other in (
        cmd.replace("search.example.org", "other.example.org"),
        cmd + "; echo second",
        cmd.replace("https://", "http://"),
    ):
        assert command(client, policy, other, choose(reject, seen)) == "decline"
    assert (
        command(client, TurnPermissions("task"), cmd, choose(reject, seen)) == "decline"
    )
    assert len(seen) == 7
    for mode in ("native", "ask"):
        assert (
            command(client, TurnPermissions(mode), cmd, choose(once, seen)) == "accept"
        )
        assert SIMILAR not in [o["id"] for o in seen[-1]["options"]]


def test_qualified_chrome_search_and_same_site_header_batch_have_different_grants():
    policy, seen = TurnPermissions("task"), []
    url = "https://kns.cnki.net/kns8s/defaultresult/index?crossids=A%2CB&korder=SU&kw=%E8%AF%AD%E8%A8%80"
    cmd = CHROME.replace("<url>", url)
    command("antigravity", policy, cmd, choose(SIMILAR, seen))
    assert seen[0]["title"] == "打开检索页" and "语言" in seen[0]["action"]
    assert (
        "osascript" not in seen[0]["action"]
        and seen[0]["detail"].count("osascript") == 1
    )
    assert (
        command("antigravity", policy, cmd.replace("A%2CB", "C"), choose("no", seen))
        == "decline"
    )
    assert (
        command(
            "antigravity",
            policy,
            cmd.replace("defaultresult", "different"),
            choose("no", seen),
        )
        == "decline"
    )
    assert (
        command("antigravity", policy, 'curl -I "' + url + '"', choose("no", seen))
        == "decline"
    )
    assert command("antigravity", policy, BATCH, choose(SIMILAR, seen)) == "accept"
    assert (
        command("antigravity", policy, BATCH.replace("/a", "/different"), unexpected)
        == "accept"
    )
    assert (
        command(
            "antigravity",
            policy,
            BATCH.replace("lookup.", "else.", 1),
            choose("no", seen),
        )
        == "decline"
    )
    assert SIMILAR not in [o["id"] for o in seen[-1]["options"]]


@pytest.mark.parametrize(
    "unsafe",
    [
        CHROME.replace("activate", "set t to active tab of front window"),
        CHROME.replace("activate", 'execute active tab of front window javascript "x"'),
        CHROME + "\necho test",
        CHROME.replace("<url>", 'https://example.org/search?q=bad" & "more'),
        "open 'file:///tmp/local'",
        'open "http://example.org/search?q=x"',
        'open "https://x.example.org/search?next=other&q=paper"',
        'open "https://x.example.org/search?q=x%0a"',
        'open "https://x.example.org/search?q=one&q=two"',
        'open "https://x.example.org/search?token=x&q=test"',
        'open "https://x.example.org/logout?q=x"',
        'open "https://127.0.0.1/search?q=x"',
        'open "https://foo.local/search?q=x"',
        'open "https://user@host.example.org/search?q=x"',
        'open "https://host.example.org:4000/search?q=x"',
        'open "https://host.example.org/../search?q=x"',
        'open "https://host.example.org/%2e%2e/search?q=x"',
        'open "https://host.example.org/search?q=$(anything)"',
        'open "https://host.example.org/search?q=$ENV"',
        "open <url>",
        'echo test && open "<url>"',
        'curl -I "<url>" > file',
        'curl -sIL "<url>"',
        'curl -sI "<url>" --output out',
        'curl -I -H "Authorization: test" "<url>"',
        'curl -X POST "<url>"',
        'curl -sI "<url>" | other',
        BATCH.replace("grep -i", "another-command"),
        BATCH.replace("for u", "for PATH").replace("$u", "$PATH"),
    ],
)
def test_unverified_scripts_or_changed_side_effects_never_reuse_grants(unsafe):
    assert command_action(unsafe.replace("<url>", URL)) is None


def test_acp_no_approval_when_identity_or_input_conflicts():
    target = {"CommandLine": 'curl -I "' + URL + '"'}
    call = {
        "name": "run_command",
        "kind": "execute",
        "args": target,
        "rawInput": target,
        "title": "curl",
        "toolCallId": "p",
    }
    p = TurnPermissions("task")
    params = {"toolCall": call, "options": [ONCE, NO]}
    acp_permission(params, choose(SIMILAR, []), {}, p)
    for change, prev, options in [
        ({"rawInput": {"CommandLine": "other"}}, {}, [ONCE, NO]),
        ({"name": "file_write"}, {}, [ONCE, NO]),
        ({"kind": "delete"}, {}, [ONCE, NO]),
        ({"requiresHumanApproval": True}, {}, [ONCE, NO]),
        ({}, {"p": call | {"name": "other"}}, [ONCE, NO]),
        ({}, {}, [ONCE, ALWAYS | {"optionId": "yes"}, NO]),
        ({}, {}, [ALWAYS, NO]),
    ]:
        seen = []
        acp_permission(
            {"toolCall": call | change, "options": options}, choose("no", seen), prev, p
        )
        assert seen and SIMILAR not in [o["id"] for o in seen[0]["options"]]


def test_codex_origin_grant_does_not_include_js_or_sensitive_browser_requests():
    policy = TurnPermissions("task")
    meta = {
        "codex_approval_kind": "browser_auth",
        "tool_name": "access_browser_origin",
        "tool_params": {"origin": "https://example.org"},
    }

    def run(change, answer):
        return codex_request(
            {
                "method": "mcpServer/elicitation/request",
                "params": {
                    "mode": "form",
                    "serverName": "cua_repl",
                    "requestedSchema": {"type": "object", "properties": {}},
                    "_meta": meta | change,
                },
            },
            answer,
            {},
            policy,
        )["result"]

    assert run({}, choose(SIMILAR, [])) == {"action": "accept"}
    assert run({}, unexpected) == {"action": "accept"}
    for change in [
        {"codex_sensitive_action": True},
        {"tool_name": "js"},
        {"codex_requires_user_input": True},
        {"tool_params": {"origin": "https://example.org", "code": "run()"}},
    ]:
        seen = []
        assert run(change, choose("reject", seen)) == {"action": "decline"}
        assert SIMILAR not in [o["id"] for o in seen[0]["options"]]


def test_codex_does_not_group_elevated_or_managed_commands():
    p = TurnPermissions("task")

    def run(change, answer):
        return codex_request(
            {
                "method": "item/commandExecution/requestApproval",
                "params": {"command": 'open "' + URL + '"', "cwd": "/tmp", **change},
            },
            answer,
            {},
            p,
        )

    run({}, choose(SIMILAR, []))
    for params in [
        {"kind": "humanCommand"},
        {"kind": "writeStdin"},
        {"additionalPermissions": {"network": {"enabled": True}}},
        {"approvalId": "nested"},
        {"networkApprovalContext": {"host": "example.org"}},
        {"command": "other"},
    ]:
        with pytest.raises(ClientError):
            run(params, lambda _: {"option": SIMILAR})
    run({"cwd": "/other"}, choose("reject", []))


@pytest.mark.parametrize(
    "name,args",
    [
        ("WebSearch", {"query": "water"}),
        ("search_web", {"Query": "water"}),
        ("web_search", {"queries": ["one", "two"]}),
        ("WebFetch", {"url": "https://arxiv.org/abs/1234.5678", "prompt": "summary"}),
        ("read_url_content", {"Url": "https://example.org/articles/1"}),
        ("web_fetch", {"url": "https://en.wikipedia.org/wiki/Example"}),
    ],
)
def test_native_search_and_read_tools(name, args):
    assert tool_action(name, args)
    assert not tool_action(name, args | {"method": "POST"})
    assert not tool_action("mcp__unknown__" + name, args)
