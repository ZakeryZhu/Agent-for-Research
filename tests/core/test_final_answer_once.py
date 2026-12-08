"""Final answers enter future requests once, including real SDK stream chunks."""

import json
import threading
from types import SimpleNamespace

import httpx
import pytest
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_openai import ChatOpenAI

from test_append_conversation_context import config, ResearchStore, task, session
from test_long_answers import response
from thesis_research.conversation_context import (
    _deserialize,
    _serialize,
    ContextConflict,
    finalize_context_turn,
)
from thesis_research.safety import TaskSafety
from thesis_research.streaming import active_turn


def setup_turn(tmp_path):
    cfg = config(
        tmp_path,
        model_context_tokens=100000,
        model_max_output_tokens=20000,
        output_reserve_tokens=20000,
    )
    store = ResearchStore(cfg.sqlite_path)
    cid = store.create_conversation()
    tid = task(store, cid, "Read this paper")
    return cfg, store, cid, tid, session(cfg, store, cid, tid)


def row(store, tid):
    with store.connect() as db:
        return dict(
            db.execute(
                "SELECT * FROM conversation_context_turns WHERE task_id=?", (tid,)
            ).fetchone()
        )


@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
@pytest.mark.parametrize("message_class", [AIMessage, AIMessageChunk])
def test_final_answer_once_in_next_sdk_request_and_raw_archive_preserved(
    tmp_path, protocol, message_class
):
    cfg, store, cid, tid, ctx = setup_turn(tmp_path)
    prefix = [SystemMessage(content="unchanged system prefix")]
    current = [HumanMessage(content="Read this paper")]
    sent_before_answer = ctx.prepare(prefix, current)
    ctx.save_response(message_class(content="RESEARCH_COMPLETE: raw answer"))
    original = row(store, tid)["original_messages_json"]
    finalize_context_turn(store, tid, "Audited final answer", [], "completed")
    first_finalized = row(store, tid)["messages_json"]
    finalize_context_turn(store, tid, "Audited final answer", [], "completed")
    assert row(store, tid)["messages_json"] == first_finalized
    assert row(store, tid)["original_messages_json"] == original
    assert "RESEARCH_COMPLETE: raw answer" in original
    store.finish_task(tid, "completed", "done", "Audited final answer")
    next_tid = task(store, cid, "Follow up")
    follow = session(cfg, store, cid, next_tid)
    messages = follow.prepare(prefix, [HumanMessage(content="Follow up")])
    assert _serialize(messages[: len(sent_before_answer)]) == _serialize(
        sent_before_answer
    )
    assert [m.content for m in messages if isinstance(m, AIMessage)] == [
        "Audited final answer"
    ]
    model = ChatOpenAI(
        model="offline",
        api_key="offline",
        base_url="https://offline.invalid/v1",
        use_responses_api=protocol == "responses",
    )
    payload = model._get_request_payload(messages)
    wire = payload["input"] if protocol == "responses" else payload["messages"]
    assistants = [m for m in wire if m.get("role") == "assistant"]
    assert len(assistants) == 1
    assert "Audited final answer" in json.dumps(assistants)
    assert "raw answer" not in json.dumps(assistants)
    assert follow.version == 0 and not follow.safety.requests


def test_real_sdk_sse_chunks_are_finalized_once(tmp_path):
    cfg, store, cid, tid, ctx = setup_turn(tmp_path)
    inputs = ctx.prepare(
        [SystemMessage(content="fixed")], [HumanMessage(content="Read this paper")]
    )
    calls, deltas = [], []
    script = [
        dict(
            parts=["RESEARCH_COM", "PLETE: 流式", "最终答案。"],
            finish="stop",
            tokens=12,
        )
    ]
    token = active_turn.set(
        SimpleNamespace(
            task_id=tid, cancelled=threading.Event(), on_delta=deltas.append
        )
    )
    try:
        with httpx.Client(
            transport=httpx.MockTransport(lambda req: response(req, calls, script))
        ) as client:
            model = ChatOpenAI(
                model="offline",
                api_key="offline",
                base_url="https://offline.invalid/v1",
                http_client=client,
                max_retries=0,
            )
            answer = TaskSafety(cfg, store, tid).invoke(model, inputs)
    finally:
        active_turn.reset(token)
    assert isinstance(answer, AIMessageChunk) and answer.type == "AIMessageChunk"
    assert "".join(deltas) == "流式最终答案。"
    ctx.save_response(answer)
    finalize_context_turn(store, tid, "流式最终答案。", [], "completed")
    saved = _deserialize(row(store, tid)["messages_json"])
    assert [m.content for m in saved if isinstance(m, AIMessage)] == ["流式最终答案。"]
    assert len(calls) == 1


