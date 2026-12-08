import json
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from test_append_conversation_context import (
    config,
    ResearchStore,
    seed,
    task,
    session,
    Rag,
    CID,
)
from thesis_research.conversation_context import (
    finalize_context_turn,
    _serialize,
    _validate_protocol,
)


@pytest.mark.parametrize("status", ["failed", "stalled", "budget_exhausted"])
def test_interrupted_old_turn_does_not_block_later_completed_history(tmp_path, status):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    before = seed(store, chat, "before-interruption", "a" * 900)
    interrupted = task(store, chat, "unfinished-question")
    old = session(cfg, store, chat, interrupted)
    evidence = "unprocessed evidence " * 45
    messages = [
        HumanMessage(content="unfinished-question"),
        AIMessage(
            content="", tool_calls=[{"id": "old-call", "name": "get_chunk", "args": {}}]
        ),
        ToolMessage(
            content=json.dumps(
                {
                    "items": [
                        {
                            "chunk_id": "unavailable",
                            "text_range": [0, len(evidence)],
                            "text": evidence,
                        }
                    ]
                }
            ),
            tool_call_id="old-call",
            name="get_chunk",
        ),
    ]
    old.save_current(messages)
    finalize_context_turn(store, interrupted, "", [], status)
    store.finish_task(interrupted, status, "interrupted", "")
    later = [seed(store, chat, f"after-{n}", "b" * 900) for n in range(6)]
    current = task(store, chat, "new-question")
    ctx = session(cfg, store, chat, current)
    result = ctx.prepare(
        [SystemMessage(content="fixed")], [HumanMessage(content="new-question")]
    )
    assert ctx.safety.estimate(result) < ctx.capacity.trigger_tokens
    assert [row["task_id"] for row in ctx.summaries] == [before, *later[:-1]]
    # No answer is invented for the interruption; its original protocol and
    # unprocessed evidence remain between the earlier and later summaries.
    assert result[1].content.index("before-interruption") >= 0
    assert _serialize(result[2:5]) == _serialize(messages)
    assert "after-0" in result[5].content
    assert result[6].content == "after-5"
    assert result[-1].content == "new-question"
    _validate_protocol(result)
    with store.connect() as db:
        row = db.execute(
            "SELECT messages_json,original_messages_json,completed,answer FROM conversation_context_turns WHERE task_id=?",
            (interrupted,),
        ).fetchone()
        assert tuple(row) == (_serialize(messages), _serialize(messages), 0, "")
        diag = json.loads(
            db.execute(
                "SELECT diagnostics_json FROM conversation_compactions WHERE task_id=?",
                (current,),
            ).fetchone()[0]
        )
    assert diag["retained_incomplete_task_ids"] == [interrupted]
    assert diag["retained_incomplete_tokens"] > 900
    assert diag["recent_tokens"] < 1200
    # Restarting the same task neither recompresses nor changes its prefix.
    restored = session(cfg, store, chat, current)
    assert _serialize(
        restored.prepare(
            [SystemMessage(content="fixed")], [HumanMessage(content="new-question")]
        )
    ) == _serialize(result)
    assert not restored.safety.requests
    restored.save_current(
        [HumanMessage(content="new-question"), AIMessage(content="done")]
    )
    finalize_context_turn(store, current, "done", [], "completed")
    store.finish_task(current, "completed", "done", "done")
    next_id = task(store, chat, "follow-up")
    follow = session(cfg, store, chat, next_id)
    next_messages = follow.prepare(
        [SystemMessage(content="fixed")], [HumanMessage(content="follow-up")]
    )
    assert _serialize(next_messages[: len(result) - 1]) == _serialize(result[:-1])
    assert not follow.safety.requests


