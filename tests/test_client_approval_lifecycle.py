"""Task-level approval isolation, settings changes and real pipe lifetimes."""

from concurrent.futures import ThreadPoolExecutor
import json
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from test_client_interaction import wait_request
from test_client_workspace import client_runtime as client_runtime, ask, finish
from test_codex_grants import origin_request, command_request
from test_research_tools import literature as literature
from zotero_research import client_requests, client_settings, client_workspace
from zotero_research.client_adapters import ClientTurn
from zotero_research.client_interaction import codex_request
from zotero_research.client_permissions import TurnPermissions, requires_review
from zotero_research.client_process import (
    ClientCancelled,
    ClientError,
    JsonProcess,
    RequestIds,
)
from zotero_research.client_requests import ClientRequests

PROMPT = {
    "title": "Tool",
    "action": "Read?",
    "options": [{"id": "allow"}, {"id": "reject"}],
}


def make_turn(tmp_path, prompt, mode="full"):
    return ClientTurn(
        "client",
        tmp_path,
        "",
        None,
        {},
        "question",
        threading.Event(),
        lambda _: None,
        lambda _: None,
        lambda _: None,
        permissions=TurnPermissions(mode),
        on_request=prompt,
    )


@pytest.mark.parametrize("mode", ["auto", "full", "ask"])
def test_chrome_prompt_retries_never_replay_a_one_shot(tmp_path, mode):
    seen = []
    turn = make_turn(
        tmp_path, lambda req: seen.append(req) or {"option": "allow"}, mode
    )

    def request(n):
        msg = origin_request(tool_name=None, tool_params=None)
        msg["id"] = n
        return codex_request(msg, turn.ask, {}, turn.permissions)["result"]

    assert request(1) == request(2) == {"action": "accept"}
    assert "_operation" not in seen[0] and not seen[0].get("repeat")
    assert seen[1]["repeat_count"] == 2
    assert request(3) == request(4) == {"action": "accept"}
    assert len(seen) == 4


def test_refusal_precedes_automatic_origin_grants_and_does_not_cross_sites(tmp_path):
    seen = []
    turn = make_turn(tmp_path, lambda req: seen.append(req) or {"option": "reject"})

    def request(**meta):
        return codex_request(origin_request(**meta), turn.ask, {}, turn.permissions)[
            "result"
        ]

    assert request(codex_sensitive_action=True)["action"] == "decline"
    assert request()["action"] == "cancel"
    assert (
        request(tool_params={"origin": "https://other.example.org"})["action"]
        == "accept"
    )
    assert len(seen) == 1


@pytest.mark.parametrize(
    "flag",
    [
        {"annotations": {"destructiveHint": True}},
        {"toolAnnotations": {"readOnlyHint": False}},
        {"_meta": {"annotations": {"requiresConfirmation": True}}},
        {"_meta": {"isSensitive": "false"}},
        {"tool_annotations": None},
        {"additionalPermissions": {"network": {}}},
    ],
)
def test_stricter_nested_annotation_wins(flag):
    assert requires_review({"readOnlyHint": True}, flag)
    assert not requires_review(
        {"_meta": {"annotations": {"destructiveHint": False, "readOnlyHint": True}}}
    )


def test_old_command_details_cannot_be_replaced_by_a_safer_command(tmp_path):
    turn = make_turn(tmp_path, lambda _: {"option": "reject"})
    items = {"job": {"command": "unknown", "cwd": "here"}}
    result = codex_request(
        command_request(itemId="job"), turn.ask, items, turn.permissions
    )
    assert result["result"]["decision"] == "decline"
    retry = codex_request(
        command_request(itemId="retry", cwd="here"), turn.ask, {}, turn.permissions
    )
    assert retry["result"]["decision"] == "decline"


@pytest.mark.parametrize("kind", list(client_settings.CLIENTS))
def test_reenable_and_stale_window_require_current_user_authority(tmp_path, kind):
    cfg = client_settings.read(tmp_path)
    row = cfg["clients"][kind]
    full = client_settings.choices(kind)[-1]
    row.update(permission_mode=full, confirm_full_access=True)
    saved = client_settings.save(tmp_path, cfg)["clients"][kind]
    token = client_settings.permission_scope(saved)
    assert saved["permission_policy_version"] == 3
    client_settings.save(tmp_path, {"clients": {kind: {"enabled": False}}})
    with pytest.raises(ClientError, match="其他窗口"):
        client_settings.save(
            tmp_path,
            {
                "clients": {
                    kind: {
                        **row,
                        "expected_permission_revision": saved["permission_revision"],
                    }
                }
            },
        )
    reenabled = client_settings.save(tmp_path, {"clients": {kind: {"enabled": True}}})
    assert reenabled["clients"][kind]["enabled"]
    assert reenabled["clients"][kind]["permission_mode"] == client_settings.selected(
        kind, "ask"
    )
    with pytest.raises(ClientError, match="完全访问"):
        client_settings.save(tmp_path, {"clients": {kind: {"permission_mode": full}}})
    client_settings.save(tmp_path, cfg)
    with pytest.raises(ClientError, match="已更改"):
        client_settings.check_scope(tmp_path, kind, token)


