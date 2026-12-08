"""Long-answer protocol regression using the installed SDK and offline streams."""

import json
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    HumanMessage,
    SystemMessage,
)
from langchain_openai import ChatOpenAI

from test_execution_retrieval import setup
from test_research import CHUNK_ID, config
from test_chat_workspace import WorkspaceRAG
from thesis_research.agent import ResearchAgent
from thesis_research.completion import continuation_messages
from thesis_research.config import ResearchConfig
from thesis_research.safety import SafetyStop
from thesis_research.service import ResearchService
from thesis_research.streaming import TurnCancelled, active_turn
from thesis_research.ui import format_work_log
from thesis_research.workspace import ChatWorkspace, TurnInput


def response(request, calls, script):
    body = json.loads(request.content)
    calls.append(body)
    step = script[len(calls) - 1]
    usage = {
        "prompt_tokens": 1000,
        "completion_tokens": step.get("tokens", 5000),
        "prompt_tokens_details": {"cached_tokens": 800},
    }
    usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]
    base = dict(id="fixture", created=0, model=body["model"])
    if not body.get("stream"):
        return httpx.Response(
            200,
            json=dict(
                base,
                object="chat.completion",
                usage=usage,
                choices=[
                    dict(
                        index=0,
                        message=dict(role="assistant", content=step["text"]),
                        finish_reason=step["finish"],
                    )
                ],
            ),
        )
    chunks = []
    texts = step.get("parts", [step.get("text", "")])
    for i, text in enumerate(texts):
        delta = {"content": text}
        if step.get("tools"):
            delta["tool_calls"] = step["tools"]
        chunks.append(
            dict(
                base,
                object="chat.completion.chunk",
                usage=usage,
                choices=[
                    dict(
                        index=0,
                        delta=delta,
                        finish_reason=step["finish"] if i == len(texts) - 1 else None,
                    )
                ],
            )
        )
    # Duplicate cumulative usage snapshot must count once per HTTP request.
    chunks.append(dict(base, object="chat.completion.chunk", choices=[], usage=usage))
    return httpx.Response(
        200,
        text="".join("data: " + json.dumps(c) + "\n\n" for c in chunks)
        + "data: [DONE]\n\n",
        headers={"content-type": "text/event-stream"},
    )


@pytest.mark.parametrize(
    "model_name", ["zai-org/GLM-5.3-Flash", "deepseek-flash", "custom/model"]
)
@pytest.mark.parametrize("streaming", [True, False])
def test_main_reserves_20000_and_accepts_more_than_4096_tokens(
    tmp_path, model_name, streaming
):
    cfg, store, task, safety = setup(tmp_path)
    calls, deltas = [], []
    script = [
        dict(
            text="RESEARCH_COMPLETE: " + ("研究正文。" * 2000),
            finish="stop",
            tokens=11000,
        )
    ]
    token = (
        active_turn.set(
            SimpleNamespace(
                task_id=task, cancelled=threading.Event(), on_delta=deltas.append
            )
        )
        if streaming
        else None
    )
    try:
        with httpx.Client(
            transport=httpx.MockTransport(lambda r: response(r, calls, script))
        ) as client:
            model = ChatOpenAI(
                model=model_name,
                api_key="offline",
                base_url="https://offline.invalid/v1",
                http_client=client,
                streaming=True,
                max_retries=0,
            )
            answer = safety.invoke(model, [HumanMessage(content="完整长综述")])
    finally:
        if token is not None:
            active_turn.reset(token)
    assert (
        len(calls) == 1
        and calls[0].get("max_completion_tokens", calls[0].get("max_tokens")) == 20000
    )
    assert store.get_task(task)["completion_tokens"] == 11000
    assert len(answer.content) > 8000
    if streaming:
        assert "".join(deltas) == "研究正文。" * 2000


