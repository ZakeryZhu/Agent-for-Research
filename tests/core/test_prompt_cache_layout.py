"""Offline request-level regressions for the stable research prompt prefix."""

from __future__ import annotations

from dataclasses import replace
import threading
import time
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage
from langchain_core.utils.function_calling import convert_to_openai_tool

from test_research import CHUNK_ID, FakeRAG, config
from thesis_research.agent import ResearchAgent
from thesis_research.records import ResearchRecords
from thesis_research.safety import TaskSafety
from thesis_research.store import ResearchStore
from thesis_research.streaming import active_turn


MEMORY = "【相关会话背景】先前问题标记 CHAT_SNAPSHOT_531。\n【相关研究背景】研究假设标记 RESEARCH_SNAPSHOT_947。"
CLAIM = "本次新发现 FINDING_AFTER_READING_683：作者讨论了内因果。"
USAGE = {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}


def call(name, args, ident):
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": args, "id": ident}],
        usage_metadata=USAGE,
    )


def answer(text="已有材料足以作答。"):
    return AIMessage(
        content=f"RESEARCH_COMPLETE: {text}\nSOURCES: {CHUNK_ID}", usage_metadata=USAGE
    )


class CapturedModel:
    """Keep the unbound final model distinct from normal tool-enabled requests."""

    def __init__(self, script):
        self.script = script
        self.requests = []

    def bind_tools(self, tools):
        return BoundModel(self, [convert_to_openai_tool(tool) for tool in tools])

    def bind(self, **_options):
        return self

    def invoke(self, messages):
        return self.capture(messages, [])

    def capture(self, messages, tools):
        captured = [message.model_copy(deep=True) for message in messages]
        self.requests.append({"messages": captured, "tools": tools})
        step = len(self.requests)
        if callable(self.script):
            return self.script(step, captured)
        assert step <= len(self.script), "unexpected extra model call"
        return self.script[step - 1]


class BoundModel:
    def __init__(self, owner, tools):
        self.owner = owner
        self.kwargs = {"tools": tools}

    def bind(self, **_options):
        return self

    def invoke(self, messages):
        return self.owner.capture(messages, self.kwargs["tools"])


class CatalogueRAG(FakeRAG):
    row = FakeRAG.row | {"document_name": "缓存前缀测试论文.pdf"}

    def list_documents(self):
        return [self.row | {"chunk_count": 1, "status": "ready"}]


def prepare(
    tmp_path,
    model,
    *,
    question="分析缓存前缀测试论文",
    rag=None,
    history_text="",
    **options,
):
    cfg = replace(config(tmp_path), **options)
    store = ResearchStore(cfg.sqlite_path)
    cid = store.create_conversation()
    if history_text:
        prior = store.create_task(
            "上一轮问题", "AGENT", "test", cfg.agent_model, conversation_id=cid
        )
        store.add_conversation_message(cid, "user", "上一轮问题", task_id=prior)
        store.add_conversation_message(cid, "assistant", history_text, task_id=prior)
        store.finish_task(prior, "completed", "answer", history_text)
    task = store.create_task(
        question, "AGENT", "test", cfg.agent_model, conversation_id=cid
    )
    agent = ResearchAgent(cfg, rag or CatalogueRAG(), store, model=model)
    return cfg, store, task, agent


def assert_complete_tool_groups(messages):
    index = 0
    while index < len(messages):
        item = messages[index]
        if item.type == "ai" and item.tool_calls:
            expected = {tool["id"] for tool in item.tool_calls}
            actual = []
            index += 1
            while index < len(messages) and messages[index].type == "tool":
                actual.append(messages[index].tool_call_id)
                index += 1
            assert len(actual) == len(set(actual))
            assert set(actual) == expected
            continue
        assert item.type != "tool", "orphaned tool result"
        index += 1


def prefix(request):
    return [message.model_dump() for message in request["messages"][:2]]


def assert_no_runtime_counters(messages):
    # Test actual prompt content, not internal accounting or tool schemas.
    text = "\n".join(str(m.content) for m in messages if m.type in {"system", "human"})
    for key in ("model_calls", "retrieval_calls", "no_progress", "elapsed_seconds"):
        assert f'"{key}"' not in text


def assert_append_only(requests):
    for previous, current in zip(requests, requests[1:]):
        old = [m.model_dump() for m in previous["messages"]]
        new = [m.model_dump() for m in current["messages"]]
        assert new[: len(old)] == old


