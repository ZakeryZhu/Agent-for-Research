import json
import hashlib
from dataclasses import replace

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from thesis_research.config import ResearchConfig
from thesis_research.context_manager import ContextManager
from thesis_research.conversation_context import (
    ConversationContext,
    ContextConflict,
    finalize_context_turn,
)
from thesis_research.model_capacity import TokenEstimator
from thesis_research.store import ResearchStore


CID = "doc_aaaaaaaaaaaaaaaa_chunk_0001"


def config(tmp_path, **updates):
    return replace(
        ResearchConfig(
            data_dir=tmp_path,
            sqlite_path=tmp_path / "history.db",
            checkpoint_path=tmp_path / "graph.db",
            agent_provider="openai_compatible",
            agent_model="configured-model",
            agent_api_base="https://invalid.example",
            agent_api_key="test",
            model_context_tokens=6000,
            model_max_output_tokens=1000,
            output_reserve_tokens=1000,
            context_safety_margin=500,
            recent_history_ratio=0.16,
        ),
        **updates,
    )


class Rag:
    def __init__(self, text=""):
        self.text = text

    def get_chunk(self, cid):
        return (
            {
                "chunk_id": cid,
                "document_name": "Actual paper",
                "normalized_text": self.text,
            }
            if cid == CID
            else None
        )


class Safety:
    def __init__(self, cfg, response=None, calls=0):
        self.estimator = TokenEstimator(cfg)
        self.requests = []
        self.response = response
        self.calls = calls

    def estimate(self, messages, model=None):
        return self.estimator.messages(messages, model)

    def state(self):
        return {"model_calls": self.calls}

    def invoke(self, model, messages, *, kind, output_limit):
        self.requests.append((model, kind, output_limit))
        self.calls += 1
        rows = json.loads(messages[-1].content)
        result = [
            {
                "question": row["question"][:20],
                "answer": "Verified conclusion; uncertainty retained.",
                "references": [],
            }
            for row in rows
        ]
        return AIMessage(
            content=self.response if self.response is not None else json.dumps(result)
        )


def seed(store, conversation, question, answer, sources=None):
    tid = store.create_task(question, "AGENT", "test", "configured-model", conversation)
    store.add_conversation_message(conversation, "user", question, task_id=tid)
    store.finish_task(tid, "completed", "done", answer)
    store.add_conversation_message(
        conversation, "assistant", answer, task_id=tid, source_chunk_ids=sources or []
    )
    return tid


def task(store, conversation, question="Current question"):
    tid, _, _ = store.prepare_chat_turn(
        conversation, question, "configured-model", question, None
    )
    return tid


def session(cfg, store, conversation, tid, rag=None, safety=None):
    safety = safety or Safety(cfg)
    return ConversationContext(
        cfg, store, rag or Rag(), safety, object(), conversation, tid
    )


def test_new_memory_route_never_instantiates_or_calls_legacy_model(tmp_path):
    class Forbidden:
        def __getattr__(self, _):
            raise AssertionError("legacy memory was accessed")

    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    result = ContextManager(
        cfg, store, Forbidden(), retrieval=Forbidden(), model=Forbidden()
    ).build("q", "chat", "task")
    assert result["mode"] == "append"
    assert result["selected_research_memory_ids"] == []


def test_below_threshold_keeps_all_turns_and_stable_prefix(tmp_path):
    cfg = config(
        tmp_path,
        model_context_tokens=100000,
        model_max_output_tokens=20000,
        output_reserve_tokens=20000,
    )
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    for n in range(12):
        seed(store, chat, f"question-{n}", f"answer-{n}")
    tid = task(store, chat)
    ctx = session(cfg, store, chat, tid)
    prefix = [SystemMessage(content="fixed")]
    first = ctx.prepare(prefix, [HumanMessage(content="Current question")])
    second = ctx.prepare(
        prefix,
        [HumanMessage(content="Current question"), AIMessage(content="new response")],
    )
    assert second[:-1] == first
    assert len(first) == 26
    assert not ctx.safety.requests
    assert ctx.summaries == []
    assert ctx.version == 0