@pytest.mark.parametrize("streaming", [True, False])
def test_length_continues_with_stable_prefix_and_one_ledger_entry_per_request(
    tmp_path, streaming
):
    cfg, store, task, safety = setup(tmp_path)
    calls, deltas = [], []
    texts = [
        "RESEARCH_COMPLETE: ## 国外\n甲",
        "乙\n\n## 国内\n丙",
        "\n\nSOURCES: " + CHUNK_ID,
    ]
    script = [
        dict(text=texts[0], finish="length"),
        dict(text=texts[1], finish="length"),
        dict(text=texts[2], finish="stop", tokens=80),
    ]
    base = [
        SystemMessage(content="stable instructions"),
        HumanMessage(content="frozen memory and question"),
    ]
    token = (
        active_turn.set(
            SimpleNamespace(
                task_id=task, cancelled=threading.Event(), on_delta=deltas.append
            )
        )
        if streaming
        else None
    )
    try:
        with httpx.Client(
            transport=httpx.MockTransport(lambda r: response(r, calls, script))
        ) as client:
            model = ChatOpenAI(
                model="custom/model",
                api_key="offline",
                base_url="https://offline.invalid/v1",
                http_client=client,
                streaming=True,
                max_retries=0,
            )
            tools = [
                {
                    "type": "function",
                    "function": {
                        "name": "read",
                        "description": "read source",
                        "parameters": {"type": "object", "properties": {}},
                    },
                }
            ]
            answer = safety.invoke(model.bind_tools(tools), base)
    finally:
        if token is not None:
            active_turn.reset(token)
    assert answer.content == "".join(texts)
    assert len(calls) == 3
    assert all(c.get("tool_choice") == calls[0].get("tool_choice") for c in calls)
    assert all(
        c["messages"][:2] == calls[0]["messages"] and c["tools"] == calls[0]["tools"]
        for c in calls
    )
    assert all(
        c.get("max_completion_tokens", c.get("max_tokens")) == 20000 for c in calls
    )
    assert calls[2]["messages"][-2]["content"] == "".join(texts[:2])
    task_row = store.get_task(task)
    assert (task_row["prompt_tokens"], task_row["completion_tokens"]) == (3000, 10080)
    requests = [e["details"] for e in store.events(task) if e["action"] == "模型调用"]
    assert len(requests) == 3 and [e["finish_reason"] for e in requests] == [
        "length",
        "length",
        "stop",
    ]
    assert all(
        e["prompt_cache"] == {"hit_tokens": 800, "miss_tokens": 200} for e in requests
    )
    if streaming:
        assert "".join(deltas) == "## 国外\n甲乙\n\n## 国内\n丙\n\n"


@pytest.mark.parametrize("streaming", [True, False])
@pytest.mark.parametrize("split", [1, 31, 50000])
def test_unmarked_long_review_is_preserved_and_continued_without_regeneration(
    tmp_path, streaming, split
):
    _, store, task, safety = setup(tmp_path)
    calls, deltas = [], []
    first = (
        "# 修辞学文献综述\n\n"
        + "研究者对修辞学历史分期有不同解释，需要结合各自论据进行比较。" * 900
    )
    final = "\n\n## 结论\n两种解释的适用范围有所不同。\nSOURCES: " + CHUNK_ID
    script = [
        dict(
            text=first,
            parts=[first[i : i + split] for i in range(0, len(first), split)],
            finish="length",
            tokens=20000,
        ),
        dict(text=final, finish="stop", tokens=100),
    ]
    base = [
        SystemMessage(content="fixed schema and instructions"),
        HumanMessage(content="写完整综述"),
    ]
    token = (
        active_turn.set(
            SimpleNamespace(
                task_id=task, cancelled=threading.Event(), on_delta=deltas.append
            )
        )
        if streaming
        else None
    )
    try:
        with httpx.Client(
            transport=httpx.MockTransport(lambda r: response(r, calls, script))
        ) as client:
            model = ChatOpenAI(
                model="offline",
                api_key="offline",
                base_url="https://offline.invalid/v1",
                http_client=client,
                max_retries=0,
            )
            model = model.bind_tools(
                [
                    {
                        "type": "function",
                        "function": {
                            "name": "read",
                            "parameters": {"type": "object", "properties": {}},
                        },
                    }
                ]
            )
            answer = safety.invoke(model, base)
    finally:
        if token is not None:
            active_turn.reset(token)
    assert len(calls) == 2
    assert answer.content == first + final
    assert calls[1]["messages"][:2] == calls[0]["messages"]
    assert calls[1]["tools"] == calls[0]["tools"]
    assert calls[1].get("tool_choice") == calls[0].get("tool_choice")
    assert calls[1]["messages"][-2]["content"] == first
    assert store.get_task(task)["completion_tokens"] == 20100
    assert not any(e["action"] == "重试模型决策" for e in store.events(task))
    if streaming:
        assert "".join(deltas) == (first + final).split("SOURCES:")[0]
        assert (
            len([e for e in store.events(task) if e["action"] == "恢复未标记正文"]) == 1
        )