@pytest.mark.parametrize("memory", ["", MEMORY])
def test_fixed_prefix_survives_reads_findings_and_mutating_memory_source(
    tmp_path, memory
):
    context = {"text": memory, "source_chunk_ids": []}
    question = "分析缓存前缀测试论文\n研究范围：COLLECTION_SCOPE_762。"

    def script(step, messages):
        if step == 1:
            # Simulate a later database/context update: this task's snapshot must
            # stay fixed even though the object used to supply it can change.
            context["text"] = "NEW_DATABASE_MEMORY_MUST_NOT_REPLACE_THE_SNAPSHOT"
            return call(
                "get_document_chunks",
                {
                    "document_id": FakeRAG.row["document_id"],
                    "limit": 1,
                    "purpose": "核查作者对于内因果的具体论述",
                },
                "read-1",
            )
        if step == 2:
            return call(
                "record_findings",
                {
                    "findings": [
                        {
                            "claim": CLAIM,
                            "nature": "direct_author_statement",
                            "source_chunk_ids": [CHUNK_ID],
                        }
                    ],
                    "reading_notes": [
                        {
                            "summary": "本段讨论了内因果的论述。",
                            "source_chunk_ids": [CHUNK_ID],
                        }
                    ],
                },
                "save-finding",
            )
        if step == 3:
            return call(
                "get_neighbors",
                {"chunk_id": CHUNK_ID, "purpose": "核对内因果论述的相邻原文"},
                "neighbor-1",
            )
        assert step == 4
        return answer(CLAIM)

    model = CapturedModel(script)
    cfg, store, task, agent = prepare(
        tmp_path, model, question=question, history_text=memory
    )
    outcome = agent.run(task, question, context=context)
    assert outcome["status"] == "completed"
    assert len(model.requests) == 4
    fixed = prefix(model.requests[0])
    for request in model.requests:
        messages = request["messages"]
        assert messages[0].type == "system" and messages[1].type == "human"
        assert prefix(request) == fixed
        assert request["tools"] == model.requests[0]["tools"]
        assert any(question in str(m.content) for m in messages)
        assert any("缓存前缀测试论文.pdf" in str(m.content) for m in messages)
        assert "COLLECTION_SCOPE_762" not in messages[0].content
        assert "缓存前缀测试论文.pdf" not in messages[0].content
        assert "NEW_DATABASE_MEMORY" not in "\n".join(str(m.content) for m in messages)
        if memory:
            assert any(memory == m.content for m in messages if m.type == "ai")
            assert "CHAT_SNAPSHOT_531" not in messages[0].content
            assert "RESEARCH_SNAPSHOT_947" not in messages[0].content
        assert_complete_tool_groups(messages)
        assert_no_runtime_counters(messages)
    for request in model.requests[2:]:
        messages = request["messages"]
        containing = [
            i
            for i, m in enumerate(messages)
            if m.type == "human" and CLAIM in str(m.content)
        ]
        assert len(containing) == 1, (
            "dynamic research snapshots must not accumulate in working history"
        )
        assert containing[0] > 1
        assert CLAIM not in str(messages[0].content) + str(messages[1].content)
    records = ResearchRecords(TaskSafety(cfg, store, task), agent.rag).snapshot()
    assert any(item["claim"] == CLAIM for item in records["findings"].values())
    assert store.read_ids(task) == [CHUNK_ID]
    assert_append_only(model.requests)


def test_streaming_system_prefix_is_shared_by_quoted_and_unquoted_tasks(tmp_path):
    systems = []
    schemas = []
    for quoted in (False, True):
        path = tmp_path / ("quoted" if quoted else "ordinary")
        path.mkdir()
        selected = "QUOTE_SELECTION_319"
        question = "解释这个观点。" + (
            f"\n用户选中的会话引用：{selected}" if quoted else ""
        )
        model = CapturedModel([answer()])
        _, store, task, agent = prepare(
            path, model, question=question, history_text=MEMORY
        )
        turn = SimpleNamespace(
            task_id=task,
            cancelled=threading.Event(),
            quote={"text": selected, "source_message_id": 12} if quoted else None,
        )
        token = active_turn.set(turn)
        try:
            outcome = agent.run(
                task, question, context={"text": MEMORY, "source_chunk_ids": []}
            )
        finally:
            active_turn.reset(token)
        assert outcome["status"] == "completed"
        messages = model.requests[0]["messages"]
        systems.append(messages[0].content)
        schemas.append(model.requests[0]["tools"])
        assert "RESEARCH_COMPLETE:" in messages[0].content
        assert "content 留空" in messages[0].content
        assert selected not in messages[0].content
        if quoted:
            assert any(selected in str(m.content) for m in messages)
            assert "以选中文字为首要对象" in "\n".join(str(m.content) for m in messages)
        assert any(MEMORY == m.content for m in messages if m.type == "ai")
    assert systems[0] == systems[1]
    assert schemas[0] == schemas[1]