@pytest.mark.parametrize("message_class", [AIMessage, AIMessageChunk])
def test_continuation_keeps_combined_answer_once(tmp_path, message_class):
    cfg, store, cid, tid, ctx = setup_turn(tmp_path)
    user = HumanMessage(content="Read this paper")
    previous = message_class(content="first part")
    ctx.prepare(
        [SystemMessage(content="fixed")],
        [user, previous, HumanMessage(content="程序续写提示：接着写完")],
    )
    ctx.save_current()
    original = row(store, tid)["original_messages_json"]
    ctx.save_response(AIMessageChunk(content="first part + second part"))
    finalize_context_turn(store, tid, "first part + second part", [], "completed")
    saved = _deserialize(row(store, tid)["messages_json"])
    assert [m.content for m in saved] == ["Read this paper", "first part + second part"]
    assert "first part" in original and "程序续写提示" in original


@pytest.mark.parametrize(
    "status,answer",
    [
        ("completed", "visible answer"),
        ("stopped", "partial answer"),
        ("failed", "partial answer"),
        ("budget_exhausted", "partial answer"),
        ("failed", ""),
    ],
)
def test_statuses_publish_at_most_one_answer(tmp_path, status, answer):
    _, store, _, tid, ctx = setup_turn(tmp_path)
    ctx.save_current(
        [HumanMessage(content="Read this paper"), AIMessageChunk(content="raw stream")]
    )
    original = row(store, tid)["original_messages_json"]
    finalize_context_turn(store, tid, answer, [], status)
    saved = row(store, tid)
    assert [
        m.content
        for m in _deserialize(saved["messages_json"])
        if isinstance(m, AIMessage)
    ] == [answer]
    assert saved["completed"] == int(status == "completed" and bool(answer))
    assert saved["status"] == status and saved["original_messages_json"] == original


def test_complete_tool_group_is_preserved_and_final_answer_added_once(tmp_path):
    _, store, _, tid, ctx = setup_turn(tmp_path)
    group = [
        HumanMessage(content="Read this paper"),
        AIMessage(content="", tool_calls=[dict(id="read1", name="read", args={})]),
        ToolMessage(content="exact evidence", tool_call_id="read1", name="read"),
    ]
    ctx.save_current(group)
    finalize_context_turn(store, tid, "Evidence-based answer", [], "completed")
    saved = _deserialize(row(store, tid)["messages_json"])
    assert _serialize(saved[:-1]) == _serialize(group)
    assert saved[-1].content == "Evidence-based answer"


def test_unanswered_tool_call_is_not_replaced_by_final_answer(tmp_path):
    _, store, _, tid, ctx = setup_turn(tmp_path)
    ctx.save_current([HumanMessage(content="Read this paper")])
    messages = [
        HumanMessage(content="Read this paper"),
        AIMessage(content="", tool_calls=[dict(id="pending", name="read", args={})]),
    ]
    with store.connect() as db:
        db.execute(
            "UPDATE conversation_context_turns SET messages_json=? WHERE task_id=?",
            (_serialize(messages), tid),
        )
    with pytest.raises(ContextConflict):
        finalize_context_turn(store, tid, "must not replace tool", [], "completed")
    assert row(store, tid)["messages_json"] == _serialize(messages)


@pytest.mark.parametrize(
    "stream",
    [
        AIMessage(
            content="",
            invalid_tool_calls=[
                dict(id="invalid", name="read", args="{", error="incomplete")
            ],
        ),
        AIMessageChunk(
            content="",
            tool_call_chunks=[dict(index=0, id="partial", name="read", args="{")],
        ),
    ],
)
def test_incomplete_tool_payload_is_not_mistaken_for_prose(tmp_path, stream):
    _, store, _, tid, ctx = setup_turn(tmp_path)
    ctx.save_current([HumanMessage(content="Read this paper"), stream])
    finalize_context_turn(store, tid, "stopped notice", [], "stopped")
    saved = _deserialize(row(store, tid)["messages_json"])
    assert _serialize(saved[:-1]) == _serialize(
        [HumanMessage(content="Read this paper"), stream]
    )
    assert saved[-1].content == "stopped notice"


def test_existing_duplicate_history_and_earlier_prefix_are_not_migrated(tmp_path):
    cfg, store, cid, old, ctx = setup_turn(tmp_path)
    legacy = [
        HumanMessage(content="Read this paper"),
        AIMessageChunk(content="legacy original"),
        AIMessage(content="legacy duplicate"),
    ]
    ctx.save_current(legacy)
    store.finish_task(old, "completed", "done", "legacy duplicate")
    before = row(store, old)
    new = task(store, cid, "new question")
    ctx = session(cfg, store, cid, new)
    prefix = [SystemMessage(content="fixed")]
    first = ctx.prepare(prefix, [HumanMessage(content="new question")])
    assert _serialize(first[1:-1]) == _serialize(legacy)
    ctx.save_response(AIMessageChunk(content="new raw answer"))
    finalize_context_turn(store, new, "new final answer", [], "completed")
    store.finish_task(new, "completed", "done", "new final answer")
    again = task(store, cid, "another question")
    follow = session(cfg, store, cid, again)
    second = follow.prepare(prefix, [HumanMessage(content="another question")])
    assert _serialize(second[: len(first)]) == _serialize(first)
    assert [m.content for m in second if isinstance(m, AIMessage)] == [
        "legacy original",
        "legacy duplicate",
        "new final answer",
    ]
    assert row(store, old) == before
    assert follow.version == 0 and not follow.safety.requests