@pytest.mark.parametrize("heading", ["", "## 核心发现\n\n"])
def test_clear_unmarked_completed_prose_is_delivered_once(tmp_path, heading):
    _, store, task, safety = setup(tmp_path)
    calls, deltas = [], []
    text = (
        heading
        + "这篇论文比较了两种修辞学解释框架。作者指出，两种框架各有适用范围，结论需要结合研究对象理解。"
    )
    script = [dict(parts=[text[:2], text[2:20], text[20:]], finish="stop", tokens=50)]
    token = active_turn.set(
        SimpleNamespace(
            task_id=task, cancelled=threading.Event(), on_delta=deltas.append
        )
    )
    try:
        with httpx.Client(
            transport=httpx.MockTransport(lambda r: response(r, calls, script))
        ) as client:
            model = ChatOpenAI(
                model="offline",
                api_key="offline",
                base_url="https://offline.invalid/v1",
                http_client=client,
                max_retries=0,
            )
            answer = safety.invoke(model, [HumanMessage(content="主要发现")])
    finally:
        active_turn.reset(token)
    assert answer.content == text and "".join(deltas) == text
    assert len(calls) == 1 and store.get_task(task)["completion_tokens"] == 50


@pytest.mark.parametrize(
    "private",
    [
        '{"answer": "需要先研究的内部记录", "findings": [',
        '```json\n{"tool_calls": [{"name":"read"',
        "# Analysis\n\nI need to search for papers first. Then I should write a review.",
        "# 修辞学文献综述\n\n我需要先检查全部材料。用户要求非常长的回答，所以应该先设计一个方案。",
        "<think>这些是内部推理，需要先调用工具检查来源。</think>",
    ],
)
def test_unmarked_private_or_structured_output_is_not_recovered(tmp_path, private):
    _, store, task, safety = setup(tmp_path)
    calls, deltas = [], []
    script = [dict(text=private, finish="length", tokens=20)] * 3
    token = active_turn.set(
        SimpleNamespace(
            task_id=task, cancelled=threading.Event(), on_delta=deltas.append
        )
    )
    try:
        with httpx.Client(
            transport=httpx.MockTransport(lambda r: response(r, calls, script))
        ) as client:
            model = ChatOpenAI(
                model="offline",
                api_key="offline",
                base_url="https://offline.invalid/v1",
                http_client=client,
                max_retries=0,
            )
            with pytest.raises(ValueError, match="model_stream_length"):
                safety.invoke(model, [HumanMessage(content="q")])
    finally:
        active_turn.reset(token)
    assert len(calls) == 3 and not deltas
    assert store.get_task(task)["completion_tokens"] == 60
    assert all(private not in str(call["messages"]) for call in calls[1:])


