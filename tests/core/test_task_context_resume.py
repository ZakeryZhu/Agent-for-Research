from dataclasses import replace
import json
import time

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from test_research import config, FakeRAG
from thesis_research.agent import ResearchAgent
from thesis_research.conversation_context import ConversationContext
from thesis_research.safety import TaskSafety
from thesis_research.service import ResearchService
from thesis_research.store import ResearchStore
from thesis_research.task_snapshot import save_snapshot, restore_snapshot


def test_same_task_restores_selected_model_capacity_without_storing_key(tmp_path):
    original = replace(
        config(tmp_path),
        agent_api_protocol="responses",
        agent_reasoning_effort="high",
        expansion_api_protocol="responses",
        expansion_model="original-expansion",
    )
    store = ResearchStore(original.sqlite_path)
    chat = store.create_conversation()
    tid, _, _ = store.prepare_chat_turn(
        chat, "question", original.agent_model, "request1", None
    )
    save_snapshot(store, tid, original, FakeRAG())
    changed = replace(
        original,
        agent_model="new-choice",
        model_context_tokens=131072,
        model_max_output_tokens=32768,
        agent_api_protocol="chat_completions",
        agent_reasoning_effort="none",
        expansion_model="new-expansion",
    )
    restored = restore_snapshot(store, store.get_task(tid), changed, FakeRAG())
    assert restored.agent_model == original.agent_model
    assert restored.model_context_tokens == original.model_context_tokens
    assert (
        restored.agent_api_protocol == "responses"
        and restored.agent_reasoning_effort == "high"
    )
    assert restored.expansion_model == "original-expansion"
    with store.connect() as conn:
        snapshot = json.loads(
            conn.execute(
                "SELECT config_json FROM task_context_model_snapshots"
            ).fetchone()[0]
        )
        assert "agent_api_key" not in snapshot
    with pytest.raises(ValueError, match="密钥"):
        restore_snapshot(
            store,
            store.get_task(tid),
            replace(changed, agent_api_key="different-account-key"),
            FakeRAG(),
        )


def test_resume_updates_one_existing_answer_preserves_view_and_counters(tmp_path):
    original = config(tmp_path)
    store = ResearchStore(original.sqlite_path)
    chat = store.create_conversation()
    tid, mid, _ = store.prepare_chat_turn(
        chat, "question", original.agent_model, "request1", None
    )
    safety = TaskSafety(original, store, tid)
    started = time.time() - 5
    safety.update(model_calls=42, retrieval_calls=17, started=started)
    store.usage(tid, prompt=1_200_000, completion=200)
    ctx = ConversationContext(original, store, FakeRAG(), safety, object(), chat, tid)
    ctx.save_current(
        [HumanMessage(content="question"), AIMessage(content="saved partial")]
    )
    store.finish_chat_turn(
        tid, mid, "failed", "interrupted", "saved partial", "saved partial", [], ""
    )
    save_snapshot(store, tid, original, FakeRAG())
    received = []

    class Agent:
        def __init__(self, cfg, rag, db):
            received.append(cfg)

        def run(
            self, task_id, question, leads, *, resume, conversation_history, **kwargs
        ):
            assert resume and task_id == tid
            return {
                "result": "RESEARCH_COMPLETE: Finished saved research.",
                "status": "completed",
                "end_reason": "done",
                "retrieval_method": "semantic_or_no_search",
            }

    changed = replace(original, agent_model="new-choice", model_context_tokens=131072)
    service = ResearchService(changed, store=store, rag=FakeRAG(), agent_factory=Agent)
    result = service.resume_task(tid)
    assert result["status"] == "completed"
    assert received[0].model_context_tokens == original.model_context_tokens
    state = TaskSafety(original, store, tid).state()
    assert state["model_calls"] == 42 and state["retrieval_calls"] == 17
    assert state["started"] == started and state["tokens"] == 1_200_200
    answers = [m for m in store.conversation_messages(chat) if m["role"] == "assistant"]
    assert len(answers) == 1
    assert answers[0]["content"] == result["result"]
    restored = ConversationContext(
        original, store, FakeRAG(), safety, object(), chat, tid
    ).restore_current()
    assert len(restored) == 2 and restored[-1].content == result["result"]


def test_resume_cannot_silently_switch_scope(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    tid = store.create_task("q", "AGENT", "test", cfg.agent_model)
    first, second = FakeRAG(), FakeRAG()
    first.snapshot = {"selection": {"document_ids": ["A"]}, "task_id": tid}
    second.snapshot = {"selection": {"document_ids": ["B"]}, "task_id": tid}
    save_snapshot(store, tid, cfg, first)
    with pytest.raises(ValueError, match="范围"):
        restore_snapshot(store, store.get_task(tid), cfg, second)


def test_graph_resume_keeps_original_question_scope_and_quote_bytes(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    tid, _, _ = store.prepare_chat_turn(
        chat, "解释这个", cfg.agent_model, "quoted", None
    )
    enriched = '解释这个\n本轮范围仅论文A\n用户选中的会话引用：{"source_message_id":7,"text":"旧消息中的特定选区"}'
    original = []

    class Interrupting:
        calls = 0

        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.calls += 1
            original.append(
                next(
                    m.content
                    for m in messages
                    if m.type == "human" and m.content.startswith("本轮用户问题")
                )
            )
            if self.calls == 1:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {"id": "read1", "name": "search", "args": {"query": "内因果"}}
                    ],
                )
            raise RuntimeError("interrupted before completion")

    class Finish:
        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            question = next(
                m.content
                for m in messages
                if m.type == "human" and m.content.startswith("本轮用户问题")
            )
            assert question == original[0]
            assert "旧消息中的特定选区" in question and "本轮范围仅论文A" in question
            return AIMessage(
                content="RESEARCH_COMPLETE: Answer based on original selection."
            )

    with pytest.raises(RuntimeError, match="interrupted"):
        ResearchAgent(cfg, FakeRAG(), store, model=Interrupting()).run(tid, enriched)
    state = TaskSafety(cfg, store, tid).state()
    outcome = ResearchAgent(cfg, FakeRAG(), store, model=Finish()).run(
        tid, "解释这个", resume=True
    )
    assert outcome["status"] == "completed"
    assert (
        TaskSafety(cfg, store, tid).state()["model_calls"] == state["model_calls"] + 1
    )
