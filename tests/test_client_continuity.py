"""A new paper changes the active tools, never the identity of a chat."""

import uuid

import pytest

from test_client_workspace import client_runtime as client_runtime, finish
from test_research_tools import literature as literature
from thesis_research.openalex import OpenAlex
from zotero_research import client_settings, client_workspace
from zotero_research.api import TaskInput
from zotero_research.client_interaction import claude_request
from zotero_research.client_permissions import TurnPermissions
from zotero_research.client_process import ClientError
from zotero_research.continuity import plan_for
from zotero_research.research_tools import ResearchTools, _same_attachment


@pytest.mark.parametrize(
    "kind", ["codex", "claude", "antigravity", "deepseek", "workbuddy"]
)
def test_follow_paper_and_recall_within_thread(client_runtime, monkeypatch, kind):
    rt, record = client_runtime
    source = rt.registry.rows(True)[0]["source_id"]
    second = dict(
        record, attachment_key="PDF00002", item_key="PAPER002", title="Second paper"
    )
    rt.registry.reconcile([record, second])
    other = next(
        row["source_id"] for row in rt.registry.rows(True) if row["source_id"] != source
    )
    cid = rt.store.create_conversation()
    turns = []
    selections = []

    def blocked(*args):
        raise AssertionError("client call reached the backend's citation search")

    monkeypatch.setattr(OpenAlex, "resolve", blocked)
    monkeypatch.setattr(OpenAlex, "neighbors", blocked)

    def agent(turn):
        turns.append(turn)
        turn.on_session("thread1")
        tool = ResearchTools(rt, turn.current_task)
        selections.append(tool.call("library_list", {})["documents"][0]["title"])
        return "Work number 11"

    monkeypatch.setitem(client_workspace.RUNNERS, kind, agent)
    first = "谁引用了这篇文献？列出前五篇"
    tasks = []
    for sid, q in [
        (source, first),
        (other, "这篇呢？"),
        (other, "刚才引用它的文献中，排名第三篇的题名和 DOI 是什么？"),
        (other, "概括一下选中的论文"),
    ]:
        tid = rt.chat.start(
            cid,
            TaskInput(
                question=q,
                request_id=str(uuid.uuid4()),
                agent_backend=kind,
                scope={"mode": "attachments", "source_ids": [sid]},
            ),
        )["task_id"]
        task = finish(rt, tid)
        assert task["status"] == "completed", task["result"]
        tasks.append(tid)
    assert selections == [record["title"]] + [second["title"]] * 3
    assert [t.session for t in turns] == [None, "thread1", "thread1", "thread1"]
    assert [t.current_task for t in turns] == tasks
    assert all(
        t.permissions.mode == "forward" and not t.permissions.metadata_only
        for t in turns
    )
    assert all(
        "ZRA_CITATION_TASK" not in t.mcp["env"]
        and t.mcp["env"].get("ZRA_OPENALEX") == "1"
        for t in turns
    )
    assert all(t.chat_title == "[Zotero] " + first for t in turns)
    with pytest.raises(ValueError, match="not_active"):
        ResearchTools(rt, tasks[0]).call("trace_citations", {})
    assert plan_for(rt.store, cid, "这篇呢") is None


def test_legacy_follow_up_and_reading_intent(client_runtime):
    rt, _ = client_runtime
    cid = rt.store.create_conversation()
    assert not plan_for(rt.store, cid, "这篇呢?")
    tid = rt.store.create_task(
        "谁引用了 W10？列出前三篇", "AGENT", "test", "OpenAlex", cid
    )
    rt.store.finish_task(tid, "completed", "done", "**OpenAlex** A B C")
    with rt.store.connect() as db:
        db.execute(
            "UPDATE research_tasks SET route_reason='openalex:index' WHERE task_id=?",
            (tid,),
        )
    for q in ["那这篇呢？", "这篇呢", "What about this one?", "How about this paper?"]:
        plan = plan_for(rt.store, cid, q)
        assert plan and plan["repeat"] and plan["seed"] == ""
        assert (
            plan["options"]["limit"] == 3
            and plan["options"]["direction"] == "citations"
        )
    assert plan_for(rt.store, cid, "这篇呢，前两篇")["options"]["limit"] == 2
    for q in [
        "刚才的第三篇是哪一篇？",
        "What was the DOI of the third paper on that list?",
    ]:
        assert plan_for(rt.store, cid, q)["recall"]
    for q in [
        "找第三篇全文，概述正文",
        "仔细阅读第二篇，分析观点",
        "Summarize the first paper",
    ]:
        assert plan_for(rt.store, cid, q) is None
    assert plan_for(rt.store, rt.store.create_conversation(), "这篇呢") is None