def test_unmarked_prose_with_tool_call_stays_private(tmp_path):
    _, store, task, safety = setup(tmp_path)
    calls, deltas = [], []
    prose = (
        "# 文献综述\n\n研究者对修辞学的历史分期有不同解释。这一问题需要核查相关来源。"
    )
    script = [
        dict(
            text=prose,
            finish="tool_calls",
            tokens=50,
            tools=[
                {
                    "index": 0,
                    "id": "lookup",
                    "type": "function",
                    "function": {"name": "search", "arguments": '{"query":"rhetoric"}'},
                }
            ],
        )
    ]
    token = active_turn.set(
        SimpleNamespace(
            task_id=task, cancelled=threading.Event(), on_delta=deltas.append
        )
    )
    try:
        with httpx.Client(
            transport=httpx.MockTransport(lambda r: response(r, calls, script))
        ) as client:
            model = ChatOpenAI(
                model="offline",
                api_key="offline",
                base_url="https://offline.invalid/v1",
                http_client=client,
                max_retries=0,
            )
            answer = safety.invoke(model, [HumanMessage(content="q")])
    finally:
        active_turn.reset(token)
    assert len(answer.tool_calls) == 1 and not deltas
    assert not any(e["action"] == "恢复未标记正文" for e in store.events(task))


def test_unmarked_prose_cannot_publish_before_a_late_tool_chunk(tmp_path):
    _, _, task, safety = setup(tmp_path)
    deltas = []

    class Model:
        def stream(self, messages):
            yield AIMessageChunk(
                content="# 文献综述\n\n研究者对修辞学的历史分期有不同解释。这一问题需要核查相关来源。"
            )
            assert not deltas
            yield AIMessageChunk(
                content="",
                tool_call_chunks=[
                    {
                        "index": 0,
                        "id": "lookup",
                        "name": "search",
                        "args": '{"query":"rhetoric"}',
                    }
                ],
                response_metadata={"finish_reason": "tool_calls"},
            )

    token = active_turn.set(
        SimpleNamespace(
            task_id=task, cancelled=threading.Event(), on_delta=deltas.append
        )
    )
    try:
        answer = safety.invoke(Model(), [HumanMessage(content="q")])
    finally:
        active_turn.reset(token)
    assert len(answer.tool_calls) == 1 and not deltas


def test_chat_recovers_unmarked_review_and_saves_single_combined_answer(tmp_path):
    models = []
    stream_observed = threading.Event()
    first = "# 修辞学文献综述\n\n研究者对历史分期的解释存在差别。需要结合研究对象和实际文献理解这些解释。"
    last = "\n\n## 结论\n后半正文已完成核对（" + CHUNK_ID + "）。\nSOURCES: " + CHUNK_ID

    class Model:
        def __init__(self):
            self.calls = 0

        def bind_tools(self, tools):
            return self

        def bind(self, **kw):
            return self

        def stream(self, messages):
            self.calls += 1
            if self.calls == 1:
                yield AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "index": 0,
                            "id": "read",
                            "name": "search",
                            "args": json.dumps({"query": "内因果"}),
                        }
                    ],
                    response_metadata={"finish_reason": "tool_calls"},
                )
            elif self.calls == 2:
                yield AIMessageChunk(
                    content=first, response_metadata={"finish_reason": "length"}
                )
            else:
                assert self.calls == 3 and messages[-2].content == first
                assert stream_observed.wait(5), (
                    "first answer must be visible before continuation completes"
                )
                yield AIMessageChunk(
                    content=last, response_metadata={"finish_reason": "stop"}
                )

    def factory(cfg, rag, store):
        model = Model()
        models.append(model)
        return ResearchAgent(cfg, rag, store, model=model)

    cfg = config(tmp_path)
    service = ResearchService(cfg, rag=WorkspaceRAG(), agent_factory=factory)
    chat = ChatWorkspace(service)
    cid = service.create_conversation()
    key = chat.start(
        cid,
        TurnInput(
            question="长综述",
            model=cfg.agent_model,
            request_id="unmarked-review-request",
        ),
    )
    events = []
    try:
        for raw in chat._events(cid, key["task_id"]):
            if not raw.startswith("data: "):
                continue
            event = json.loads(raw[6:])
            events.append(event)
            if event["type"] == "answer_delta" and "历史分期" in event.get("text", ""):
                stream_observed.set()
    finally:
        stream_observed.set()
    task = service.get_task(key["task_id"])
    saved = chat.conversation(cid)["messages"][-1]["text"]
    assert task["status"] == "completed" and models[0].calls == 3
    assert (
        saved.count("研究者对历史分期的解释存在差别") == 1
        and "后半正文已完成核对" in saved
    )
    assert task["tool_calls"] == 1 and task["references"][0]["chunk_id"] == CHUNK_ID
    assert not any(e["action"] == "重试模型决策" for e in task["events"])
    assert any(
        e["type"] == "answer_delta" and "历史分期" in e.get("text", "") for e in events
    )


