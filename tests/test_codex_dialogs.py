"""Interactive desktop requests in the original Zotero task."""

import json
import threading
from unittest.mock import Mock

import pytest

from zotero_research.client_adapters import ClientTurn
from zotero_research.client_interaction import codex_request
from zotero_research.client_native import Forward
from zotero_research.client_process import ClientCancelled, RequestIds
from zotero_research.client_requests import ClientRequests
from zotero_research.codex_dialogs import (
    Dialogs,
    ELICIT,
    INTERACTIVE,
    LEGACY,
    as_prompt,
    tool_progress,
)


def website(**updates):
    return as_prompt(
        {
            "id": 7,
            "method": ELICIT,
            "params": {
                "threadId": "s",
                "turnId": "t",
                "serverName": "cua_repl",
                "mode": "form",
                "requestedSchema": {"type": "object", "properties": {}},
                "message": "Allow access to https://example.org?",
                "_meta": {
                    "codex_approval_kind": "browser_auth",
                    "tool_name": "access_browser_origin",
                    "tool_params": {"origin": "https://example.org"},
                },
                **updates,
            },
        }
    )


@pytest.fixture
def channel(tmp_path):
    turn = ClientTurn(
        "codex",
        tmp_path,
        "",
        "s",
        {},
        "",
        threading.Event(),
        Mock(),
        Mock(),
        Mock(),
        permissions=Forward(),
    )
    turn._incoming = RequestIds()
    dialogs = turn._incoming.dialogs = Dialogs("s")
    dialogs.start("t", Mock())
    return turn, dialogs, Mock()


@pytest.mark.parametrize("method", sorted(INTERACTIVE))
def test_prompt_is_not_a_second_rpc(method):
    values = (
        {"conversationId": "s"}
        if method in LEGACY
        else {"threadId": "s", "turnId": "t"}
    )
    request = {"id": 0, "method": method, "params": values}
    prompt = as_prompt(request)
    assert prompt["params"]["request"] == request
    assert prompt["params"]["threadId"] == "s"
    assert RequestIds.key(prompt) is None


def test_external_or_unsolicited_requests(channel):
    _, dialogs, _ = channel
    assert (
        as_prompt({"id": 1, "method": "item/tool/call", "params": {"threadId": "s"}})
        is None
    )
    assert website(threadId=None) is None
    assert website(conversationId="other") is None
    assert not dialogs.collect(website(threadId="other"))
    assert not dialogs.collect(website(turnId="old"))
    assert dialogs.collect(website(turnId=None))
    assert not dialogs.collect(website(turnId=None))


@pytest.mark.parametrize(
    "option,action", [("allow", "accept"), ("reject", "decline"), ("cancel", "cancel")]
)
def test_only_actual_choice_is_sent(channel, option, action):
    turn, dialogs, process = channel
    msg = website()
    turn.on_request = Mock(return_value={"option": option})
    assert turn._incoming.collect(msg)

    def respond(request):
        return codex_request(request, turn.ask, {}, turn.permissions)

    dialogs.handle(msg, turn, process, respond)
    dialogs.handle(msg, turn, process, respond)
    turn.on_request.assert_called_once()
    shown = turn.on_request.call_args.args[0]
    assert shown["title"] == "网站访问" and "example.org" in shown["action"]
    assert "always" not in [o["id"] for o in shown["options"]]
    process.send.assert_called_once_with(
        {"jsonrpc": "2.0", "id": 7, "result": {"action": action}}
    )


@pytest.mark.parametrize("action", ["stop", "desktop", "end"])
def test_withdrawal_never_denies_or_intercepts_the_next_request(channel, action):
    turn, dialogs, process = channel
    msg = website()
    assert turn._incoming.collect(msg)

    def respond(_):
        if action == "stop":
            turn.cancelled.set()
        elif action == "desktop":
            for thread in ["other", "s"]:
                turn._incoming.collect(
                    {
                        "method": "serverRequest/resolved",
                        "params": {"threadId": thread, "requestId": 7},
                    }
                )
                if thread == "other":
                    turn.ensure_active()
        else:
            turn._incoming.collect(
                {
                    "method": "turn/completed",
                    "params": {"threadId": "s", "turn": {"id": "t"}},
                }
            )
        turn.ensure_active()
        raise AssertionError("stale choice")

    if action == "stop":
        with pytest.raises(ClientCancelled):
            dialogs.handle(msg, turn, process, respond)
    else:
        dialogs.handle(msg, turn, process, respond)
        turn.ensure_active()
    process.send.assert_not_called()
    if action == "desktop":
        new = website()
        assert turn._incoming.collect(new)
        dialogs.handle(msg, turn, process, respond)
        process.send.assert_not_called()
        dialogs.handle(new, turn, process, lambda _: {"result": {"action": "decline"}})
        process.send.assert_called_once()


def test_early_request_waits_for_confirmed_turn(channel):
    turn, _, process = channel
    d = Dialogs("s")
    msg = website()
    assert d.collect(msg)
    respond = Mock(return_value={"result": {"action": "accept"}})
    d.handle(msg, turn, process, respond)
    respond.assert_not_called()
    d.start("different", lambda m: d.handle(m, turn, process, respond))
    process.send.assert_not_called()


def test_nonblocking_question_during_browser_approval(channel):
    turn, d, process = channel
    ui = ClientRequests()
    turn.on_question = lambda msg: ui.defer("test", turn.cancelled, msg)
    values = {
        "threadId": "s",
        "turnId": "t",
        "item": {
            "type": "agentMessage",
            "id": "call_1",
            "delivery": "async",
            "questions": [{"title": "Which?", "options": ["a", "b"]}],
        },
    }
    d.question(values)
    d.question(values)
    d.tick(turn, process)
    first = ui.current("test")
    assert first["questions"][0]["options"][1]["label"] == "b"
    msg = website()
    d.collect(msg)

    def review(_):
        assert ui.current("test") is None
        return {"result": {"action": "decline"}}

    d.handle(msg, turn, process, review)
    d.tick(turn, process)
    second = ui.current("test")
    assert first["id"] != second["id"]
    with pytest.raises(KeyError):
        ui.answer("test", first["id"], {"option": "submit", "answers": {"0": "a"}})
    ui.answer("test", second["id"], {"option": "submit", "answers": {"0": "b"}})
    d.tick(turn, process)
    d.tick(turn, process)
    process.request.assert_called_once()
    method, params = process.request.call_args.args
    assert (method, params["threadId"], params["expectedTurnId"]) == (
        "turn/steer",
        "s",
        "t",
    )
    (row,) = json.loads(params["input"][0]["text"].splitlines()[1])
    assert row["answer"] == "b"
    assert json.loads(row["questionItemId"]) == [
        "request_user_input_async",
        "call_1",
        0,
    ]
    assert ui.current("test") is None


def test_progress_never_echoes_code():
    assert (
        tool_progress({"arguments": {"title": "读取测试页", "code": "private"}})
        == "Codex · 读取测试页"
    )
    assert "private" not in tool_progress(
        {"server": "cua_repl", "arguments": {"code": "private"}}
    )
