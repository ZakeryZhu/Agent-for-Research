"""Native client requests retain choices and require a real task-bound response."""

from concurrent.futures import ThreadPoolExecutor
import json
import threading
import time

from fastapi.testclient import TestClient
import pytest

from test_client_workspace import client_runtime as client_runtime, ask, finish
from test_research_tools import literature as literature
from zotero_research import client_workspace
from zotero_research.api import create_app
from zotero_research.client_interaction import (
    acp_permission,
    claude_request,
    codex_request,
    elicitation,
)
from zotero_research.client_process import ClientCancelled
from zotero_research.client_requests import ClientRequests


def wait_request(broker, tid):
    for _ in range(300):
        pending = broker.current(tid)
        if pending:
            return pending
        time.sleep(0.01)
    pytest.fail("Client request did not arrive")


def test_pending_request_never_grants_approval_and_stop_cancels():
    broker, cancelled = ClientRequests(), threading.Event()
    with ThreadPoolExecutor() as pool:
        pending = pool.submit(
            broker.ask,
            "task",
            cancelled,
            {
                "title": "run synthetic command",
                "options": [{"id": "allow", "label": "Allow"}],
            },
        )
        request = wait_request(broker, "task")
        try:
            assert not pending.done() and not broker.current("other")
            with pytest.raises(KeyError):
                broker.answer("task", "stale-id", {"option": "allow"})
            with pytest.raises(ValueError):
                broker.answer("task", request["id"], {"option": "unknown"})
            assert not pending.done()
        finally:
            cancelled.set()
        with pytest.raises(ClientCancelled):
            pending.result(timeout=2)
    assert broker.current("task") is None


def test_questions_resume_via_scoped_http_and_sse(client_runtime, monkeypatch):
    rt, _ = client_runtime
    captured = []

    def runner(turn):
        assert "Keep your normal tools" not in turn.prompt
        assert turn.permissions.mode == "forward"
        captured.append(
            turn.ask(
                {
                    "title": "Choose a scope",
                    "questions": [
                        {
                            "id": "scope",
                            "question": "Which scope?",
                            "options": [{"label": "Local"}, {"label": "Web"}],
                        }
                    ],
                    "options": [
                        {"id": "submit", "label": "Submit"},
                        {"id": "cancel", "label": "Cancel"},
                    ],
                }
            )
        )
        return (
            "Selected " + captured[-1]["answers"]["scope"] + " https://www.python.org/"
        )

    monkeypatch.setitem(client_workspace.RUNNERS, "codex", runner)
    cid = rt.store.create_conversation()
    tid = ask(rt, cid, online_search=True)
    broker = rt.chat.client_requests
    request = wait_request(broker, tid)
    stream = rt.chat._events(cid, tid)
    event = json.loads(next(stream)[6:])
    assert event["type"] == "client_request" and event["request"]["id"] == request["id"]
    stream.close()
    path = f"/v1/{rt.namespace}/conversations/{cid}/tasks/{tid}/client-requests/{request['id']}"
    with TestClient(create_app("token", runtime_factory=lambda d, n: rt)) as client:
        assert client.post(path, json={"option": "submit"}).status_code == 401
        client.headers["Authorization"] = "Bearer token"
        assert (
            client.post(
                path.replace(cid, "wrong"), json={"option": "submit"}
            ).status_code
            == 404
        )
        assert (
            client.post(path, json={"option": "submit", "answers": {}}).status_code
            == 422
        )
        assert broker.current(tid) and captured == []
        assert (
            client.post(
                path, json={"option": "submit", "answers": {"scope": "Web"}}
            ).status_code
            == 200
        )
        task = finish(rt, tid)
        assert (
            task["status"] == "completed"
            and "https://www.python.org/" in task["result"]
        )
        assert not broker.current(tid)
        assert (
            client.post(
                path, json={"option": "submit", "answers": {"scope": "Local"}}
            ).status_code
            == 409
        )
    assert captured == [{"option": "submit", "answers": {"scope": "Web"}}]


def test_codex_questions_and_native_action_decisions():
    seen = []

    def choose(request):
        seen.append(request)
        return {"option": "submit", "answers": {"scope": "Web"}}

    response = codex_request(
        {
            "method": "item/tool/requestUserInput",
            "params": {
                "questions": [
                    {
                        "id": "scope",
                        "question": "Which scope?",
                        "options": [
                            {"label": "Web", "description": "Search current sources"}
                        ],
                    }
                ]
            },
        },
        choose,
        {},
    )
    assert response == {"result": {"answers": {"scope": {"answers": ["Web"]}}}}
    assert (
        seen[0]["questions"][0]["options"][0]["description"] == "Search current sources"
    )
    for option, decision in [("allow", "accept"), ("reject", "decline")]:
        response = codex_request(
            {
                "method": "item/commandExecution/requestApproval",
                "params": {
                    "command": "synthetic command",
                    "availableDecisions": ["accept", "decline"],
                },
            },
            lambda request: {"option": option},
            {},
        )
        assert response["result"]["decision"] == decision