def test_metadata_only_accepts_first_digest_but_never_content_or_changed_pdf():
    row = dict(
        library_id=1,
        source_id="a",
        attachment_key="ak",
        path="a.pdf",
        revision=1,
        size=10,
        mtime=100,
        metadata={"title": "a"},
        sha256=None,
    )
    hashed = dict(row, sha256="a" * 64)
    assert _same_attachment(row, hashed, metadata_only=True)
    assert not _same_attachment(row, hashed, metadata_only=False)
    assert not _same_attachment(dict(row, sha256="b" * 64), hashed, metadata_only=True)
    for k in row.keys() - {"sha256"}:
        assert not _same_attachment(row, dict(hashed, **{k: None}), metadata_only=True)


@pytest.mark.parametrize("tool", ["WebFetch", "WebSearch", "Bash", "Browser"])
def test_no_browser_or_shell_approval_for_metadata(tool):
    msg = {
        "request_id": "1",
        "request": {
            "subtype": "can_use_tool",
            "tool_name": tool,
            "input": {"url": "https://example.org"},
        },
    }
    result = claude_request(
        msg,
        lambda _: pytest.fail("unexpected review"),
        TurnPermissions(mode="auto", metadata_only=True),
    )
    assert result["response"]["response"]["behavior"] == "deny"


def test_codex_visibility_is_separate_from_permissions(tmp_path):
    cfg = client_settings.read(tmp_path)["clients"]["codex"]
    assert cfg["show_thread"] is True
    client_settings.save(tmp_path, {"clients": {"codex": {"show_thread": False}}})
    new = client_settings.read(tmp_path)["clients"]["codex"]
    assert new["show_thread"] is False
    assert client_settings.permission_scope(new) == client_settings.permission_scope(
        cfg
    )
    with pytest.raises(ClientError):
        client_settings.save(tmp_path, {"clients": {"codex": {"show_thread": "false"}}})
    tracker = client_workspace.Sessions(tmp_path)
    assert not tracker.is_archived("personal")
    tracker.mark_archived("test", True)
    assert client_workspace.Sessions(tmp_path).is_archived("test")
    tracker.mark_archived("test", False)
    assert not tracker.is_archived("test")


@pytest.mark.parametrize(
    "scenario,expected",
    [
        ("recall", 2),
        ("invalid_twice", 2),
        ("not_recall", 1),
        ("started", 1),
        ("tool", 1),
        ("other_reason", 1),
    ],
)
def test_only_regenerate_unpublished_citation_followup(scenario, expected):
    from types import SimpleNamespace
    from langchain_core.messages import AIMessage, HumanMessage
    from thesis_research.completion import continue_main_response
    from thesis_research.streaming import active_turn

    calls = []
    events = []

    def invoke(model, messages, *, gate, **kwargs):
        calls.append(messages)
        if scenario == "started":
            gate.add("RESEARCH_COMPLETE:\n已公开部分")
        if scenario == "tool":
            gate.add("", tools=True)
        if scenario == "other_reason":
            raise ValueError("model_stream_content_filter")
        if len(calls) == 1 or scenario == "invalid_twice":
            gate.add("未公开的草稿")
            raise ValueError("missing_public_answer_marker")
        assert not gate.raw and not gate.published
        assert "未公开的草稿" not in str(messages)
        assert "RESEARCH_COMPLETE:" in messages[-1].content
        return AIMessage(content="RESEARCH_COMPLETE:\n第三篇题名和 DOI。")

    turn = SimpleNamespace(
        task_id="p", citation_plan={"recall": scenario != "not_recall"}
    )
    safety = SimpleNamespace(
        task_id="p",
        _invoke_once=invoke,
        store=SimpleNamespace(record_event=lambda *a: events.append(a)),
    )
    token = active_turn.set(turn)

    def run():
        return continue_main_response(
            safety,
            None,
            [HumanMessage(content="第三篇呢")],
            kind="main",
            output_limit=None,
        )

    try:
        if scenario == "recall":
            assert "第三篇" in run().content
        else:
            with pytest.raises(
                ValueError,
                match="missing_public_answer_marker|model_stream_content_filter",
            ):
                run()
        assert len(calls) == expected and len(events) == expected - 1
    finally:
        active_turn.reset(token)
