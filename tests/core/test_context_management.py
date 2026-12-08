from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from thesis_research.agent import ResearchAgent
from thesis_research.config import ResearchConfig

# Retained offline utility compatibility. The default plugin path is covered by
# test_append_conversation_context and never instantiates this legacy class.
from thesis_research.context_manager import LegacyContextManager, ContextUnavailable
from thesis_research.memory_processor import ResearchMemoryProcessor
from thesis_research.memory_retrieval import HybridMemoryRetrieval
from thesis_research.store import ResearchStore
from thesis_research.service import ResearchService


CHUNK = "doc_aaaaaaaaaaaaaaaa_chunk_0001"
COLOR_CHUNK = "doc_bbbbbbbbbbbbbbbb_chunk_0002"


class ContextManager(LegacyContextManager):
    """Explicitly rebuild the offline fixture index; production no longer does."""

    def build(self, *args, **kwargs):
        with self.store.connect() as conn:
            conn.execute("DELETE FROM conversation_memory_fts")
            conn.execute("""INSERT INTO conversation_memory_fts(message_id,content)
                SELECT message_id,COALESCE(context_text,content) FROM conversation_messages""")
            conn.execute("DELETE FROM research_memory_fts")
            conn.execute("""INSERT INTO research_memory_fts(memory_id,content)
                SELECT memory_id,topic || ' ' || content FROM research_memories""")
        return super().build(*args, **kwargs)


def cfg(tmp_path: Path) -> ResearchConfig:
    return ResearchConfig(
        data_dir=tmp_path,
        sqlite_path=tmp_path / "research.sqlite3",
        checkpoint_path=tmp_path / "graph.sqlite3",
        agent_provider="deepseek",
        agent_model="deepseek-v4-pro",
        agent_api_base="https://example.invalid",
        agent_api_key="test",
        context_manager_enabled=True,
        context_manager_model="deepseek-flash",
        model_context_tokens=1_000_000,
        model_max_output_tokens=20_000,
        tokenizer_name="cl100k_base",
        memory_namespace="dissertation",
    )


class Rag:
    embedding = None

    def get_chunk(self, chunk_id):
        if chunk_id not in {CHUNK, COLOR_CHUNK}:
            return None
        return {
            "chunk_id": chunk_id,
            "normalized_text": "修辞原型或色彩词的文献原文。",
            "document_name": "研究.pdf",
            "pages": [2],
            "source_path": "D:/研究.pdf",
        }


class MemoryModel:
    def __init__(self, *, both=False, invalid=False):
        self.calls = 0
        self.both = both
        self.invalid = invalid

    def invoke(self, messages):
        self.calls += 1
        data = json.loads(messages[-1].content)
        if "candidates" in data:
            chats = [x for x in data["candidates"] if x["kind"] == "conversation"]
            research = [x for x in data["candidates"] if x["kind"] == "research"]
            result = {
                "selected_conversation_ids": [chats[0]["memory_id"]] if chats else [],
                "selected_research_memory_ids": [research[0]["memory_id"]]
                if research and self.both
                else [],
                "conversation_context": "用户已听过修辞原型的定义，仍未理解。"
                if chats
                else "",
                "research_context": "此前研究假设尚未验证。"
                if research and self.both
                else "",
                "referenced_chunk_ids": [CHUNK] if chats else [],
                "unresolved_references": [],
            }
            if self.invalid:
                result["selected_conversation_ids"] = ["invented"]
            return AIMessage(
                content=json.dumps(result, ensure_ascii=False),
                usage_metadata={
                    "input_tokens": 70,
                    "output_tokens": 30,
                    "total_tokens": 100,
                },
            )
        update = {
            "memory_id": None,
            "topic": "修辞原型与叙事",
            "content": "可能存在联系，待验证",
            "memory_type": "hypothesis",
            "status": "supported",
            "claim_origin": "agent_inference",
            "source_chunk_ids": [CHUNK],
        }
        return AIMessage(
            content=json.dumps({"updates": [update]}, ensure_ascii=False),
            usage_metadata={
                "input_tokens": 40,
                "output_tokens": 20,
                "total_tokens": 60,
            },
        )


def seed_turn(store, conversation):
    task = store.create_task(
        "讲解修辞原型", "EXPLAIN", "test", "deepseek-flash", conversation
    )
    store.add_conversation_message(conversation, "user", "讲解修辞原型", task_id=task)
    store.finish_task(
        task, "completed", "explanation_finished", "修辞原型是审美化的集体无意识。"
    )
    store.add_conversation_message(
        conversation,
        "assistant",
        "修辞原型是审美化的集体无意识。",
        task_id=task,
        source_chunk_ids=[CHUNK],
    )