def test_claude_question_and_native_web_permission():
    messages = []

    def choose(request):
        messages.append(request)
        return {"option": "submit", "answers": {"Select sources": "Web"}}

    response = claude_request(
        {
            "request_id": "q1",
            "request": {
                "subtype": "can_use_tool",
                "tool_name": "AskUserQuestion",
                "input": {
                    "questions": [
                        {"question": "Select sources", "options": [{"label": "Web"}]}
                    ]
                },
            },
        },
        choose,
    )
    assert response["response"]["response"]["updatedInput"]["answers"] == {
        "Select sources": "Web"
    }
    assert response["response"]["request_id"] == "q1"
    response = claude_request(
        {
            "request_id": "web",
            "request": {
                "subtype": "can_use_tool",
                "tool_name": "WebSearch",
                "input": {"query": "Python release"},
            },
        },
        lambda request: {"option": "allow"},
    )
    assert response["response"]["response"] == {
        "behavior": "allow",
        "updatedInput": {"query": "Python release"},
    }


def antigravity_call(tool="library_status", **arguments):
    target = {
        "Arguments": arguments,
        "ServerName": "agent_for_research",
        "ToolName": tool,
    }
    return {
        "toolCallId": "tool-1",
        "name": "call_mcp_tool",
        "title": "MCP Tool " + tool,
        "kind": "execute",
        "status": "pending",
        "sessionUpdate": "tool_call",
        "args": target,
        "rawInput": target.copy(),
    }


ACP_ONCE = {"optionId": "allow", "kind": "allow_once", "name": "Allow"}
ACP_DENY = {"optionId": "deny", "kind": "reject_once", "name": "Deny"}
ACP_ALWAYS = {"optionId": "always", "kind": "allow_always", "name": "Always"}


@pytest.mark.parametrize(
    "call",
    [
        antigravity_call(),
        antigravity_call("library_list", limit=10),
        antigravity_call("library_search", query="ocean"),
        antigravity_call("library_search", query="ocean", offset=2, limit=10),
        antigravity_call("document_read", document_id="paper"),
        antigravity_call("chunk_read", chunk_id="passage"),
        antigravity_call("citation_get", document_id="paper"),
    ],
)
def test_antigravity_repeated_scoped_reads_need_no_composer_approval(call):
    for request, previous in [
        (call, {}),
        ({"toolCallId": "tool-1"}, {"tool-1": call}),
        (call, {"tool-1": call}),
    ]:
        response = acp_permission(
            {"toolCall": request, "options": [ACP_ALWAYS, ACP_DENY, ACP_ONCE]},
            lambda _: pytest.fail("Unexpected approval for a read-only tool"),
            previous,
        )
        assert response["result"]["outcome"] == {
            "outcome": "selected",
            "optionId": "allow",
        }


@pytest.mark.parametrize(
    "change",
    [
        {"title": "MCP Tool document_read"},
        {"name": "run_command"},
        {"name": "write_file", "title": "agent_for_research: library_status"},
        {"args": None},
        {"rawInput": {"ServerName": "other", "ToolName": "library_status"}},
    ],
)
def test_antigravity_does_not_auto_approve_conflicting_or_non_mcp_calls(change):
    response = acp_permission(
        {"toolCall": antigravity_call() | change, "options": [ACP_ONCE, ACP_DENY]},
        lambda _: {"option": "cancel"},
        {},
    )
    assert response["result"]["outcome"] == {"outcome": "cancelled"}


def test_antigravity_requires_specific_server_valid_tool_and_once_option():
    call = antigravity_call()
    other = call["args"] | {"ServerName": "other"}
    third_party = call | {"args": other, "rawInput": other}
    seen = []

    def deny(request):
        seen.append(request)
        return {"option": "deny"}

    for current, previous, grants in [
        (third_party, {}, [ACP_ONCE]),
        ({"title": call["title"]}, {}, [ACP_ONCE]),
        ({"toolCallId": "other-id"}, {"tool-1": call}, [ACP_ONCE]),
        (call, {"tool-1": third_party}, [ACP_ONCE]),
        (antigravity_call("library_delete"), {}, [ACP_ONCE]),
        (antigravity_call("document_read", namespace="other"), {}, [ACP_ONCE]),
        (call, {}, [ACP_ALWAYS]),
        (call, {}, [ACP_ONCE, ACP_ALWAYS | {"optionId": "allow"}]),
    ]:
        response = acp_permission(
            {"toolCall": current, "options": [*grants, ACP_DENY]}, deny, previous
        )
        assert response["result"]["outcome"] == {
            "outcome": "selected",
            "optionId": "deny",
        }
    assert seen[0]["title"] == "other / library_status"
    assert [o["label"] for o in seen[0]["options"]] == ["允许本次", "拒绝", "取消"]


def test_acp_permission_preserves_native_choices_and_elicitation():
    seen = []

    def choose(request):
        seen.append(request)
        return {"option": "native-allow", "answers": {}}

    response = acp_permission(
        {
            "toolCall": {"toolCallId": "tool"},
            "options": [
                {"optionId": "native-allow", "kind": "allow_once", "name": "Run once"}
            ],
        },
        choose,
        {"tool": {"title": "web_search", "rawInput": {"query": "current release"}}},
    )
    assert response["result"]["outcome"]["optionId"] == "native-allow"
    assert seen[0]["title"] == "web_search" and "current release" in seen[0]["detail"]
    response = elicitation(
        lambda request: {"option": "submit", "answers": {"count": "3"}},
        {
            "message": "How many?",
            "requestedSchema": {
                "properties": {"count": {"type": "integer"}},
                "required": ["count"],
            },
        },
    )
    assert response == {"action": "accept", "content": {"count": 3}}