def test_continuation_rejects_tools_without_changing_provider_prefix(tmp_path):
    cfg, store, task, safety = setup(tmp_path)
    calls, deltas = [], []
    script = [
        dict(text="RESEARCH_COMPLETE: 已保存的正文。", finish="length"),
        dict(
            text="",
            finish="tool_calls",
            tokens=20,
            tools=[
                {
                    "index": 0,
                    "id": "must-not-execute",
                    "type": "function",
                    "function": {"name": "read", "arguments": "{}"},
                }
            ],
        ),
    ]
    token = active_turn.set(
        SimpleNamespace(
            task_id=task, cancelled=threading.Event(), on_delta=deltas.append
        )
    )
    try:
        with httpx.Client(
            transport=httpx.MockTransport(lambda r: response(r, calls, script))
        ) as client:
            model = ChatOpenAI(
                model="offline",
                api_key="offline",
                base_url="https://offline.invalid/v1",
                http_client=client,
                max_retries=0,
            )
            model = model.bind_tools(
                [
                    {
                        "type": "function",
                        "function": {
                            "name": "read",
                            "parameters": {"type": "object", "properties": {}},
                        },
                    }
                ]
            )
            with pytest.raises(ValueError, match="mixed_public_answer_and_tools"):
                safety.invoke(model, [HumanMessage(content="long answer")])
    finally:
        active_turn.reset(token)
    assert len(calls) == 2 and calls[1]["tools"] == calls[0]["tools"]
    assert calls[1].get("tool_choice") == calls[0].get("tool_choice")
    assert store.get_task(task)["tool_calls"] == 0
    assert "已保存的正文" in safety.answer_draft


def test_repeated_marker_split_across_continuation_chunks_is_hidden(tmp_path):
    cfg, store, task, safety = setup(tmp_path)
    calls, deltas = [], []
    script = [
        dict(text="RESEARCH_COMPLETE: 第一段。", finish="length"),
        dict(
            parts=["RESEARCH_COM", "PLETE: ", "第二段。", "\nSOUR", "CES: " + CHUNK_ID],
            finish="stop",
        ),
    ]
    token = active_turn.set(
        SimpleNamespace(
            task_id=task, cancelled=threading.Event(), on_delta=deltas.append
        )
    )
    try:
        with httpx.Client(
            transport=httpx.MockTransport(lambda r: response(r, calls, script))
        ) as client:
            model = ChatOpenAI(
                model="offline",
                api_key="offline",
                base_url="https://offline.invalid/v1",
                http_client=client,
                max_retries=0,
            )
            answer = safety.invoke(model, [HumanMessage(content="long")])
    finally:
        active_turn.reset(token)
    assert "".join(deltas) == "第一段。第二段。\n"
    assert answer.content.count("RESEARCH_COMPLETE:") == 1 and answer.content.endswith(
        CHUNK_ID
    )