def test_followup_reuses_chat_source_and_caches_flash_context(tmp_path):
    config, store = cfg(tmp_path), ResearchStore(tmp_path / "research.sqlite3")
    conversation = store.create_conversation()
    seed_turn(store, conversation)
    task = store.create_task(
        "还是没看懂", "EXPLAIN", "test", "deepseek-v4-pro", conversation
    )
    model = MemoryModel()
    manager = ContextManager(config, store, Rag(), model=model)
    context = manager.build("还是没看懂", conversation, task)
    assert "仍未理解" in context["text"] and context["source_chunk_ids"] == [CHUNK]
    assert manager.build("还是没看懂", conversation, task) == context
    assert model.calls == 1
    assert store.get_task(task)["memory_prompt_tokens"] == 70
    assert store.read_ids(task) == []
    assert any(
        e["details"]["embedding_degraded"]
        for e in store.events(task)
        if e["action"] == "混合召回"
    )


def test_cross_conversation_research_and_combined_memory(tmp_path):
    config, store = cfg(tmp_path), ResearchStore(tmp_path / "research.sqlite3")
    old, current = store.create_conversation(), store.create_conversation()
    seed_turn(store, old)
    seed_turn(store, current)
    memory_id, _ = store.save_research_memory(
        {
            "namespace": "dissertation",
            "topic": "修辞原型与叙事",
            "content": "尚未核实的理论联系",
            "memory_type": "hypothesis",
            "status": "unverified",
            "claim_origin": "agent_inference",
            "source_chunk_ids": [CHUNK],
            "source_conversation_id": old,
            "source_task_id": None,
            "source_message_ids": [],
        }
    )
    task = store.create_task(
        "它和修辞原型研究假设有什么关系", "AGENT", "test", "deepseek-v4-pro", current
    )
    embedding = type(
        "Embedding",
        (),
        {
            "service_id": "test:embedding",
            "get_query_embedding": lambda self, text: [1.0, 0.0],
            "get_text_embedding_batch": lambda self, texts: [[1.0, 0.0] for _ in texts],
        },
    )()
    retrieval = HybridMemoryRetrieval(store, config, embedding=embedding)
    context = ContextManager(
        config, store, Rag(), retrieval=retrieval, model=MemoryModel(both=True)
    ).build("它和修辞原型研究假设有什么关系", current, task)
    assert context["selected_conversation_ids"]
    assert context["selected_research_memory_ids"] == [memory_id]
    assert "尚未验证" in context["text"]
    assert any(
        e["details"]["method"] == "bm25+embedding_rrf"
        for e in store.events(task)
        if e["action"] == "混合召回"
    )
    other = replace(config, memory_namespace="other")
    assert not [
        x
        for x in HybridMemoryRetrieval(store, other).search("修辞原型", current, task)[
            0
        ]
        if x["kind"] == "research"
    ]


def test_missing_or_invalid_history_cannot_be_claimed(tmp_path):
    config, store = cfg(tmp_path), ResearchStore(tmp_path / "research.sqlite3")
    conversation = store.create_conversation()
    task = store.create_task(
        "它和之前的观点有什么关系", "AGENT", "test", "deepseek-flash", conversation
    )
    with pytest.raises(ContextUnavailable, match="未检索到"):
        ContextManager(config, store, Rag(), model=MemoryModel()).build(
            "它和之前的观点有什么关系", conversation, task
        )
    seed_turn(store, conversation)
    task2 = store.create_task(
        "还是没懂", "EXPLAIN", "test", "deepseek-flash", conversation
    )
    with pytest.raises(ContextUnavailable, match="无法确认"):
        ContextManager(config, store, Rag(), model=MemoryModel(invalid=True)).build(
            "还是没懂", conversation, task2
        )
    assert store.get_task_context(task2) is None


def test_research_extraction_deduplicates_and_preserves_unverified_status(tmp_path):
    config, store = cfg(tmp_path), ResearchStore(tmp_path / "research.sqlite3")
    conversation = store.create_conversation()
    task = store.create_task(
        "探索修辞原型与叙事联系", "AGENT", "test", "deepseek-v4-pro", conversation
    )
    store.add_conversation_message(
        conversation, "user", "探索修辞原型与叙事联系", task_id=task
    )
    store.record_read(task, CHUNK)
    store.finish_task(task, "completed", "agent_finished", "可能存在联系。")
    store.add_conversation_message(
        conversation, "assistant", "可能存在联系。", task_id=task
    )
    processor = ResearchMemoryProcessor(config, store, MemoryModel(), Rag())
    first = processor.update_after_task(
        task, "探索修辞原型与叙事联系", "可能存在联系。", conversation
    )
    assert (
        first
        and processor.update_after_task(
            task, "探索修辞原型与叙事联系", "可能存在联系。", conversation
        )
        == first
    )
    assert store.list_research_memories("dissertation")[0]["status"] == "unverified"
    with store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM research_memories").fetchone()[0] == 1
        assert (
            conn.execute("SELECT COUNT(*) FROM research_memory_revisions").fetchone()[0]
            == 1
        )
    assert store.get_task(task)["memory_prompt_tokens"] == 80
    simple = store.create_task(
        "概念", "EXPLAIN", "test", "deepseek-flash", conversation
    )
    assert processor.update_after_task(simple, "概念", "定义", conversation) == []