def test_multiple_interruptions_keep_original_order_across_summary_groups(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    current = task(store, chat)
    ctx = session(cfg, store, chat, current)
    turns = [
        {
            "task_id": str(n),
            "ordinal": n,
            "messages_json": _serialize([HumanMessage(content=f"q{n}")]),
        }
        for n in range(6)
    ]
    summaries = [
        {
            "task_id": str(n),
            "ordinal": n,
            "summary": {"question": f"q{n}", "answer": f"a{n}", "references": []},
        }
        for n in (0, 2, 3, 5)
    ]
    history = ctx._history(turns, summaries)
    assert len(history) == 5
    assert "q0" in history[0].content and history[1].content == "q1"
    assert history[2].content.index("q2") < history[2].content.index("q3")
    assert history[3].content == "q4" and "q5" in history[4].content
    assert all(f'"answer":"a{n}"' not in _serialize(history) for n in (1, 4))


def test_pruning_failed_history_uses_verified_completed_read_but_keeps_unprocessed_evidence(
    tmp_path,
):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    current = task(store, chat)
    body = "Previously processed body." * 30
    ctx = session(cfg, store, chat, current, rag=Rag(body))

    def result(call, text=body):
        return ToolMessage(
            content=json.dumps(
                {
                    "items": [
                        {"chunk_id": CID, "text_range": [0, len(text)], "text": text},
                        {"chunk_id": "missing", "text_range": [0, 6], "text": "unread"},
                    ],
                    "diagnostics": {"elapsed": 123},
                }
            ),
            tool_call_id=call,
            name="get_chunk",
        )

    messages = [
        HumanMessage(content="old-question"),
        AIMessage(
            content="", tool_calls=[{"id": "a", "name": "get_chunk", "args": {}}]
        ),
        result("a"),
    ]
    done = {
        "task_id": "completed-task",
        "completed": 1,
        "messages_json": _serialize(messages),
        "original_messages_json": _serialize(messages),
    }
    processed = ctx._processed_spans([done])
    pruned = ctx._prune(
        messages, "failed-task", False, historical=True, processed_spans=processed
    )
    payload = json.loads(pruned[-1].content)
    assert "diagnostics" not in payload and "text" not in payload["items"][0]
    assert payload["items"][0]["processed_task_id"] == "completed-task"
    assert payload["items"][1]["text"] == "unread"
    # A current task or an inaccessible/changed source cannot use this rule.
    current_payload = json.loads(
        ctx._prune(messages, "current", False, processed_spans=processed)[-1].content
    )
    assert (
        current_payload["items"][0]["text"] == body and "diagnostics" in current_payload
    )
    ctx.rag = Rag("Changed source")
    assert (
        json.loads(
            ctx._prune(
                messages,
                "failed-task",
                False,
                historical=True,
                processed_spans=processed,
            )[-1].content
        )["items"][0]["text"]
        == body
    )


def test_pruning_exact_duplicate_tools_keeps_newest_result_and_protocol(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    current = task(store, chat)
    ctx = session(cfg, store, chat, current)
    payload = json.dumps(
        {
            "candidates": [
                {
                    "title": "Actual result",
                    "url": "https://example.org/paper",
                    "snippet": "Original search snippet. " * 30,
                }
            ]
        }
    )
    messages = [HumanMessage(content="q")]
    for ident in ("a", "b"):
        messages.extend(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": ident,
                            "name": "search_online_papers",
                            "args": {"query": "same"},
                        }
                    ],
                ),
                ToolMessage(content=payload, tool_call_id=ident),
            ]
        )
    pruned = ctx._prune(messages, "old-task", False, historical=True)
    assert json.loads(pruned[2].content)["duplicate_tool_call_id"] == "b"
    assert pruned[4].content == payload
    assert _serialize(messages[4:]) == _serialize(pruned[4:])
    _validate_protocol(pruned)
    short = [
        HumanMessage(content="q"),
        AIMessage(
            content="",
            tool_calls=[
                {"id": "a", "name": "search", "args": {}},
                {"id": "b", "name": "search", "args": {}},
            ],
        ),
        ToolMessage(content="[]", tool_call_id="a"),
        ToolMessage(content="[]", tool_call_id="b"),
    ]
    assert _serialize(
        ctx._prune(short, "old-task", False, historical=True)
    ) == _serialize(short)
