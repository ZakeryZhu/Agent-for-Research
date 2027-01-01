"""New direct client contract and first-party permissions."""

import asyncio
import json
import threading
from types import SimpleNamespace
from uuid import uuid4
import httpx
import pytest

from test_client_workspace import client_runtime as client_runtime, finish
from test_research_tools import literature as literature
from zotero_research import (
    client_links,
    client_native as native,
    client_settings,
    client_workspace,
    openalex_client,
)
from zotero_research.api import TaskInput
from zotero_research.client_interaction import (
    acp_permission,
    codex_request,
    claude_request,
)
from zotero_research.client_process import ClientError
from zotero_research.tool_client import ToolClient
from zotero_research.tool_contracts import TOOLS


@pytest.mark.parametrize("kind", list(native.MODES))
def test_legacy_grant_not_silently_escalated(tmp_path, kind, monkeypatch):
    # The standalone client still uses "follow"; desktop migration has a separate test.
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "standalone"))
    old = {
        "clients": {
            kind: {"permission_mode": "full", "permission_revision": 7, "model": "mine"}
        }
    }
    path = tmp_path / "clients.json"
    path.write_text(json.dumps(old))
    config = client_settings.public(tmp_path)["clients"][kind]
    assert config["permission_mode"] == "follow" and config["model"] == "mine"
    assert config["permission_modes"] == list(native.choices(kind))
    assert json.loads(path.read_text()) == old
    full = next(mode for mode in native.choices(kind) if mode in native.FULL)
    with pytest.raises(ClientError):
        client_settings.save(tmp_path, {"clients": {kind: {"permission_mode": full}}})
    for mode in native.choices(kind):
        result = client_settings.save(
            tmp_path,
            {"clients": {kind: {"permission_mode": mode, "confirm_full_access": True}}},
        )
        assert result["clients"][kind]["permission_mode"] == mode
        assert (
            client_settings.read(tmp_path)["clients"][kind]["permission_mode"] == mode
        )


@pytest.mark.parametrize("kind", list(native.MODES))
@pytest.mark.parametrize(
    "message", ["谁引用了这篇文章？", "用我打开的任意网站搜索并阅读全文，再查网页。"]
)
def test_prompt_with_tools_not_replaced(client_runtime, monkeypatch, kind, message):
    rt, _ = client_runtime
    seen = []

    def runner(turn):
        seen.append(turn)
        turn.on_session("original")
        return "this is the original answer"

    monkeypatch.setitem(client_workspace.RUNNERS, kind, runner)
    tid = rt.chat.start(
        rt.store.create_conversation(),
        TaskInput(
            question=message,
            agent_backend=kind,
            request_id=str(uuid4()),
            scope={"mode": "all"},
        ),
    )["task_id"]
    task = finish(rt, tid)
    assert task["result"] == "this is the original answer"
    (turn,) = seen
    assert turn.prompt == message
    assert isinstance(turn.permissions, native.Forward)
    assert turn.mcp["env"].get("ZRA_OPENALEX") == "1"
    assert not {"ZRA_PUBLIC_PAPER", "ZRA_AGY_PAPER", "ZRA_CITATION_TASK"}.intersection(
        turn.mcp["env"]
    )
    assert len(TOOLS) == 6 and not set(TOOLS).intersection(openalex_client.TOOLS)


def test_acp_offered_id_preserved_even_if_opaque():
    def request(req):
        assert len(req["options"]) == 3
        assert req["options"][1]["target"] == "For this session"
        return {"option": req["options"][1]["id"]}

    offer = {
        "toolCall": {"toolCallId": "id", "title": "test"},
        "options": [
            {"optionId": "x", "kind": "reject_once", "name": "Deny"},
            {"optionId": "session", "kind": "allow_always", "name": "For this session"},
        ],
    }
    reply = acp_permission(offer, request, {}, native.Forward())
    assert reply["result"]["outcome"] == {"outcome": "selected", "optionId": "session"}