def test_truncated_tool_never_executes_and_retry_uses_clean_history(tmp_path):
    cfg, store, task, safety = setup(tmp_path)
    calls, deltas = [], []
    script = [
        dict(
            text="",
            finish="length",
            tools=[
                {
                    "index": 0,
                    "id": "incomplete",
                    "type": "function",
                    "function": {
                        "name": "read",
                        "arguments": '{"document_id":"truncated',
                    },
                }
            ],
        ),
        dict(text="RESEARCH_COMPLETE: 完整决定", finish="stop"),
    ]
    token = active_turn.set(
        SimpleNamespace(
            task_id=task, cancelled=threading.Event(), on_delta=deltas.append
        )
    )
    try:
        with httpx.Client(
            transport=httpx.MockTransport(lambda r: response(r, calls, script))
        ) as client:
            model = ChatOpenAI(
                model="offline",
                api_key="offline",
                base_url="https://offline.invalid/v1",
                http_client=client,
                max_retries=0,
            )
            answer = safety.invoke(model, [HumanMessage(content="question")])
    finally:
        active_turn.reset(token)
    assert not answer.tool_calls and "".join(deltas) == "完整决定"
    assert all(
        m["role"] != "tool" and not m.get("tool_calls") for m in calls[1]["messages"]
    )
    assert "truncated" not in json.dumps(calls[1])
    assert (
        safety.state()["model_calls"] == 2 and store.get_task(task)["tool_calls"] == 0
    )


@pytest.mark.parametrize(
    ("finish", "arguments", "issue"),
    [
        ("tool_calls", '{"query":"不应执行的查询"', "invalid_arguments"),
        ("stop", '{"query":"不应执行的查询"}', "unexpected_finish_reason"),
        ("tool_calls", None, "missing_calls"),
    ],
)
def test_chat_recovers_tool_stream_without_repeating_retrieval(
    tmp_path, finish, arguments, issue
):
    calls = []
    initial_tool = {
        "index": 0,
        "id": "valid-search",
        "type": "function",
        "function": {"name": "search", "arguments": '{"query":"内因果"}'},
    }
    broken_tools = (
        [
            {
                "index": 0,
                "id": "broken-search",
                "type": "function",
                "function": {"name": "search", "arguments": arguments},
            }
        ]
        if arguments
        else []
    )
    script = [
        dict(finish="tool_calls", tools=[initial_tool], tokens=20),
        dict(finish=finish, tools=broken_tools, tokens=30),
        dict(
            text=f"RESEARCH_COMPLETE: 已核对材料（{CHUNK_ID}）。\nSOURCES: {CHUNK_ID}",
            finish="stop",
            tokens=40,
        ),
    ]
    cfg = config(tmp_path)
    with httpx.Client(
        transport=httpx.MockTransport(lambda r: response(r, calls, script))
    ) as client:
        model = ChatOpenAI(
            model=cfg.agent_model,
            api_key="offline",
            base_url="https://offline.invalid/v1",
            http_client=client,
            max_retries=0,
        )
        service = ResearchService(
            cfg,
            rag=WorkspaceRAG(),
            agent_factory=lambda c, r, s: ResearchAgent(c, r, s, model=model),
        )
        chat = ChatWorkspace(service)
        cid = service.create_conversation()
        turn = chat.start(
            cid,
            TurnInput(
                question="综述内因果",
                model=cfg.agent_model,
                request_id="recover-tool-stream",
            ),
        )
        events = [
            json.loads(e[6:])
            for e in chat._events(cid, turn["task_id"])
            if e.startswith("data: ")
        ]

    task = service.get_task(turn["task_id"])
    assert task["status"] == "completed" and task["tool_calls"] == 1
    assert [ref["chunk_id"] for ref in task["references"]] == [CHUNK_ID]
    assert len(calls) == 3 and calls[2]["messages"][:-1] == calls[1]["messages"]
    assert calls[2]["tools"] == calls[1]["tools"]
    assert any(
        m["role"] == "tool" and m["tool_call_id"] == "valid-search"
        for m in calls[2]["messages"]
    )
    assert all(m.get("tool_call_id") != "broken-search" for m in calls[2]["messages"])
    assert (task["prompt_tokens"], task["completion_tokens"]) == (3000, 90)
    requests = [e["details"] for e in task["events"] if e["action"] == "模型调用"]
    assert (
        requests[1]["tool_stream_issue"] == issue
        and requests[1]["finish_reason"] == finish
    )
    assert "不应执行的查询" not in json.dumps(requests, ensure_ascii=False)
    assert any(
        "正在重试当前步骤" in e.get("text", "")
        for e in events
        if e["type"] == "progress"
    )
    work_log = format_work_log(task)
    assert f"结束状态 {finish}" in work_log and "第 1 次重试当前模型决策" in work_log


