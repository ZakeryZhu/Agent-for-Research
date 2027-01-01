"""Permission handover for all five clients, with no login or live tool required."""

import json
import uuid
import pytest

from test_client_workspace import client_runtime as client_runtime, finish
from test_research_tools import literature as literature
from zotero_research import client_workspace, client_settings
from zotero_research.api import TaskInput
from zotero_research.client_process import ClientCancelled
from zotero_research.research_tools import ResearchTools


def start(rt, cid, kind, text):
    return rt.chat.start(
        cid,
        TaskInput(
            question=text,
            agent_backend=kind,
            scope={"mode": "all"},
            request_id=str(uuid.uuid4()),
        ),
    )["task_id"]


def mode_id(kind, mode):
    choices = client_settings.choices(kind)
    return {"ask": choices[1], "full": choices[-1], "auto": "follow"}[mode]


def set_mode(rt, kind, mode, visible=True):
    return client_settings.save(
        rt.directory,
        {
            "clients": {
                kind: {
                    "permission_mode": mode_id(kind, mode),
                    "show_thread": visible,
                    "confirm_full_access": mode == "full",
                }
            }
        },
    )


@pytest.mark.parametrize("client", list(client_settings.CLIENTS))
@pytest.mark.parametrize(
    "old,new,visible,partial",
    [
        ("ask", "full", True, True),
        ("full", "ask", False, False),
        ("auto", "ask", True, False),
        ("ask", "auto", False, True),
    ],
)
def test_interrupt_after_partial_or_before_first_token(
    client_runtime, monkeypatch, client, old, new, visible, partial
):
    rt, _ = client_runtime
    cid = rt.store.create_conversation()
    turns = []
    set_mode(rt, client, old, visible)

    def runner(turn):
        turns.append(turn)
        turn.on_session(turn.session or ("before" if len(turns) < 3 else "after"))
        if len(turns) == 1:
            return "公开列表 Paper A, Paper B, Paper C"
        if len(turns) == 2:
            if partial:
                turn.on_delta("我准备去查找正文。")
            set_mode(rt, client, new, visible)
            if partial:
                turn.ensure_active()
            raise ClientCancelled()
        return "Paper C"

    monkeypatch.setitem(client_workspace.RUNNERS, client, runner)
    assert finish(rt, start(rt, cid, client, "列出相关论文"))["status"] == "completed"
    tid = start(rt, cid, client, "找出第三篇论文并概述正文")
    task = finish(rt, tid)
    assert (
        task["end_reason"] == "client_permission_changed" and task["status"] == "failed"
    )
    msg = rt.chat.conversation(cid)["messages"][-1]
    assert "权限已更改" in (msg["incomplete_notice"] or msg["text"])
    assert "继续" in (msg["incomplete_notice"] or msg["text"])
    if partial:
        assert msg["text"] == "我准备去查找正文。"
    with pytest.raises(ValueError, match="not_active"):
        ResearchTools(rt, tid).call("library_list", {})
    assert len(turns) == 2
    assert finish(rt, start(rt, cid, client, "去啊"))["status"] == "completed"
    assert finish(rt, start(rt, cid, client, "继续讲"))["status"] == "completed"
    same_thread = client == "codex" and "auto" not in (old, new)
    assert [t.session for t in turns] == (
        [None, "before", "before", "before"]
        if same_thread
        else [None, "before", None, "after"]
    )
    handover = turns[2]
    assert handover.native_mode == mode_id(client, new)
    assert handover.permissions.mode == "forward"
    if same_thread:
        # Desktop resumes the original conversation after an explicit mode change.
        assert handover.prompt == "去啊"
        assert turns[3].prompt == "继续讲"
    else:
        assert (
            "Paper C" in handover.prompt
            and "找出第三篇论文并概述正文" in handover.prompt
        )
        assert "我准备去查找正文。" not in handover.prompt
        assert (
            "unfinished_user_request" in handover.prompt
            and "CURRENT permissions" not in handover.prompt
        )
    assert "unfinished_user_request" not in turns[3].prompt
    assert (
        finish(rt, start(rt, rt.store.create_conversation(), client, "去啊"))["status"]
        == "completed"
    )
    assert "Paper C" not in turns[-1].prompt and "找出第三篇" not in turns[-1].prompt


@pytest.mark.parametrize("client", list(client_settings.CLIENTS))
def test_unrelated_changes_and_no_crossover(client_runtime, monkeypatch, client):
    rt, _ = client_runtime
    cid = rt.store.create_conversation()
    turns = []
    other = "claude" if client != "claude" else "codex"

    def runner(turn):
        turns.append(turn)
        turn.on_session(turn.session or str(len(turns)))
        return "client-specific secret marker"

    for k in (client, other):
        monkeypatch.setitem(client_workspace.RUNNERS, k, runner)
    set_mode(rt, client, "auto")
    assert finish(rt, start(rt, cid, client, "用户提问"))["status"] == "completed"
    set_mode(rt, other, "auto")
    assert finish(rt, start(rt, cid, client, "继续"))["status"] == "completed"
    assert turns[-1].session == "1" and "secret marker" not in turns[-1].prompt
    assert finish(rt, start(rt, cid, other, "继续"))["status"] == "completed"
    assert "secret marker" not in turns[-1].prompt
    set_mode(rt, client, "ask", False)
    assert finish(rt, start(rt, cid, client, "继续"))["status"] == "completed"
    assert not turns[-1].session and "secret marker" not in turns[-1].prompt


@pytest.mark.parametrize("client", list(client_settings.CLIENTS))
def test_direct_citation_question_keeps_client_native_tools(
    client_runtime, monkeypatch, client
):
    rt, _ = client_runtime
    cid = rt.store.create_conversation()
    turns = []
    set_mode(rt, client, "auto")

    def runner(turn):
        turns.append(turn)
        turn.on_session("new" + str(len(turns)))
        if len(turns) == 1:
            set_mode(rt, client, "ask")
        turn.ensure_active()
        return "没有完成查询"

    monkeypatch.setitem(client_workspace.RUNNERS, client, runner)
    tid = start(rt, cid, client, "查一下这篇的引文网络，列出前五篇")
    assert finish(rt, tid)["end_reason"] == "client_permission_changed"
    finish(rt, start(rt, cid, client, "继续"))
    assert len(turns) == 2 and all(not t.permissions.metadata_only for t in turns)
    assert "trace_citations" not in turns[1].prompt
    assert "Do NOT open a browser" not in turns[1].prompt
    assert all(t.mcp["env"]["ZRA_DIRECT"] == "1" for t in turns)
    assert "列出前五篇" in turns[1].prompt and turns[1].session is None


def test_old_interruption_label_and_failed_text(client_runtime, monkeypatch):
    rt, _ = client_runtime
    cid = rt.store.create_conversation()

    def runner(turn):
        turn.on_session("existing")
        turn.on_delta("我去取其中一篇的公开全文")
        raise RuntimeError("NEVER_SHOW")

    monkeypatch.setitem(client_workspace.RUNNERS, "workbuddy", runner)
    tid = start(rt, cid, "workbuddy", "请联网找论文")
    finish(rt, tid)
    msg = rt.chat.conversation(cid)["messages"][-1]
    assert "回答未完成" in msg["incomplete_notice"] and "NEVER_SHOW" not in json.dumps(
        msg
    )
    rt.store.record_event(
        tid, "客户端", "客户端状态", {"text": "客户端授权设置已更改，请重新发起任务。"}
    )
    legacy = rt.chat.conversation(cid)["messages"][-1]
    assert "权限已更改" in legacy["incomplete_notice"]
    assert legacy["text"] == msg["text"]