def test_recent_messages_keep_complete_tool_pair_under_budget(tmp_path):
    config, store = (
        replace(cfg(tmp_path), recent_context_token_budget=2500),
        ResearchStore(tmp_path / "research.sqlite3"),
    )
    agent = ResearchAgent(config, Rag(), store, model=object())
    call = AIMessage(
        content="",
        tool_calls=[{"name": "search", "args": {"query": "x"}, "id": "call_1"}],
    )
    tool = ToolMessage(content="原文" * 10000, tool_call_id="call_1")
    recent = agent._recent_messages([tool, call, tool])
    assert recent[0].type == "ai" and recent[0].tool_calls
    assert recent[1].type == "tool" and recent[1].tool_call_id == "call_1"
    assert (
        recent[1].content == tool.content
    )  # pagination belongs to delivery, never silently truncate


def test_service_passes_context_to_agent_without_changing_main_model(tmp_path):
    config, store, rag = (
        cfg(tmp_path),
        ResearchStore(tmp_path / "research.sqlite3"),
        Rag(),
    )
    seen = []

    class Context:
        model = None

        def build(self, question, conversation_id, task_id):
            seen.append(("memory", config.context_manager_model, task_id))
            return {
                "text": "上一轮讨论修辞原型；假设尚未验证",
                "source_chunk_ids": [CHUNK],
                "selected_conversation_ids": ["cm_1"],
                "selected_research_memory_ids": [],
            }

    class Agent:
        def __init__(self, c, r, s):
            self.c, self.s = c, s

        def run(self, task_id, question, leads, *, conversation_history, context):
            seen.append(("agent", self.c.agent_model, context["text"]))
            self.s.record_read(task_id, CHUNK)
            return {
                "status": "completed",
                "end_reason": "agent_finished",
                "result": f"RESEARCH_COMPLETE: 仍是待验证假设。\nSOURCES: {CHUNK}",
                "retrieval_method": "semantic_or_no_search",
            }

    service = ResearchService(
        config, rag=rag, store=store, context_manager=Context(), agent_factory=Agent
    )
    conversation = service.create_conversation()
    flash = service.ask(
        "还是没懂", agent_model="deepseek-flash", conversation_id=conversation
    )
    pro = service.ask(
        "它和之前观点有什么关系",
        agent_model="deepseek-v4-pro",
        conversation_id=conversation,
    )
    assert flash["status"] == pro["status"] == "completed"
    assert flash["mode"] == pro["mode"] == "AGENT"
    assert ("agent", "deepseek-flash", "上一轮讨论修辞原型；假设尚未验证") in seen
    assert ("agent", "deepseek-v4-pro", "上一轮讨论修辞原型；假设尚未验证") in seen
    assert [x[1] for x in seen if x[0] == "memory"] == [
        "deepseek-flash",
        "deepseek-flash",
    ]


def test_candidate_budget_truncates_model_input_without_changing_saved_chat(tmp_path):
    config = replace(cfg(tmp_path), context_candidate_token_budget=90)
    store = ResearchStore(tmp_path / "research.sqlite3")
    conversation = store.create_conversation()
    long_answer = "修辞原型在多种语境中延续。" * 300
    first = store.create_task(
        "讨论修辞原型", "EXPLAIN", "test", "deepseek-flash", conversation
    )
    store.add_conversation_message(conversation, "user", "讨论修辞原型", task_id=first)
    store.finish_task(first, "completed", "test", long_answer)
    store.add_conversation_message(
        conversation, "assistant", long_answer, task_id=first, source_chunk_ids=[CHUNK]
    )
    latest = store.create_task(
        "继续讨论修辞原型", "EXPLAIN", "test", "deepseek-flash", conversation
    )
    store.add_conversation_message(
        conversation, "user", "继续讨论修辞原型", task_id=latest
    )
    store.finish_task(latest, "completed", "test", "这次先说结论。")
    store.add_conversation_message(
        conversation,
        "assistant",
        "这次先说结论。",
        task_id=latest,
        source_chunk_ids=[CHUNK],
    )
    next_task = store.create_task(
        "还是没懂修辞原型", "EXPLAIN", "test", "deepseek-flash", conversation
    )

    class InspectModel(MemoryModel):
        def invoke(self, messages):
            self.sent = json.loads(messages[-1].content)
            return super().invoke(messages)

    model = InspectModel()
    ContextManager(config, store, Rag(), model=model).build(
        "还是没懂修辞原型", conversation, next_task
    )
    assert model.sent["recent_turn"]["answer"] == "这次先说结论。"
    assert all(
        len(item["text"]) < len(long_answer) for item in model.sent["candidates"]
    )
    assert store.conversation_messages(conversation)[1]["content"] == long_answer
    assert any(
        e["details"]["budget_excluded_or_truncated"] > 0
        for e in store.events(next_task)
        if e["action"] == "混合召回"
    )


