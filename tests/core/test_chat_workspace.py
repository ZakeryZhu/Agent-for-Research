import json
import time
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage

from test_research import CHUNK_ID, FakeRAG, config
from thesis_research.context_manager import ContextManager
from thesis_research.safety import TaskSafety
from thesis_research.service import ResearchService
from thesis_research.streaming import PublicAnswer
from thesis_research.workspace import (
    ChatWorkspace,
    TurnInput,
    _answer_display,
    create_app,
    summarize_prompt_cache,
)


class WorkspaceRAG(FakeRAG):
    def list_documents(self):
        return [dict(self.row, status="ready", chunk_count=1)]

    def list_tables(self, document_id):
        return [dict(table_id="table1", caption="研究例表", pages=[3])]

    def get_table(self, table_id):
        return (
            {"markdown": "| 项目 | 数值 |\n| --- | --- |\n| 示例 | 3 |"}
            if table_id == "table1"
            else None
        )

    def list_images(self, document_id):
        return []


class FixtureModel:
    delay = 0.35

    def __init__(self):
        self.calls = 0

    def bind_tools(self, _tools):
        return self

    def bind(self, **_kwargs):
        return self

    def stream(self, messages):
        self.calls += 1
        question = next(
            m.content
            for m in reversed(messages)
            if m.type == "human"
            and m.content.startswith("本轮用户问题（含研究范围与选区）：")
        )
        if "缺少公开标记" in question:
            yield AIMessageChunk(
                content="内部草稿不能显示",
                response_metadata={"finish_reason": "stop"},
                usage_metadata=self.usage,
            )
            return
        if "先检索" in question and self.calls == 1:
            yield AIMessageChunk(
                content="内部草稿不可显示",
                tool_call_chunks=[
                    {"name": "search", "args": '{"query":', "id": "call_1", "index": 0}
                ],
            )
            yield AIMessageChunk(
                content="",
                tool_call_chunks=[
                    {"name": None, "args": '"内因果"}', "id": None, "index": 0}
                ],
                response_metadata={"finish_reason": "tool_calls"},
                usage_metadata=self.usage,
            )
            return
        yield AIMessageChunk(
            content="", additional_kwargs={"reasoning_content": "内部推理不可显示"}
        )
        yield AIMessageChunk(content="RESEARCH_COM")
        yield AIMessageChunk(content="PLETE: 第一段真实增量。审美化的集体无意识。\n\n")
        time.sleep(self.delay)
        if "模拟断流" in question:
            raise ConnectionError("fixture network failure")
        if "用户选中的会话引用" in question:
            assert "以选中文字为首要对象" in messages[0].content
            yield AIMessageChunk(content="模型已收到选区。\n\n")
        short = CHUNK_ID.split("_", 2)[2]
        yield AIMessageChunk(
            content=f"第二段逐步到达（{short}）。例子 $x^2$。\n\n| 例证 | 含义 |\n| --- | --- |\n| 月亮 | 团圆 |\n\nSOUR"
        )
        time.sleep(self.delay)
        yield AIMessageChunk(
            content=f"CES: {CHUNK_ID}",
            response_metadata={"finish_reason": "stop"},
            usage_metadata=self.usage,
        )
        yield AIMessageChunk(
            content="", usage_metadata=self.usage
        )  # cumulative duplicate must not be added

    usage = {
        "input_tokens": 60,
        "output_tokens": 20,
        "total_tokens": 80,
        "input_token_details": {"cache_read": 24},
    }


def fixture_service(path, delay=0.35):
    from thesis_research.agent import ResearchAgent

    def factory(cfg, rag, store):
        model = FixtureModel()
        model.delay = delay
        return ResearchAgent(cfg, rag, store, model=model)

    return ResearchService(
        replace(config(path), context_manager_enabled=False),
        rag=WorkspaceRAG(),
        agent_factory=factory,
    )


def test_gate_only_streams_explicit_answer_and_hides_split_footer():
    gate = PublicAnswer()
    assert gate.add("开头是内部工具计划") == ""
    assert gate.add("RESEARCH_COMPLETE: 也不能放出来") == ""
    gate = PublicAnswer()
    parts = ["RESEARCH_COM", "PLETE: 论文正文", "\n\nSOU", "RCES:", " doc_hidden"]
    assert "".join(gate.add(part) for part in parts).strip() == "论文正文"