def test_claude_offered_rules_and_workbuddy_decline():
    rule = {
        "type": "addRules",
        "behavior": "allow",
        "destination": "session",
        "rules": [{"toolName": "Read"}],
    }
    msg = {
        "type": "control_request",
        "request_id": "r",
        "request": {
            "subtype": "can_use_tool",
            "tool_name": "Read",
            "input": {"file_path": "paper"},
            "permission_suggestions": [rule],
        },
    }
    c = claude_request(msg, lambda r: {"option": "suggestion"}, native.Forward())[
        "response"
    ]["response"]
    assert c["updatedPermissions"] == [rule] and c["behavior"] == "allow"
    b = claude_request(
        msg, lambda r: {"option": "reject"}, native.Forward(), workbuddy=True
    )
    assert b["response"]["response"]["allowed"] is False


def test_codex_approval_passed_to_user_for_any_server():
    req = {
        "method": "mcpServer/elicitation/request",
        "params": {
            "serverName": "another",
            "mode": "form",
            "requestedSchema": {"type": "object", "properties": {}},
            "_meta": {
                "codex_approval_kind": "mcp_tool_call",
                "tool_name": "arbitrary",
                "persist": ["session", "always"],
            },
        },
    }
    calls = []

    def ask(prompt):
        calls.append(prompt)
        assert {"session", "always"}.issubset({x["id"] for x in prompt["options"]})
        return {"option": "session"}

    for _ in range(2):
        result = codex_request(req, ask, {}, native.Forward())
        assert result["result"] == {"action": "accept", "_meta": {"persist": "session"}}
    assert len(calls) == 2
    with pytest.raises(ClientError):
        native.verify_codex(
            {"sandbox": {"type": "workspaceWrite"}},
            native.codex_options("danger-full-access"),
        )


def test_same_session_fresh_task_and_approval_state(tmp_path):
    class Fake:
        def __init__(self, *args):
            self.disconnected = threading.Event()
            self.process = SimpleNamespace(poll=lambda: None)
            self.closed = False

        def close(self):
            self.closed = True

    directory = tmp_path / "profiles" / "isolated-client"
    directory.mkdir(parents=True)
    link = uuid4().hex

    def turn(i):
        return SimpleNamespace(
            live_slot=(directory, "antigravity", ("chat", "p")),
            session="client-session",
            mcp={"env": {"ZRA_NATIVE_LINK": link}},
            current_task="research_" + str(i) * 16,
            cwd=directory,
            cancelled=threading.Event(),
            ensure_active=lambda: None,
            on_status=lambda _: None,
        )

    mcp = ToolClient(directory.name, tmp_path, "research_" + "0" * 16)
    for i in (1, 2):
        t = turn(i)
        with client_links.pipe(t, Fake, []) as p:
            assert p.afr_reused == (i == 2)
            p.afr_session = t.session
            if i == 1:
                first = p
            else:
                assert p is first
            assert client_links.current_client(mcp, link).task_id == t.current_task
        with pytest.raises(ValueError, match="client_turn_ended"):
            client_links.current_client(mcp, link)
    client_links.release(directory)
    assert first.closed


def test_oa_client_confirmed_text_and_no_publisher_request():
    def handler(r):
        if r.url.host == "api.openalex.org":
            return httpx.Response(
                200,
                json={
                    "id": "https://openalex.org/W123",
                    "title": "Title",
                    "content_urls": {
                        "grobid_xml": "https://content.openalex.org/works/W123.grobid-xml"
                    },
                },
            )
        assert (
            r.url.host == "content.openalex.org"
            and r.url.path == "/works/W123.grobid-xml"
        )
        assert r.url.params.get("api_key") == "test"
        return httpx.Response(
            200,
            text="<TEI><text><body><head>Heading</head><p>Alpha <hi>beta</hi>.</p></body></text></TEI>",
        )

    def run(offset):
        return asyncio.run(
            openalex_client.run(
                "openalex_fulltext",
                {"work_id": "10.1234/test", "offset": offset, "length": 10},
                "isolated-client",
                transport=httpx.MockTransport(handler),
                key="test",
            )
        )

    first = run(0)
    last = run(first["next_offset"])
    assert (
        first["text"] + last["text"] == "Heading\nAlpha beta."
        and last["next_offset"] is None
    )
    with pytest.raises(ValueError, match="API key"):
        asyncio.run(
            openalex_client.run(
                "openalex_fulltext",
                {"work_id": "W123"},
                "isolated-client",
                transport=httpx.MockTransport(lambda r: httpx.Response(401)),
                key="",
            )
        )