def test_research_memory_rejects_unread_source(tmp_path):
    config, store = cfg(tmp_path), ResearchStore(tmp_path / "research.sqlite3")
    conversation = store.create_conversation()
    task = store.create_task(
        "研究假设", "AGENT", "test", "deepseek-v4-pro", conversation
    )
    store.finish_task(task, "completed", "agent_finished", "尚待核查。")
    processor = ResearchMemoryProcessor(config, store, MemoryModel(), Rag())
    assert (
        processor.update_after_task(task, "研究假设", "尚待核查。", conversation) == []
    )
    assert store.list_research_memories("dissertation") == []


def test_recent_full_turn_anchors_deictic_followup_and_older_topic_remains_retrievable(
    tmp_path,
):
    config, store = cfg(tmp_path), ResearchStore(tmp_path / "research.sqlite3")
    conversation = store.create_conversation()
    old = store.create_task(
        "修辞幻象与修辞原型有什么关系？", "AGENT", "old", "deepseek-flash", conversation
    )
    store.add_conversation_message(
        conversation, "user", "修辞幻象与修辞原型有什么关系？", task_id=old
    )
    store.finish_task(old, "completed", "old", "两者都与集体记忆有关。")
    old_answer = store.add_conversation_message(
        conversation,
        "assistant",
        "两者都与集体记忆有关。",
        task_id=old,
        source_chunk_ids=[CHUNK],
    )
    recent = store.create_task(
        "色彩词的选择是否与文体学有关？", "RAG", "old", "old-model", conversation
    )
    store.add_conversation_message(
        conversation, "user", "色彩词的选择是否与文体学有关？", task_id=recent
    )
    store.finish_task(recent, "completed", "rag_retrieval", "检索到 5 个 Chunk。")
    recent_answer = store.add_conversation_message(
        conversation,
        "assistant",
        "检索到 5 个 Chunk。",
        task_id=recent,
        display_content="文献原文：色彩词的选择会影响文体学分析。",
        source_chunk_ids=[COLOR_CHUNK],
    )

    class TimeAwareModel:
        def invoke(self, messages):
            body = json.loads(messages[-1].content)
            anchor = body["recent_turn"]
            assert anchor["question"] == "色彩词的选择是否与文体学有关？"
            assert (
                "色彩词的选择" in anchor["answer"]
                and "检索到 5 个" not in anchor["answer"]
            )
            assert anchor["source_chunk_ids"] == [COLOR_CHUNK]
            if "二者" in body["question"]:
                chosen, source, context, continuation = (
                    f"cm_{recent_answer}",
                    COLOR_CHUNK,
                    "二者指色彩词的选择与文体学。",
                    True,
                )
            else:
                chosen, source, context, continuation = (
                    f"cm_{old_answer}",
                    CHUNK,
                    "用户明确回到较早的修辞幻象与修辞原型话题。",
                    False,
                )
            return AIMessage(
                content=json.dumps(
                    {
                        "selected_conversation_ids": [chosen],
                        "selected_research_memory_ids": [],
                        "conversation_context": context,
                        "research_context": "",
                        "referenced_chunk_ids": [source],
                        "unresolved_references": [],
                        "recent_turn_continuation": continuation,
                    },
                    ensure_ascii=False,
                ),
                usage_metadata={
                    "input_tokens": 120,
                    "output_tokens": 40,
                    "total_tokens": 160,
                },
            )

    manager = ContextManager(config, store, Rag(), model=TimeAwareModel())
    follow = store.create_task(
        "感觉还是没说清楚二者的关系啊，没看出来。",
        "AGENT",
        "new",
        "deepseek-flash",
        conversation,
    )
    result = manager.build(
        "感觉还是没说清楚二者的关系啊，没看出来。", conversation, follow
    )
    assert "二者指色彩词的选择与文体学" in result["text"]
    assert result["selected_conversation_ids"] == [f"cm_{recent_answer}"]
    assert result["source_chunk_ids"] == [COLOR_CHUNK]
    older = store.create_task(
        "回到更早谈过的修辞幻象与修辞原型",
        "AGENT",
        "new",
        "deepseek-flash",
        conversation,
    )
    old_result = manager.build("回到更早谈过的修辞幻象与修辞原型", conversation, older)
    assert old_result["selected_conversation_ids"] == [f"cm_{old_answer}"]
    assert old_result["source_chunk_ids"] == [CHUNK]