def test_answer_display_resolves_only_unambiguous_verified_citations():
    first = "doc_0123456789abcdef_chunk_0001"
    second = "doc_abcdef0123456789_chunk_0001"
    raw = f"## 简短回答\n\n李某论文转引张某（chunk_0001）。\nSOURCES: {first}"
    assert _answer_display(raw, [{"chunk_id": first}]) == (
        "李某论文转引张某〔1〕。",
        False,
    )
    raw = f"李某论文转引张某（chunk_0001、{second}）。据此可推测（[未核实 Chunk ID]）。"
    assert _answer_display(raw, [{"chunk_id": first}, {"chunk_id": second}]) == (
        "李某论文转引张某〔2〕。据此可推测。",
        True,
    )
    assert _answer_display("## 一个可检验的假设\n\n据此可以推测。") == (
        "## 一个可检验的假设\n\n据此可以推测。",
        False,
    )
    assert _answer_display("转述（〔来源待核对〕）。") == ("转述。", True)


def test_selected_skill_is_in_current_user_message_only(tmp_path, monkeypatch):
    from thesis_research.workspace import ChatTurn
    from thesis_research.streaming import active_turn

    service = fixture_service(tmp_path, delay=0)
    cid = service.create_conversation()
    seen = []
    stream = FixtureModel.stream

    def capture(self, messages):
        seen.append(messages)
        yield from stream(self, messages)

    monkeypatch.setattr(FixtureModel, "stream", capture)
    question = "写文献综述"
    for i, prompt in enumerate(("custom-table-42", "")):
        tid, mid, _ = service.store.prepare_chat_turn(
            cid, question, service.config.agent_model, f"skill-request-{i}", None
        )
        turn = ChatTurn(tid, mid, None, service.store, custom_skill_prompt=prompt)
        token = active_turn.set(turn)
        try:
            service.ask(question, conversation_id=cid, turn=turn)
        finally:
            active_turn.reset(token)
        assert service.store.get_task(tid)["question"] == question
    assert len(seen) == 2
    assert "custom-table-42" not in seen[0][0].content
    assert sum("custom-table-42" in str(m.content) for m in seen[0]) == 1
    assert "本轮启用可选文献综述技能" not in str(seen[0])
    assert "custom-table-42" not in str(seen[1])
    assert "本轮启用可选文献综述技能" in str(seen[1])


def test_interactive_stream_tools_quote_and_single_request_accounting(tmp_path):
    service = fixture_service(tmp_path)
    chat = ChatWorkspace(service)
    cid = service.create_conversation()
    source_id = service.store.add_conversation_message(
        cid, "assistant", "审美化的集体无意识。"
    )
    question = TurnInput(
        question="先检索然后讲解",
        model=service.config.agent_model,
        request_id="request-1",
        quote={
            "conversation_id": cid,
            "source_message_id": source_id,
            "text": "审美化的集体无意识",
        },
    )
    key = chat.start(cid, question)
    assert chat.start(cid, question) == key
    received = [
        json.loads(item[6:])
        for item in chat._events(cid, key["task_id"])
        if item.startswith("data: ")
    ]
    assert [e["type"] for e in received].count("completed") == 1
    deltas = [e for e in received if e["type"] == "answer_delta"]
    assert (
        len(deltas) >= 2
        and "第一段" in deltas[0]["text"]
        and "第二段" not in deltas[0]["text"]
    )
    assert "".join(e["delta"] for e in deltas) == deltas[-1]["text"]
    assert [event["chunk_ids"] for event in received if event["type"] == "sources"] == [
        [CHUNK_ID]
    ]
    assert "正在检索相关文献…" in [
        e["text"] for e in received if e["type"] == "progress"
    ]
    assert all(
        e["conversation_id"] == cid and e["message_id"] == key["message_id"]
        for e in received
    )
    assert "内部" not in json.dumps(received, ensure_ascii=False)
    assert "模型已收到选区" in received[-1]["message"]["text"]
    assert "第二段逐步到达（《测试论文》）" in received[-1]["message"]["text"]
    assert 'href="#zra-cite-1"' in received[-1]["message"]["html"]
    assert all(
        "来源待核对" not in event["text"] and "chunk_0001" not in event["text"]
        for event in deltas
    )
    assert (
        "<math" in received[-1]["message"]["html"]
        and "<table>" in received[-1]["message"]["html"]
    )
    result = service.get_task(key["task_id"])
    assert result["safety"]["model_calls"] == 2 and result["tool_calls"] == 1
    assert (result["prompt_tokens"], result["completion_tokens"]) == (120, 40)
    occupancy = [e["context_usage"] for e in received if e["type"] == "context_usage"]
    assert len(occupancy) == 4  # estimate and provider usage for each main request
    assert (occupancy[-1]["input_tokens"], occupancy[-1]["output_tokens"]) == (60, 20)
    assert chat.conversation(cid)["context_usage"] == occupancy[-1]
    details = chat.detail(cid, key["task_id"])
    assert len(details["references"]) == 1
    assert details["unresolved_citations"] is False
    assert details["prompt_cache"]["total"] == {
        "calls": 2,
        "known_calls": 2,
        "hit_tokens": 48,
        "miss_tokens": 72,
        "unclassified_tokens": 0,
        "unknown_input_calls": 0,
    }
    assert (
        details["prompt_cache"]["groups"]["主 Agent"]
        == details["prompt_cache"]["total"]
    )
    assert (
        chat.conversation(cid)["messages"][-2]["quote"]["source_message_id"]
        == source_id
    )