def test_batch_rejection_is_a_tail_event_and_keeps_static_prefix(tmp_path):
    rejected = AIMessage(
        content="",
        tool_calls=[
            {"name": "search", "args": {"query": "内因果"}, "id": f"rejected-{i}"}
            for i in range(3)
        ],
        usage_metadata=USAGE,
    )
    model = CapturedModel(
        [
            rejected,
            call(
                "get_document_chunks",
                {
                    "document_id": FakeRAG.row["document_id"],
                    "limit": 1,
                    "purpose": "核查作者对于内因果的具体论述",
                },
                "accepted",
            ),
            answer(),
        ]
    )
    cfg, store, task, agent = prepare(tmp_path, model, tool_batch_limit=2)
    outcome = agent.run(
        task, "分析缓存前缀测试论文", context={"text": MEMORY, "source_chunk_ids": []}
    )
    assert outcome["status"] == "completed"
    assert len(model.requests) == 3
    assert all(
        prefix(request) == prefix(model.requests[0]) for request in model.requests
    )
    retry = model.requests[1]["messages"]
    assert "整批未执行" in retry[-1].content
    assert "2" in retry[-1].content
    assert "整批未执行" not in retry[0].content
    assert "整批未执行" not in model.requests[2]["messages"][-1].content
    for request in model.requests:
        assert_complete_tool_groups(request["messages"])
        assert all(
            not call["id"].startswith("rejected-")
            for message in request["messages"]
            if message.type == "ai"
            for call in message.tool_calls
        )
        assert_no_runtime_counters(request["messages"])
    assert store.get_task(task)["tool_calls"] == 1
    events = [
        e["details"] for e in store.events(task) if e["action"] == "单轮工具批次超限"
    ]
    assert events == [{"requested": 3, "limit": 2, "executed": 0}]


def test_forced_final_preserves_prefix_and_tool_schema(tmp_path):
    model = CapturedModel([call("get_chunk", {"chunk_id": CHUNK_ID}, "read"), answer()])
    cfg, store, task, agent = prepare(tmp_path, model, model_call_limit=2)
    outcome = agent.run(
        task, "分析缓存前缀测试论文", context={"text": MEMORY, "source_chunk_ids": []}
    )
    assert outcome["status"] == "completed"
    assert len(model.requests) == 2
    assert model.requests[0]["tools"] == model.requests[1]["tools"]
    assert prefix(model.requests[0]) == prefix(model.requests[1])
    messages = model.requests[1]["messages"]
    assert (
        "FINALIZE" in messages[-1].content
        and "model_call_limit" in messages[-1].content
    )
    assert "FINALIZE" not in messages[0].content
    assert_complete_tool_groups(messages)
    assert_no_runtime_counters(messages)
    assert TaskSafety(cfg, store, task).state()["model_calls"] == 2


def test_retrieval_warning_is_once_at_actual_threshold_and_outside_prefix(tmp_path):
    model = CapturedModel(
        [
            call("search", {"query": "内因果"}, "search-1"),
            call(
                "search",
                {"query": "内因果理论", "purpose": "检索内因果理论的补充论述"},
                "search-2",
            ),
            call(
                "get_neighbors",
                {"chunk_id": CHUNK_ID, "purpose": "核对内因果论述的相邻原文"},
                "neighbor",
            ),
            answer(),
        ]
    )
    _, store, task, agent = prepare(tmp_path, model, retrieval_warning_at=2)
    outcome = agent.run(
        task, "分析缓存前缀测试论文", context={"text": MEMORY, "source_chunk_ids": []}
    )
    assert outcome["status"] == "completed"
    assert len(model.requests) == 4
    assert all(
        prefix(request) == prefix(model.requests[0]) for request in model.requests
    )
    notices = [
        (i, message)
        for i, request in enumerate(model.requests)
        for message in request["messages"]
        if message.type == "human" and "次累计检索" in str(message.content)
    ]
    assert (
        len(notices) == 2
    )  # The one appended warning remains unchanged in later history.
    index, notice = notices[0]
    assert index == 2
    assert "2 次累计检索" in notice.content and "100" not in notice.content
    assert notice is model.requests[index]["messages"][-1]
    assert notices[1][1].content == notice.content
    assert_append_only(model.requests)
    assert all(
        "次累计检索" not in request["messages"][0].content for request in model.requests
    )


def test_runtime_accounting_still_enforces_hard_limit_without_prompt_counters(tmp_path):
    model = CapturedModel([])
    cfg, store, task, agent = prepare(tmp_path, model)
    TaskSafety(cfg, store, task).update(
        started=time.time() - cfg.time_limit_seconds - 1
    )
    outcome = agent.run(
        task, "分析缓存前缀测试论文", context={"text": MEMORY, "source_chunk_ids": []}
    )
    assert outcome["end_reason"] == "time_limit"
    assert not model.requests