def test_tool_stream_and_length_errors_share_retry_limit(tmp_path):
    _, store, task, safety = setup(tmp_path)
    calls, deltas = [], []
    broken_tool = {
        "index": 0,
        "id": "broken",
        "type": "function",
        "function": {"name": "search", "arguments": '{"query":"partial"'},
    }
    script = [
        dict(finish=finish, tools=[broken_tool], tokens=10)
        for finish in ("length", "stop", "tool_calls")
    ]
    token = active_turn.set(
        SimpleNamespace(
            task_id=task, cancelled=threading.Event(), on_delta=deltas.append
        )
    )
    try:
        with httpx.Client(
            transport=httpx.MockTransport(lambda r: response(r, calls, script))
        ) as client:
            model = ChatOpenAI(
                model="offline",
                api_key="offline",
                base_url="https://offline.invalid/v1",
                http_client=client,
                max_retries=0,
            )
            with pytest.raises(ValueError, match="incomplete_tool_stream"):
                safety.invoke(model, [HumanMessage(content="q")])
    finally:
        active_turn.reset(token)
    assert len(calls) == 3 and not deltas
    assert (
        store.get_task(task)["tool_calls"] == 0
        and store.get_task(task)["completion_tokens"] == 30
    )
    retries = [
        e["details"]["reason"]
        for e in store.events(task)
        if e["action"] == "重试模型决策"
    ]
    assert retries == ["model_stream_length", "incomplete_tool_stream"]


def test_reasoning_only_length_retry_is_bounded_and_metered(tmp_path):
    _, store, task, safety = setup(tmp_path)

    class Empty:
        def invoke(self, messages):
            return AIMessage(
                content="",
                response_metadata={"finish_reason": "length"},
                usage_metadata={
                    "input_tokens": 100,
                    "output_tokens": 5000,
                    "total_tokens": 5100,
                },
            )

    with pytest.raises(ValueError, match="model_stream_length"):
        safety.invoke(Empty(), [HumanMessage(content="q")])
    assert (
        safety.state()["model_calls"] == 3
        and store.get_task(task)["completion_tokens"] == 15000
    )


def test_continuation_preserves_complete_draft_for_context_preflight(tmp_path):
    _, _, _, safety = setup(tmp_path)
    base = [SystemMessage(content="fixed"), HumanMessage(content="fixed memory")]
    draft = "RESEARCH_COMPLETE: ## 已写标题\n" + ("内容。" * 10000) + "END_OF_DRAFT"
    result = continuation_messages(safety, object(), base, draft)
    assert result[:2] == base and result[-2].content.endswith("END_OF_DRAFT")
    assert "已写标题" in result[-2].content
    assert result[-2].content == draft


@pytest.mark.parametrize("stop", ["cancel", "time", "calls"])
def test_continuation_respects_limits_and_retains_published_draft(tmp_path, stop):
    cfg, store, task, safety = setup(tmp_path)
    deltas = []
    turn = SimpleNamespace(
        task_id=task, cancelled=threading.Event(), on_delta=deltas.append
    )

    class Model:
        def stream(self, messages):
            yield AIMessageChunk(
                content="RESEARCH_COMPLETE: 已保存正文",
                response_metadata={"finish_reason": "length"},
                usage_metadata={
                    "input_tokens": 100,
                    "output_tokens": 10,
                    "total_tokens": 110,
                },
            )

    original = safety.finish_request

    def finished(*a, **kw):
        original(*a, **kw)
        if stop == "cancel":
            turn.cancelled.set()
        if stop == "time":
            safety.update(started=time.time() - cfg.time_limit_seconds - 1)
        if stop == "calls":
            safety.update(model_calls=cfg.model_call_limit)

    safety.finish_request = finished
    token = active_turn.set(turn)
    try:
        with pytest.raises(TurnCancelled if stop == "cancel" else SafetyStop):
            safety.invoke(Model(), [HumanMessage(content="q")])
    finally:
        active_turn.reset(token)
    assert "".join(deltas) == "已保存正文" and "已保存正文" in safety.answer_draft