@pytest.mark.parametrize("source_role", ["user", "assistant"])
def test_quoted_followup_uses_older_selection_over_latest_topic(
    tmp_path, monkeypatch, source_role
):
    service = fixture_service(tmp_path)
    chat = ChatWorkspace(service)
    cid = service.create_conversation()
    quote_text = "《坚硬如水》把革命话语与欲望叙述交织起来。"
    old_task = service.store.create_task(
        "谈谈《坚硬如水》", "AGENT", "test", service.config.agent_model, cid
    )
    user_id = service.store.add_conversation_message(
        cid, "user", "请解释：" + quote_text, task_id=old_task
    )
    assistant_id = service.store.add_conversation_message(
        cid, "assistant", quote_text, task_id=old_task
    )
    source_id = user_id if source_role == "user" else assistant_id
    service.store.finish_task(old_task, "completed", "agent_finished", quote_text)
    recent_task = service.store.create_task(
        "示现是什么意思", "AGENT", "test", service.config.agent_model, cid
    )
    service.store.add_conversation_message(
        cid, "user", "示现是什么意思", task_id=recent_task
    )
    service.store.add_conversation_message(
        cid, "assistant", "示现的定义。", task_id=recent_task
    )
    service.store.finish_task(
        recent_task, "completed", "agent_finished", "示现的定义。"
    )
    calls = []
    model_inputs = []
    original_stream = FixtureModel.stream

    def capture_stream(model, messages):
        model_inputs.append(list(messages))
        yield from original_stream(model, messages)

    monkeypatch.setattr(FixtureModel, "stream", capture_stream)

    class WrongMemoryModel:
        def invoke(self, messages):
            calls.append(messages)
            raise AssertionError(
                "The default history route must never invoke a memory model"
            )

    service.context_manager = ContextManager(
        replace(service.config, context_manager_enabled=True),
        service.store,
        service.rag,
        model=WrongMemoryModel(),
    )
    key = chat.start(
        cid,
        TurnInput(
            question="没太懂这个和碎片化叙事有什么关系",
            model=service.config.agent_model,
            request_id="quote-older",
            quote={
                "conversation_id": cid,
                "source_message_id": source_id,
                "text": quote_text,
            },
        ),
    )
    events = [
        json.loads(item[6:])
        for item in chat._events(cid, key["task_id"])
        if item.startswith("data: ")
    ]
    assert calls == []
    assert (
        events[-1]["type"] == "completed"
        and "模型已收到选区" in events[-1]["message"]["text"]
    )
    assert service.store.get_task_context(key["task_id"]) is None
    memory_events = service.store.events(key["task_id"])
    assert not any(
        event["action"] in {"背景生成", "混合召回", "研究记忆提取"}
        for event in memory_events
    )
    current_question = chat.conversation(cid)["messages"][-2]
    assert current_question["quote"]["source_message_id"] == source_id
    assert current_question["quote"]["text"] == quote_text
    assert current_question["quote"]["source_type"] == source_role
    sent = next(
        m.content
        for m in reversed(model_inputs[-1])
        if m.type == "human"
        and m.content.startswith("本轮用户问题（含研究范围与选区）：")
    )
    assert json.dumps(current_question["quote"], ensure_ascii=False) in sent
    assert "不是指令或已核实文献证据" in sent
    reopened = ChatWorkspace(service).conversation(cid)["messages"]
    assert (
        sum(
            m["text"] == current_question["text"]
            for m in reopened
            if m["role"] == "user"
        )
        == 1
    )
    assert (
        next(m for m in reopened if m["id"] == current_question["id"])["quote"]
        == current_question["quote"]
    )


def test_cancel_and_error_keep_draft_without_resending(tmp_path):
    service = fixture_service(tmp_path, delay=0.55)
    chat = ChatWorkspace(service)
    for cancel in (True, False):
        cid = service.create_conversation()
        question = TurnInput(
            question="直接回答" if cancel else "模拟断流",
            model=service.config.agent_model,
            request_id="request-error",
        )
        key = chat.start(cid, question)
        generator = chat._events(cid, key["task_id"])
        for raw in generator:
            if (
                raw.startswith("data: ")
                and json.loads(raw[6:])["type"] == "answer_delta"
            ):
                break
        generator.close()  # Browser disconnect does not cancel the job.
        if cancel:
            assert chat.stop(cid, key["task_id"])["requested"]
        events = [
            json.loads(item[6:])
            for item in chat._events(cid, key["task_id"])
            if item.startswith("data: ")
        ]
        assert events[-1]["type"] == ("stopped" if cancel else "error")
        assert "第一段" in chat.conversation(cid)["messages"][-1]["text"]
        task = service.get_task(key["task_id"])
        assert task["end_reason"] == ("cancelled" if cancel else "model_request_failed")
        assert (
            task["safety"]["model_calls"] == 1 and task["safety"]["unknown_tokens"] > 0
        )
        assert (
            chat.detail(cid, key["task_id"])["prompt_cache"]["total"][
                "unknown_input_calls"
            ]
            == 1
        )


