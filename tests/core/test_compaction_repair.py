import json
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from test_append_conversation_context import (
    config,
    ResearchStore,
    Safety,
    seed,
    task,
    session,
)
from thesis_research.conversation_context import ContextConflict


class RepairSafety(Safety):
    def __init__(self, cfg, always_bad=False, calls=0):
        super().__init__(cfg, calls=calls)
        self.prompts = []
        self.always_bad = always_bad

    def invoke(self, model, messages, *, kind, output_limit):
        self.prompts.append(messages)
        self.requests.append((model, kind, output_limit))
        self.calls += 1
        rows = json.loads(messages[-1].content)
        repair = "previous_summary" in rows[0]
        return AIMessage(
            content=json.dumps(
                [
                    {
                        "question": r["question"],
                        "answer": (
                            "a" * 203
                            if (self.always_bad or not repair) and r["question"] == "q1"
                            else "Corrected; still uncertain."
                        ),
                        "references": [],
                    }
                    for r in rows
                ]
            )
        )


def test_repair_only_invalid_entry_preserves_order_references_and_main_model(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    tid = task(store, chat)
    safety = RepairSafety(cfg)
    ctx = session(cfg, store, chat, tid, safety=safety)
    turns = [
        {
            "task_id": f"t{i}",
            "ordinal": i,
            "question": f"q{i}",
            "answer": "Original answer",
            "references_json": json.dumps(
                [{"document": f"Doc {i}", "chunk_ids": [f"chunk-{i}"]}]
            ),
        }
        for i in range(2)
    ]
    result = ctx._summarize(turns)
    assert len(safety.requests) == 2
    repair = json.loads(safety.prompts[1][-1].content)
    assert (
        len(repair) == 1
        and repair[0]["question"] == "q1"
        and repair[0]["estimated_tokens"]["answer"] == 203
    )
    assert [r["task_id"] for r in result] == ["t0", "t1"]
    assert result[0]["summary"]["answer"] == "Corrected; still uncertain."
    assert result[1]["summary"]["references"] == [
        {"document": "Doc 1", "chunk_ids": ["chunk-1"]}
    ]
    assert all(
        model is ctx.model and kind == "compaction"
        for model, kind, _ in safety.requests
    )


def test_repair_is_bounded_and_failure_keeps_original_view(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    old = [seed(store, chat, f"q{i}", "x" * 900) for i in range(8)]
    tid = task(store, chat)
    safety = RepairSafety(cfg, always_bad=True)
    ctx = session(cfg, store, chat, tid, safety=safety)
    with pytest.raises(ContextConflict, match="两次精简"):
        ctx.prepare([SystemMessage(content="fixed")], [HumanMessage(content="current")])
    assert len(safety.requests) == 3
    with store.connect() as db:
        assert tuple(
            db.execute(
                "SELECT version,summaries_json FROM conversation_context_views WHERE conversation_id=?",
                (chat,),
            ).fetchone()
        ) == (0, "[]")
        assert (
            db.execute("SELECT COUNT(*) FROM conversation_compactions").fetchone()[0]
            == 0
        )
        assert (
            db.execute(
                "SELECT answer FROM conversation_context_turns WHERE task_id=?",
                (old[1],),
            ).fetchone()[0]
            == "x" * 900
        )


def test_repair_preserves_last_answer_request(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    tid = task(store, chat)
    safety = RepairSafety(cfg, calls=98)
    ctx = session(cfg, store, chat, tid, safety=safety)
    with pytest.raises(ContextConflict, match="最终回答"):
        ctx._summarize(
            [
                {
                    "task_id": "t1",
                    "ordinal": 1,
                    "question": "q1",
                    "answer": "original",
                    "references_json": "[]",
                }
            ]
        )
    assert len(safety.requests) == 1 and safety.calls == 99
