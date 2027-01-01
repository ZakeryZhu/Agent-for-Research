"""Exercise all client runners against offline subprocesses, with no user login."""

from pathlib import Path
import json
import sys
import threading


def send(**object_):
    print(json.dumps(object_), flush=True)


def read():
    return json.loads(sys.stdin.buffer.readline())


def respond(request, result):
    send(id=request["id"], result=result)


def simulate(kind, tools):
    """Require an approved read, a manual refusal, a retry and another read."""
    if kind == "workbuddy":
        init = read()
        assert init["request"]["subtype"] == "initialize"
        send(
            type="control_response",
            response={
                "subtype": "success",
                "request_id": init["request_id"],
                "response": {"account": {"name": "offline"}},
            },
        )
        assert read()["type"] == "user"
    elif kind == "claude":
        assert read()["request"]["subtype"] == "initialize"
        assert read()["request"]["subtype"] == "get_settings"
        assert read()["type"] == "user"
    else:
        while True:
            msg = read()
            if "id" not in msg:
                continue
            method = msg["method"]
            if method == "session/prompt":
                break
            reply = {
                "server/diagnostics": {"process": {"id": 1729}},
                "account/read": {"account": {"type": "offline"}},
                "thread/start": {"thread": {"id": "current"}},
                "mcpServerStatus/list": {
                    "data": [
                        {
                            "name": "agent_for_research",
                            "tools": {k: {"name": k} for k in tools},
                        }
                    ]
                },
                "turn/start": {"turn": {"id": "t"}},
                "session/new": {"sessionId": "current"},
            }.get(method, {})
            respond(msg, reply)
            if method == "turn/start":
                break
    for i in range(4):
        rid = f"req-{i}"
        args = {} if i == 0 else {"query": "a" if i < 3 else "b"}
        tool = "library_search" if args else "library_status"
        if kind in ("claude", "workbuddy"):
            send(
                type="control_request",
                request_id=rid,
                request={
                    "subtype": "can_use_tool",
                    "tool_name": "mcp__agent_for_research__" + tool,
                    "input": args,
                    "requiresHumanApproval": i == 1,
                },
            )
            reply = read()["response"]
            assert reply["request_id"] == rid
            granted = (
                reply["response"]["allowed"] is True
                if kind == "workbuddy"
                else reply["response"]["behavior"] == "allow"
            )
        elif kind == "codex":
            params = {
                "mode": "form",
                "serverName": "agent_for_research",
                "threadId": "current",
                "turnId": "t",
                "requestedSchema": {"type": "object", "properties": {}},
                "_meta": {
                    "codex_approval_kind": "mcp_tool_call",
                    "tool_name": tool,
                    "tool_params": args,
                    "tool_annotations": {"readOnlyHint": True},
                    "codex_sensitive_action": i == 1,
                },
            }
            if i == 0:
                for key in ("threadId", "turnId"):
                    send(
                        id=key,
                        method="mcpServer/elicitation/request",
                        params={**params, key: "stale"},
                    )
                    assert "error" in read()
            send(id=rid, method="mcpServer/elicitation/request", params=params)
            reply = read()
            assert reply["id"] == rid
            granted = reply["result"]["action"] == "accept"
        else:
            call = {"toolCallId": rid, "status": "pending"}
            if kind == "antigravity":
                call.update(
                    name="call_mcp_tool",
                    kind="execute",
                    title="MCP Tool " + tool,
                    args={
                        "ServerName": "agent_for_research",
                        "ToolName": tool,
                        "Arguments": args,
                    },
                )
            else:
                send(
                    method="session/update",
                    params={
                        "sessionId": "current",
                        "update": {
                            "sessionUpdate": "tool_call",
                            **call,
                            "kind": "other",
                            "title": "agent_for_research: " + tool,
                            "rawInput": args,
                        },
                    },
                )
            send(
                id=rid,
                method="session/request_permission",
                params={
                    "sessionId": "current",
                    "toolCall": call,
                    "options": [
                        {"optionId": "ok", "kind": "allow_once", "name": "Allow"},
                        {"optionId": "no", "kind": "reject_once", "name": "Deny"},
                    ],
                },
                _meta={"requiresHumanApproval": i == 1},
            )
            reply = read()
            assert reply["id"] == rid
            granted = reply["result"]["outcome"].get("optionId") == "ok"
        assert granted == (i in (0, 3))
    if kind == "codex":
        send(
            method="item/completed",
            params={"item": {"id": "a", "type": "agentMessage", "text": "ok"}},
        )
        send(
            method="turn/completed", params={"turn": {"id": "t", "status": "completed"}}
        )
    elif kind in ("claude", "workbuddy"):
        send(type="result", subtype="success", result="ok")
    else:
        send(
            method="session/update",
            params={
                "sessionId": "current",
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "ok"},
                },
            },
        )
        respond(msg, {"stopReason": "end_turn"})


if __name__ == "__main__":
    simulate(sys.argv[1], sys.argv[2:])
else:
    import pytest
    from zotero_research import client_adapters as adapters
    from zotero_research import codex_host
    from zotero_research.client_permissions import TurnPermissions
    from zotero_research.client_process import JsonProcess
    from zotero_research.tool_contracts import TOOLS

    @pytest.mark.parametrize("kind", list(adapters.RUNNERS))
    @pytest.mark.parametrize("visible", [True, False])
    def test_one_denial_per_client_over_real_pipes(
        kind, visible, monkeypatch, tmp_path
    ):
        prompts = []

        def local_process(command, cwd, cancelled, *, env=None):
            if kind in ("workbuddy", "claude"):
                assert ("--no-session-persistence" in command) == (not visible)
            if kind == "antigravity":
                assert ("--app-data-dir" in command) == (not visible)
            if kind == "deepseek":
                assert ("--patch" in command) == (not visible)
            return JsonProcess(
                [sys.executable, "-u", str(Path(__file__).resolve()), kind, *TOOLS],
                cwd,
                cancelled,
            )

        def reject(req):
            prompts.append(req)
            return {"option": "no" if "denial_ids" in req else "reject"}

        # Use the real proxy dialogue but never start a user's desktop in this test.
        monkeypatch.setattr(codex_host, "connect", lambda exe, turn: ("test", 1729))
        monkeypatch.setattr(adapters, "JsonProcess", local_process)
        monkeypatch.setattr(adapters.workbuddy, "JsonProcess", local_process)
        monkeypatch.setattr(adapters.workbuddy, "launch", lambda exe: ([exe], {}))
        (tmp_path / "p" / "client-workspaces" / "test").mkdir(parents=True)
        turn = adapters.ClientTurn(
            "client",
            tmp_path / "p" / "client-workspaces" / "test",
            "",
            None,
            {"command": "unused", "args": []},
            "query",
            threading.Event(),
            lambda _: None,
            lambda _: None,
            lambda _: None,
            show_thread=visible,
            permissions=TurnPermissions("full"),
            on_request=reject,
        )
        assert adapters.RUNNERS[kind](turn) == "ok"
        assert len(prompts) == 1
        assert "_operation" not in prompts[0]