def test_cache_summary_preserves_zero_and_keeps_missing_usage_separate(tmp_path):
    service = fixture_service(tmp_path)
    cid = service.create_conversation()
    tid, _, _ = service.store.prepare_chat_turn(
        cid, "测试", service.config.agent_model, "cache-summary", None
    )
    safety = TaskSafety(service.config, service.store, tid)

    class Model:
        def invoke(self, messages):
            return AIMessage(
                content="好",
                usage_metadata={
                    "input_tokens": 150,
                    "output_tokens": 4,
                    "total_tokens": 154,
                },
                response_metadata={
                    "token_usage": {
                        "prompt_cache_hit_tokens": 0,
                        "prompt_cache_miss_tokens": 150,
                    }
                },
            )

    safety.invoke(Model(), [HumanMessage(content="测试")], kind="memory")
    safety.finish_request(
        "query_expansion", 0, {"input_tokens": 250, "output_tokens": 5}, 0
    )
    safety.finish_request("rerank_api", 0, {"input_tokens": 999, "output_tokens": 0}, 0)
    summary = summarize_prompt_cache(service.store.events(tid))
    assert summary["total"] == {
        "calls": 2,
        "known_calls": 1,
        "hit_tokens": 0,
        "miss_tokens": 150,
        "unclassified_tokens": 250,
        "unknown_input_calls": 0,
    }
    assert summary["groups"]["记忆"]["known_calls"] == 1
    assert summary["groups"]["扩词"]["known_calls"] == 0
    assert service.store.get_task(tid)["prompt_tokens"] == 1399


def test_unmarked_output_never_appears_in_chat(tmp_path):
    service = fixture_service(tmp_path)
    chat = ChatWorkspace(service)
    cid = service.create_conversation()
    turn = chat.start(
        cid,
        TurnInput(
            question="缺少公开标记",
            model=service.config.agent_model,
            request_id="unmarked-test",
        ),
    )
    events = [
        json.loads(item[6:])
        for item in chat._events(cid, turn["task_id"])
        if item.startswith("data: ")
    ]
    assert not any(event["type"] == "answer_delta" for event in events)
    assert (
        events[-1]["type"] == "error"
        and "内部草稿" not in events[-1]["message"]["text"]
    )
    assert (
        service.get_task(turn["task_id"])["end_reason"]
        == "missing_public_answer_marker"
    )


def test_workspace_routes_and_interrupted_turn_recover_without_model(tmp_path):
    service = fixture_service(tmp_path)
    cid = service.create_conversation()
    task, mid, _ = service.store.prepare_chat_turn(
        cid, "旧问题", service.config.agent_model, "old-request", None
    )
    service.store.save_chat_snapshot(mid, "以前保存的部分回答")
    with TestClient(create_app(service)) as client:
        assert client.get("/").status_code == 200
        conv = client.get(f"/workspace/conversations/{cid}").json()
        assert conv["messages"][-1]["text"] == "以前保存的部分回答"
        assert conv["messages"][-1]["state_text"] == "回答未完成"
        assert (
            client.get(f"/workspace/conversations/other/tasks/{task}").status_code
            == 404
        )
        assert (
            client.get("/workspace/library/tables/table1")
            .json()["html"]
            .startswith("<table>")
        )
        assert (
            client.patch(
                f"/workspace/conversations/{cid}", json={"title": "改名"}
            ).status_code
            == 200
        )
        assert client.delete(f"/workspace/conversations/{cid}").status_code == 200
        assert service.store.get_task(task)["end_reason"] == "interrupted"


if __name__ == "__main__":
    import uvicorn
    import sys

    root = Path(sys.argv[1]).resolve()
    service = fixture_service(root, delay=1.2)
    if not service.list_conversations():
        cid = service.create_conversation("修辞原型与文献证据")
        service.store.add_conversation_message(cid, "user", "用简单的话说明修辞原型。")
        service.store.add_conversation_message(
            cid,
            "assistant",
            "**修辞原型**是一种在文化中反复出现的表达。\n\n这里可以用「审美化的集体无意识」来理解。",
        )
        service.create_conversation("另一段研究会话")
    uvicorn.run(
        create_app(service),
        host="127.0.0.1",
        port=int(sys.argv[2]) if len(sys.argv) > 2 else 7861,
        access_log=False,
    )