def test_structured_compaction_batches_reuses_summaries_and_restores(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    tasks = [seed(store, chat, f"q{i}", "a" * 900, [CID]) for i in range(8)]
    tid = task(store, chat)
    ctx = session(cfg, store, chat, tid)
    result = ctx.prepare(
        [SystemMessage(content="fixed")], [HumanMessage(content="Current question")]
    )
    assert len(ctx.safety.requests) > 1
    assert all(
        kind == "compaction" and model is ctx.model
        for model, kind, limit in ctx.safety.requests
    )
    assert ctx.safety.estimate(result) < ctx.capacity.trigger_tokens
    assert len(ctx.summaries) >= 6
    assert [s["task_id"] for s in ctx.summaries] == tasks[: len(ctx.summaries)]
    for item in ctx.summaries:
        assert set(item["summary"]) == {"question", "answer", "references"}
        assert item["summary"]["references"] == [
            {"document": "Actual paper", "chunk_ids": [CID]}
        ]
    ctx.save_current(
        [HumanMessage(content="Current question"), AIMessage(content="final")]
    )
    finalize_context_turn(store, tid, "audited final", [], "completed")
    store.finish_task(tid, "completed", "done", "audited final")
    next_tid = task(store, chat, "Next question")
    restored = session(cfg, store, chat, next_tid)
    restored.prepare(
        [SystemMessage(content="fixed")], [HumanMessage(content="Next question")]
    )
    assert restored.summaries == ctx.summaries
    assert not restored.safety.requests
    with store.connect() as conn:
        assert (
            conn.execute(
                'SELECT content FROM conversation_messages WHERE task_id=? AND role="assistant"',
                (tasks[0],),
            ).fetchone()[0]
            == "a" * 900
        )


def test_program_pruning_avoids_compaction_and_preserves_original(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    old = task(store, chat, "Read paper")
    body = "e" * 4800
    previous = session(cfg, store, chat, old, Rag(body))
    messages = [
        HumanMessage(content="Read paper"),
        AIMessage(
            content="", tool_calls=[{"id": "call1", "name": "get_chunk", "args": {}}]
        ),
        ToolMessage(
            content=json.dumps(
                {
                    "items": [
                        {"chunk_id": CID, "text_range": [0, len(body)], "text": body}
                    ]
                }
            ),
            tool_call_id="call1",
            name="get_chunk",
        ),
        AIMessage(content="Known answer"),
    ]
    previous.save_current(messages)
    finalize_context_turn(
        store,
        old,
        "Known answer",
        [{"chunk_id": CID, "document_name": "Actual paper"}],
        "completed",
    )
    store.finish_task(old, "completed", "done", "Known answer")
    tid = task(store, chat, "Follow up")
    ctx = session(cfg, store, chat, tid, Rag(body))
    result = ctx.prepare(
        [SystemMessage(content="fixed")], [HumanMessage(content="Follow up")]
    )
    assert not ctx.safety.requests
    assert "body_omitted" in str([m.content for m in result])
    with store.connect() as conn:
        saved = conn.execute(
            "SELECT original_messages_json FROM conversation_context_turns WHERE task_id=?",
            (old,),
        ).fetchone()[0]
        assert body in saved
    assert ctx.version == 1


def test_failed_compaction_is_atomic(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    for n in range(8):
        seed(store, chat, f"q{n}", "a" * 900)
    tid = task(store, chat)
    ctx = session(cfg, store, chat, tid, safety=Safety(cfg, response="[{broken"))
    with pytest.raises(ContextConflict, match="JSON"):
        ctx.prepare(
            [SystemMessage(content="fixed")], [HumanMessage(content="Current question")]
        )
    with store.connect() as conn:
        view = conn.execute(
            "SELECT version,summaries_json FROM conversation_context_views WHERE conversation_id=?",
            (chat,),
        ).fetchone()
        assert tuple(view) == (0, "[]")
        assert (
            conn.execute("SELECT COUNT(*) FROM conversation_compactions").fetchone()[0]
            == 0
        )


def test_output_field_limit_and_invented_references_rejected(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    tid = task(store, chat)
    response = json.dumps(
        [
            {
                "question": "q",
                "answer": "a",
                "references": [{"document": "invented", "chunk_ids": []}],
            }
        ]
    )
    ctx = session(cfg, store, chat, tid, safety=Safety(cfg, response=response))
    with pytest.raises(ContextConflict, match="来源"):
        ctx._summarize(
            [
                {
                    "task_id": "t",
                    "ordinal": 1,
                    "question": "q",
                    "answer": "a",
                    "references_json": "[]",
                }
            ]
        )
    ctx.safety.response = json.dumps(
        [{"question": "q" * 101, "answer": "a", "references": []}]
    )
    with pytest.raises(ContextConflict, match="长度"):
        ctx._summarize(
            [
                {
                    "task_id": "t",
                    "ordinal": 1,
                    "question": "q",
                    "answer": "a",
                    "references_json": "[]",
                }
            ]
        )


def test_summary_sources_alone_over_budget_fail_without_model_or_eviction(tmp_path):
    cfg = config(tmp_path, summary_total_tokens=120)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    tid = task(store, chat)
    ctx = session(cfg, store, chat, tid)
    summaries = [
        {
            "task_id": f"t{i}",
            "ordinal": i,
            "summary": {
                "question": "q",
                "answer": "a",
                "references": [{"document": "Actual paper", "chunk_ids": [CID]}],
            },
        }
        for i in range(5)
    ]
    original = json.dumps(summaries)
    with pytest.raises(ContextConflict, match="真实来源"):
        ctx._compact_total(summaries)
    assert json.dumps(summaries) == original
    assert not ctx.safety.requests


def test_no_complete_old_turn_keeps_current_evidence_and_reports_conflict(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    tid = task(store, chat)
    ctx = session(cfg, store, chat, tid)
    with pytest.raises(ContextConflict, match="没有可压缩"):
        ctx.prepare(
            [SystemMessage(content="fixed")], [HumanMessage(content="x" * 4900)]
        )
    assert not ctx.safety.requests
    assert ctx.version == 0


def test_native_protocol_and_current_snapshot_idempotence(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    tid = task(store, chat)
    ctx = session(cfg, store, chat, tid)
    with pytest.raises(ContextConflict, match="对应"):
        ctx.save_current([ToolMessage(content="orphan", tool_call_id="missing")])
    msgs = [HumanMessage(content="question"), AIMessage(content="answer")]
    ctx.save_current(msgs)
    ctx.save_current(msgs)
    assert ctx.restore_current() == msgs
    with store.connect() as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM conversation_context_requests WHERE task_id=?",
                (tid,),
            ).fetchone()[0]
            == 1
        )


def test_historical_provenance_only_after_success_not_summary(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    old = task(store, chat, "Read")
    body = "actual body"
    prior = session(cfg, store, chat, old, Rag(body))
    msgs = [
        HumanMessage(content="Read"),
        AIMessage(
            content="", tool_calls=[{"id": "c1", "name": "get_chunk", "args": {}}]
        ),
        ToolMessage(
            content=json.dumps(
                {
                    "items": [
                        {"chunk_id": CID, "text_range": [0, len(body)], "text": body}
                    ]
                }
            ),
            tool_call_id="c1",
        ),
        AIMessage(content="done"),
    ]
    prior.save_current(msgs)
    finalize_context_turn(store, old, "done", [], "completed")
    store.finish_task(old, "completed", "done", "done")
    with store.connect() as conn:
        conn.execute("CREATE TABLE task_deliveries(task_id,chunk_id,start,end,full)")
        conn.execute(
            "INSERT INTO task_deliveries VALUES(?,?,?,?,?)", (old, CID, 0, len(body), 1)
        )
    tid = task(store, chat, "Next")
    ctx = session(cfg, store, chat, tid, Rag(body))
    ctx.prepare([SystemMessage(content="fixed")], [HumanMessage(content="Next")])
    with store.connect() as conn:
        assert (
            conn.execute("SELECT COUNT(*) FROM task_history_sources").fetchone()[0] == 0
        )
    ctx.confirm_history_delivery()
    with store.connect() as conn:
        row = conn.execute(
            "SELECT task_id,source_task_id,chunk_id FROM task_history_sources"
        ).fetchone()
        assert tuple(row) == (tid, old, CID)


def test_compaction_cannot_spend_last_request(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    tid = task(store, chat)
    ctx = session(cfg, store, chat, tid, safety=Safety(cfg, calls=99))
    with pytest.raises(ContextConflict, match="最终回答"):
        ctx._summarize(
            [
                {
                    "task_id": "t",
                    "ordinal": 1,
                    "question": "q",
                    "answer": "a",
                    "references_json": "[]",
                }
            ]
        )
    assert not ctx.safety.requests


def test_current_pruning_requires_visible_checked_note_and_keeps_newest_result(
    tmp_path,
):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    tid = task(store, chat)
    body = "real evidence " * 100
    ctx = session(cfg, store, chat, tid, Rag(body))
    note = {
        "summary": "Reading summary",
        "sources": [
            {
                "chunk_id": CID,
                "start": 0,
                "end": len(body),
                "text_sha256": hashlib.sha256(body.encode()).hexdigest(),
            }
        ],
    }
    with store.connect() as conn:
        conn.execute("CREATE TABLE task_deliveries(task_id,chunk_id,start,end,full)")
        conn.execute("CREATE TABLE task_reading_notes(task_id,note_id,payload)")
        conn.execute(
            "INSERT INTO task_deliveries VALUES(?,?,?,?,?)", (tid, CID, 0, len(body), 1)
        )
        conn.execute(
            "INSERT INTO task_reading_notes VALUES(?,?,?)",
            (tid, "note_actual", json.dumps(note)),
        )
    call = AIMessage(
        content="", tool_calls=[{"id": "c1", "name": "get_chunk", "args": {}}]
    )
    result = ToolMessage(
        content=json.dumps(
            {"items": [{"chunk_id": CID, "text_range": [0, len(body)], "text": body}]}
        ),
        tool_call_id="c1",
    )
    messages = [
        HumanMessage(content="q"),
        call,
        result,
        AIMessage(content="Read complete"),
        HumanMessage(content=json.dumps({"note_id": "note_actual", "payload": note})),
    ]
    assert "body_omitted" in ctx._prune(messages, tid, False)[2].content
    assert "body_omitted" not in ctx._prune(messages[:4], tid, False)[2].content
    # Saved note cannot delete the actual newest explicit reread request.
    newest = [*messages[:3], messages[-1]]
    assert "body_omitted" not in ctx._prune(newest, tid, False)[2].content


def test_request_archives_reference_deduplicated_messages(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    tid = task(store, chat)
    ctx = session(cfg, store, chat, tid)
    first = [HumanMessage(content="a" * 10000)]
    ctx.save_current(first)
    ctx.save_current([*first, AIMessage(content="answer")])
    with store.connect() as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM conversation_context_payloads"
            ).fetchone()[0]
            == 2
        )
        archived = [
            json.loads(r[0])
            for r in conn.execute(
                "SELECT messages_json FROM conversation_context_requests"
            )
        ]
        assert all(r["format"] == "content-addressed-v1" for r in archived)
        assert len(archived[0]["message_refs"]) == 1
        assert len(archived[1]["message_refs"]) == 2


def test_summary_total_has_one_bounded_reduction_without_losing_rounds(tmp_path):
    cfg = config(tmp_path, summary_total_tokens=900)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    tid = task(store, chat)
    ctx = session(cfg, store, chat, tid)
    summaries = [
        {
            "task_id": f"t{i}",
            "ordinal": i,
            "summary": {"question": "q" * 95, "answer": "a" * 195, "references": []},
        }
        for i in range(5)
    ]
    reduced = ctx._compact_total(summaries)
    assert len(ctx.safety.requests) == 1
    assert [s["task_id"] for s in reduced] == [s["task_id"] for s in summaries]
    assert ctx._summary_tokens(reduced) <= 900


def test_other_chats_never_enter_context(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    ours, other = store.create_conversation(), store.create_conversation()
    seed(store, other, "Private other question", "Private other answer")
    seed(store, ours, "Own question", "Own answer")
    tid = task(store, ours)
    ctx = session(cfg, store, ours, tid)
    messages = ctx.prepare(
        [SystemMessage(content="fixed")], [HumanMessage(content="Current question")]
    )
    text = str([m.content for m in messages])
    assert "Private other" not in text
    assert "Own question" in text


def test_legacy_orphan_answer_preserved_without_inventing_question(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    store.add_conversation_message(chat, "assistant", "Actually saved orphan answer")
    tid = task(store, chat)
    ctx = session(cfg, store, chat, tid)
    assert len(ctx.history_messages) == 1
    assert ctx.history_messages[0].type == "ai"
    assert ctx.history_messages[0].content == "Actually saved orphan answer"
    assert ctx.turns[0]["question"] == ""
    assert not ctx.turns[0]["completed"]


def test_branch_prefix_and_compaction_are_independent(tmp_path):
    from copy import deepcopy
    from thesis_research.conversation_context import _serialize

    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    c = store.create_conversation("Source")
    seed(store, c, "q1", "a1")
    mid = store.conversation_messages(c)[-1]["message_id"]
    seed(store, c, "never export", "later")
    child = store.fork_conversation(c, mid, "request", "Branch")
    assert child != c and store.fork_conversation(c, mid, "request", "Branch") == child
    assert [m["content"] for m in store.conversation_messages(child)] == ["q1", "a1"]
    for invalid in [mid - 1, mid + 2, mid + 7]:
        with pytest.raises(ValueError):
            store.fork_conversation(child, invalid, "invalid", "Branch")
    with pytest.raises(ValueError):
        store.fork_conversation(c, mid + 2, "request", "Branch")
    # A later compaction on the parent cannot change a pre-existing child.
    source = session(cfg, store, c, task(store, c))
    turns = deepcopy(source.turns)
    turns[0]["messages_json"] = _serialize([HumanMessage(content="parent-only")])
    source._commit(turns, [], {})
    branch = session(cfg, store, child, task(store, child))
    assert [m.content for m in branch.history_messages] == ["q1", "a1"]
    turns = deepcopy(branch.turns)
    turns[0]["messages_json"] = _serialize([HumanMessage(content="child-only")])
    branch._commit(turns, [], {})
    source._load()
    assert [m.content for m in source.history_messages] == [
        "parent-only",
        "never export",
        "later",
    ]
    branch._load()
    assert [m.content for m in branch.history_messages] == ["child-only"]


def test_nested_branch_can_outlive_archives(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    c = store.create_conversation("Source")
    tid = seed(store, c, "q1", "a1")
    anchor = store.conversation_messages(c)[1]["message_id"]
    child = store.fork_conversation(c, anchor, "request", "Branch")
    seed(store, c, "parent-new", "forbidden")
    seed(store, child, "child-only", "a2")
    nested = store.fork_conversation(
        child, store.conversation_messages(child)[-1]["message_id"], "again", "Branch"
    )
    earlier = store.fork_conversation(nested, anchor, "back", "Branch")
    assert store.history_owner(earlier, tid) == c
    store.manage_conversation(c, archive=True)
    store.manage_conversation(child, archive=True)
    assert [m["content"] for m in store.conversation_messages(nested)] == [
        "q1",
        "a1",
        "child-only",
        "a2",
    ]
    branch = session(cfg, store, earlier, task(store, earlier))
    assert [m.content for m in branch.history_messages] == ["q1", "a1"]


def test_branch_api_preserves_tool_history_and_verified_citations(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    parent = store.create_conversation()
    source, anchor, _ = store.prepare_chat_turn(
        parent, "Read paper", "test", "ask", None
    )
    body = "Evidence from the first paper"
    answer = "Verified conclusion " + CID
    ctx = session(cfg, store, parent, source, Rag(body))
    ctx.save_current(
        [
            HumanMessage(content="Read paper"),
            AIMessage(
                content="", tool_calls=[dict(id="read", name="get_chunk", args={})]
            ),
            ToolMessage(
                content=json.dumps(
                    {
                        "items": [
                            {
                                "chunk_id": CID,
                                "text_range": [0, len(body)],
                                "text": body,
                            }
                        ]
                    }
                ),
                tool_call_id="read",
                name="get_chunk",
            ),
            AIMessage(content=answer),
        ]
    )
    with store.connect() as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS task_deliveries(task_id TEXT,chunk_id TEXT,start INTEGER,end INTEGER,full INTEGER)"
        )
        db.execute(
            "INSERT INTO task_deliveries VALUES (?,?,0,?,1)", (source, CID, len(body))
        )
    store.finish_chat_turn(
        source, anchor, "completed", "completed", answer, "", [CID], answer
    )
    finalize_context_turn(
        store,
        source,
        answer,
        [dict(chunk_id=CID, document_name="Actual paper")],
        "completed",
    )
    seed(store, parent, "later question", "later answer")
    child = store.fork_conversation(parent, anchor, "branch", "Branch")
    current = task(store, child)
    follow = session(cfg, store, child, current, Rag(body))
    messages = follow.prepare(
        [SystemMessage(content="fixed")], [HumanMessage(content="Follow up")]
    )
    assert [m.type for m in messages] == [
        "system",
        "human",
        "ai",
        "tool",
        "ai",
        "human",
    ]
    assert body in messages[3].content
    assert messages[4].content == answer
    follow.confirm_history_delivery()
    with store.connect() as db:
        for table in ("task_history_sources", "task_history_citations"):
            row = db.execute(
                f"SELECT source_task_id,chunk_id FROM {table} WHERE task_id=?",
                (current,),
            ).fetchone()
            assert tuple(row) == (source, CID)
    changed = store.fork_conversation(parent, anchor, "changed", "Branch")
    different = session(cfg, store, changed, task(store, changed), Rag("Updated paper"))
    different.prepare(
        [SystemMessage(content="fixed")], [HumanMessage(content="Follow up")]
    )
    assert not different._pending_citations and not different._pending_sources