def test_default_and_env_time_limit_are_30_minutes(monkeypatch, tmp_path):
    monkeypatch.delenv("RESEARCH_TIME_LIMIT_SECONDS", raising=False)
    monkeypatch.setenv("RESEARCH_AGENT_PROVIDER", "siliconflow")
    assert ResearchConfig.from_env(tmp_path / "missing.env").time_limit_seconds == 1800
    monkeypatch.setenv("RESEARCH_TIME_LIMIT_SECONDS", "2000")
    assert ResearchConfig.from_env(tmp_path / "missing.env").time_limit_seconds == 1800
    monkeypatch.setenv("RESEARCH_TIME_LIMIT_SECONDS", "1000")
    assert ResearchConfig.from_env(tmp_path / "missing.env").time_limit_seconds == 1000
    cfg, store, task, safety = setup(tmp_path)
    safety.update(started=time.time() - 1000)
    safety.check()
    assert safety.summary()["time_limit_seconds"] == 1800
    safety.update(started=time.time() - 1801)
    with pytest.raises(SafetyStop, match="time_limit"):
        safety.check()


@pytest.mark.parametrize("budget_stop", [False, True])
def test_chat_long_answer_is_saved_and_sources_still_audited(tmp_path, budget_stop):
    models = []

    class Model:
        def __init__(self):
            self.calls = 0

        def bind_tools(self, tools):
            return self

        def bind(self, **kw):
            return self

        def stream(self, messages):
            self.calls += 1
            if self.calls == 1:
                yield AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "index": 0,
                            "id": "read",
                            "name": "search",
                            "args": json.dumps({"query": "内因果"}),
                        }
                    ],
                    response_metadata={"finish_reason": "tool_calls"},
                )
            elif self.calls == 2:
                yield AIMessageChunk(
                    content="RESEARCH_COMPLETE: ## 国外\n已写正文。",
                    response_metadata={"finish_reason": "length"},
                )
            else:
                assert self.calls == 3
                yield AIMessageChunk(
                    content="\n\n## 国内\n后半正文（"
                    + CHUNK_ID
                    + "）。\nSOURCES: "
                    + CHUNK_ID,
                    response_metadata={"finish_reason": "stop"},
                )

    def factory(cfg, rag, store):
        model = Model()
        models.append(model)
        return ResearchAgent(cfg, rag, store, model=model)

    cfg = replace(config(tmp_path), model_call_limit=2 if budget_stop else 100)
    service = ResearchService(cfg, rag=WorkspaceRAG(), agent_factory=factory)
    chat = ChatWorkspace(service)
    cid = service.create_conversation()
    key = chat.start(
        cid,
        TurnInput(
            question="长综述", model=cfg.agent_model, request_id="long-answer-request"
        ),
    )
    events = [
        json.loads(e[6:])
        for e in chat._events(cid, key["task_id"])
        if e.startswith("data: ")
    ]
    task = service.get_task(key["task_id"])
    saved = chat.conversation(cid)["messages"][-1]["text"]
    assert "已写正文" in saved
    if budget_stop:
        assert (
            task["end_reason"] == "model_call_limit"
            and task["status"] == "budget_exhausted"
        )
        assert models[0].calls == 2
    else:
        assert task["status"] == "completed" and "后半正文（《题名未记录》）。" in saved
        assert (
            CHUNK_ID in task["result"]
        )  # Stored output retains the exact source locator.
        assert "正在接着生成回答…" in [
            e.get("text") for e in events if e["type"] == "progress"
        ]
        assert (
            len(task["references"]) == 1
            and task["references"][0]["chunk_id"] == CHUNK_ID
        )
        assert models[0].calls == 3
    assert task["safety"]["time_limit_seconds"] == 1800
    assert "时间 1" in format_work_log(
        task
    )  # remaining seconds are based on 1800, not 900