def test_revocation_expires_pending_question_and_does_not_resume_session(
    client_runtime, monkeypatch
):
    rt, _ = client_runtime
    sessions = []

    def runner(turn):
        sessions.append(turn.session)
        turn.on_session("saved-thread")
        if len(sessions) == 1:
            turn.ask(PROMPT)
        return "OK"

    monkeypatch.setitem(client_workspace.RUNNERS, "codex", runner)
    cid = rt.store.create_conversation()
    tid = ask(rt, cid)
    broker = rt.chat.client_requests
    pending = wait_request(broker, tid)

    def change(kind, mode):
        client_settings.save(
            rt.directory, {"clients": {kind: {"permission_mode": mode}}}
        )

    change("claude", "auto")
    assert broker.current(tid)["id"] == pending["id"]
    change("codex", "auto_review")
    change("codex", "user")
    assert finish(rt, tid)["status"] == "failed"
    assert broker.current(tid) is None
    with pytest.raises(KeyError):
        broker.answer(tid, pending["id"], {"option": "allow"})
    assert finish(rt, ask(rt, cid))["status"] == "completed"
    assert sessions == [None, None]


def test_expired_answers_are_rejected_even_before_the_waiter_wakes(monkeypatch):
    now = [10]
    monkeypatch.setattr(
        client_requests, "time", SimpleNamespace(monotonic=lambda: now[0])
    )
    broker = ClientRequests()
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(broker.ask, "task", threading.Event(), PROMPT)
        rid = wait_request(broker, "task")["id"]
        with broker.condition:
            now[0] += 1800
            assert broker.current("task") is None
            with pytest.raises(KeyError):
                broker.answer("task", rid, {"option": "allow"})
        with pytest.raises(ClientError, match="超时"):
            future.result(2)


@pytest.mark.parametrize(
    "message,withdraw",
    [
        (
            {"id": 0, "method": "session/request_permission"},
            {"method": "$/cancelRequest", "params": {"id": 0}},
        ),
        (
            {"id": 1, "method": "mcpServer/elicitation/request"},
            {"method": "serverRequest/resolved", "params": {"requestId": 1}},
        ),
        (
            {"type": "control_request", "request_id": "x"},
            {"type": "control_cancel_request", "request_id": "x"},
        ),
    ],
)
def test_pending_duplicate_cancel_and_reuse(message, withdraw):
    registry = RequestIds()
    assert registry.collect(message)
    assert not registry.collect(message)
    registry.active = registry.key(message)
    registry.check()
    registry.collect(withdraw)
    with pytest.raises(ClientCancelled):
        registry.check()
    with pytest.raises(ClientCancelled):
        registry.finish()
    registry.finish(cancelling=True)
    assert registry.collect(message)
    registry.active = registry.key(message)
    registry.check()
    with pytest.raises(ClientError):
        registry.collect({**message, "params": {"new": True}})
    with pytest.raises(ClientCancelled):
        registry.check()


def test_transport_deadline_applies_to_the_reply_even_when_zotero_is_waiting():
    registry = RequestIds()
    registry.collect({"id": 3, "method": "session/request_permission"})
    registry.active = 3
    registry.deadline = time.monotonic() - 1
    with pytest.raises(ClientError, match="超时"):
        registry.finish()
    registry.finish(cancelling=True)
    registry.check()


@pytest.mark.parametrize("withdraw", [True, False])
def test_real_subprocess_withdrawal_or_disconnect_clears_pending(tmp_path, withdraw):
    wire = {"method": "session/request_permission", "params": {}, "id": 9}
    script = """import sys,time,json
print(sys.argv[1],flush=True)
print(sys.argv[1],flush=True)
sys.stdin.readline()
if sys.argv[2]=='cancel':
    print(json.dumps({'method':'$/cancelRequest','params':{'id':9}}),flush=True)
    sys.stdin.readline()
"""
    broker = ClientRequests()
    turn = make_turn(
        tmp_path,
        lambda req: broker.ask("t", turn.cancelled, req, check=turn.ensure_active),
    )
    command = [
        sys.executable,
        "-u",
        "-c",
        script,
        json.dumps(wire),
        "cancel" if withdraw else "disconnect",
    ]
    with (
        JsonProcess(command, tmp_path, turn.cancelled) as proc,
        ThreadPoolExecutor(1) as pool,
    ):
        turn.attach(proc)
        proc.server_request = lambda msg: turn.ask(PROMPT)
        future = pool.submit(proc.dispatch, proc.receive(time.monotonic() + 10))
        pending = wait_request(broker, "t")
        proc.send({"method": "test/release"})
        with pytest.raises(ClientCancelled if withdraw else ClientError):
            future.result(timeout=5)
        assert broker.current("t") is None
        with pytest.raises(KeyError):
            broker.answer("t", pending["id"], {"option": "allow"})
        assert not any(item == wire for item in list(proc.messages.queue))
    assert proc.process.poll() is not None
    assert not proc.reader.is_alive()
