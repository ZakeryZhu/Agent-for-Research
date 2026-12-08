"""Independent recovery regressions; all HTTP is intercepted locally."""

import json
import threading
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI

from thesis_research.model_protocol import chat_options, config_options
from thesis_research.safety import TaskSafety
from thesis_research.store import ResearchStore
from thesis_research.streaming import IncompleteToolStream, active_turn
from test_execution_retrieval import setup
from test_research import config
from test_responses_protocol import response


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_document_chunks",
            "parameters": {
                "type": "object",
                "properties": {
                    "document_id": {"type": "string"},
                    "purpose": {"type": "string"},
                },
                "required": ["document_id"],
                "additionalProperties": False,
            },
        },
    }
]


def call_item(number, *, name="get_document_chunks", arguments=None):
    return {
        "id": f"fc_{number}",
        "type": "function_call",
        "call_id": f"call_{number}",
        "name": name,
        "arguments": arguments
        or json.dumps(
            {"document_id": f"doc_{number}", "purpose": "核对这一篇的研究方法。"},
            ensure_ascii=False,
        ),
        "status": "completed",
    }


def response_stream(result, done_only=None):
    """Match the observed protocol: added empty, no delta, then full done."""
    events = [
        {
            "type": "response.created",
            "response": {**result, "status": "in_progress", "output": []},
        }
    ]
    for index, item in enumerate(result["output"]):
        events.append(
            {
                "type": "response.output_item.added",
                "output_index": index,
                "item": {**item, "arguments": ""},
            }
        )
        if item["name"] != done_only:
            events.append(
                {
                    "type": "response.function_call_arguments.delta",
                    "item_id": item["id"],
                    "output_index": index,
                    "delta": item["arguments"],
                }
            )
        events.append(
            {
                "type": "response.function_call_arguments.done",
                "item_id": item["id"],
                "output_index": index,
                "arguments": item["arguments"],
            }
        )
        events.append(
            {"type": "response.output_item.done", "output_index": index, "item": item}
        )
    events.append({"type": "response." + result["status"], "response": result})
    return httpx.Response(
        200,
        text="".join("data: " + json.dumps(e) + "\n\n" for e in events),
        headers={"content-type": "text/event-stream"},
    )


@pytest.mark.parametrize("terminal_status", ["completed", "incomplete"])
@pytest.mark.parametrize("bad_count", [1, 2, 3])
def test_done_only_parallel_discards_entire_batch_preserves_native_multi_call(
    tmp_path, terminal_status, bad_count
):
    cfg = replace(
        config(tmp_path),
        agent_provider="openai_compatible",
        agent_api_protocol="responses",
    )
    store = ResearchStore(cfg.sqlite_path)
    task = store.create_task("test", "AGENT", "test", cfg.agent_model)
    safety = TaskSafety(cfg, store, task)
    requests, public = [], []
    base = [
        SystemMessage(content="Keep original research instructions."),
        HumanMessage(content="Earlier question"),
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "get_document_chunks",
                    "args": {"document_id": "doc_previous"},
                    "id": "previous",
                }
            ],
        ),
        ToolMessage(
            content="ALREADY_COMPLETED_READING_RESULT", tool_call_id="previous"
        ),
        HumanMessage(content="Compare these two papers."),
    ]

    def transport(request):
        body = json.loads(request.content)
        requests.append(body)
        bad = len(requests) <= bad_count
        result = response(status=terminal_status if bad else "completed")
        # The first call in the failed response is fully valid. It must still
        # never escape to the executor when its sibling is malformed.
        result["output"] = (
            [
                call_item("a"),
                call_item(
                    "bad",
                    name="parallel",
                    arguments='{"tool_uses":[{"recipient_name":"functions.get_document_chunks","parameters":{"purpose":"核对方法。"'
                    + (" \r\t" * 1500),
                ),
            ]
            if bad
            else [call_item("a"), call_item("b")]
        )
        return response_stream(result, done_only="parallel")

    token = active_turn.set(
        SimpleNamespace(
            task_id=task, cancelled=threading.Event(), on_delta=public.append
        )
    )
    try:
        with httpx.Client(transport=httpx.MockTransport(transport)) as client:
            model = ChatOpenAI(
                model="offline-model",
                api_key="offline",
                http_client=client,
                max_retries=0,
                **chat_options(cfg.agent_provider, **config_options(cfg)),
            ).bind_tools(TOOLS)
            if bad_count == 3:
                with pytest.raises((IncompleteToolStream, ValueError)):
                    safety.invoke(model, base, output_limit=100)
            else:
                answer = safety.invoke(model, base, output_limit=100)
                assert [call["args"]["document_id"] for call in answer.tool_calls] == [
                    "doc_a",
                    "doc_b",
                ]
    finally:
        active_turn.reset(token)
    assert len(requests) == min(bad_count + 1, 3)
    initial = requests[0]["input"]
    assert all(body["input"][: len(initial)] == initial for body in requests)
    assert all(
        "ALREADY_COMPLETED_READING_RESULT" in json.dumps(body["input"])
        for body in requests
    )
    assert all(body.get("parallel_tool_calls") is not False for body in requests)
    assert all(body["tools"] == requests[0]["tools"] for body in requests)
    assert not public and store.get_task(task)["tool_calls"] == 0
    assert len([e for e in store.events(task) if e["action"] == "重试模型决策"]) == min(
        bad_count, 2
    )


@pytest.mark.parametrize("wire_kind", ["responses_content", "chat_additional_kwargs"])
def test_nonstream_partial_parser_repair_cannot_make_malformed_wire_executable(
    tmp_path, wire_kind
):
    _, store, task, safety = setup(tmp_path)
    requests = []

    class Model:
        def bind(self, **kwargs):
            return self

        def invoke(self, messages):
            requests.append(messages)
            if len(requests) == 1:
                raw = '{"document_id":"doc_bad","purpose":"核对方法。"'
                parsed = {
                    "name": "get_document_chunks",
                    "id": "bad",
                    "args": {"document_id": "doc_bad", "purpose": "核对方法。"},
                }
                if wire_kind == "responses_content":
                    return AIMessage(
                        content=[
                            {
                                "type": "function_call",
                                "name": "get_document_chunks",
                                "call_id": "bad",
                                "arguments": raw,
                            }
                        ],
                        tool_calls=[parsed],
                        response_metadata={"finish_reason": "tool_calls"},
                    )
                return AIMessage(
                    content="",
                    tool_calls=[parsed],
                    response_metadata={"finish_reason": "tool_calls"},
                    additional_kwargs={
                        "tool_calls": [
                            {
                                "id": "bad",
                                "type": "function",
                                "function": {
                                    "name": "get_document_chunks",
                                    "arguments": raw,
                                },
                            }
                        ]
                    },
                )
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "get_document_chunks",
                        "id": "valid",
                        "args": {"document_id": "doc_good"},
                    }
                ],
                response_metadata={"finish_reason": "tool_calls"},
            )

    answer = safety.invoke(Model(), [HumanMessage(content="Read the document")])
    assert answer.tool_calls[0]["id"] == "valid"
    assert len(requests) == 2 and store.get_task(task)["tool_calls"] == 0
    assert not any("doc_bad" in str(messages) for messages in requests)


def test_different_malformed_shapes_share_one_retry_budget(tmp_path):
    _, store, task, safety = setup(tmp_path)
    calls = []

    class Model:
        def bind(self, **kwargs):
            return self

        def invoke(self, messages):
            calls.append(messages)
            if len(calls) == 1:
                return AIMessage(
                    content="", response_metadata={"finish_reason": "length"}
                )
            if len(calls) == 2:
                return AIMessage(
                    content="",
                    invalid_tool_calls=[
                        {
                            "name": "get_document_chunks",
                            "id": "bad",
                            "args": "{",
                            "error": "invalid JSON",
                        }
                    ],
                    response_metadata={"finish_reason": "tool_calls"},
                )
            return AIMessage(content="", response_metadata={"finish_reason": "length"})

    with pytest.raises(ValueError):
        safety.invoke(Model(), [HumanMessage(content="Read the document")])
    assert len(calls) == 3
    retries = [e for e in store.events(task) if e["action"] == "重试模型决策"]
    assert len(retries) == 2 and [e["details"]["attempt"] for e in retries] == [1, 2]


def test_metadata_free_valid_nonstream_call_remains_compatible(tmp_path):
    _, store, task, safety = setup(tmp_path)

    class Model:
        def bind(self, **kwargs):
            return self

        def invoke(self, messages):
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "get_document_chunks",
                        "id": "valid",
                        "args": {"document_id": "doc_good"},
                    }
                ],
            )

    answer = safety.invoke(Model(), [HumanMessage(content="Read the document")])
    assert answer.tool_calls[0]["args"] == {"document_id": "doc_good"}
    assert safety.state()["model_calls"] == 1


@pytest.mark.parametrize("bad_count", [1, 3])
def test_completed_prior_read_is_not_reexecuted_or_lost_during_retry(
    tmp_path, bad_count
):
    from thesis_research.agent import ResearchAgent
    from test_research import FakeRAG, CHUNK_ID

    cfg, store, task, _ = setup(tmp_path)
    invocations = []

    class RAG(FakeRAG):
        def search(self, query, top_k=5, document_id=None):
            invocations.append(query)
            return super().search(query, top_k, document_id)

    class Model:
        def __init__(self):
            self.inputs = []

        def bind_tools(self, *args, **kwargs):
            return self

        def bind(self, **kwargs):
            return self

        def invoke(self, messages):
            self.inputs.append(list(messages))
            n = len(self.inputs)
            if n == 1:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "search",
                            "id": "already_completed",
                            "args": {"query": "内因果"},
                        }
                    ],
                )
            if n <= bad_count + 1:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "search",
                            "id": "must_not_execute",
                            "args": {"query": "必须跳过"},
                        }
                    ],
                    invalid_tool_calls=[
                        {
                            "name": "get_document_chunks",
                            "id": "bad",
                            "args": "{",
                            "error": "invalid JSON",
                        }
                    ],
                    response_metadata={"finish_reason": "tool_calls"},
                )
            return AIMessage(
                content=f"RESEARCH_COMPLETE: 作者讨论了内因果。\nSOURCES: {CHUNK_ID}"
            )

    model = Model()
    if bad_count == 3:
        with pytest.raises(IncompleteToolStream):
            ResearchAgent(cfg, RAG(), store, model=model).run(task, "作者讨论了什么？")
    else:
        outcome = ResearchAgent(cfg, RAG(), store, model=model).run(
            task, "作者讨论了什么？"
        )
        assert outcome["status"] == "completed"
    assert invocations == ["内因果"]
    assert store.get_task(task)["tool_calls"] == 1
    assert len(model.inputs) == (bad_count + 2 if bad_count < 3 else 4)
    for messages in model.inputs[1:]:
        previous = [
            m
            for m in messages
            if isinstance(m, ToolMessage) and m.tool_call_id == "already_completed"
        ]
        assert len(previous) == 1 and "作者讨论了内因果" in previous[0].content
    with store.connect() as connection:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM task_tool_results WHERE task_id=?", (task,)
            ).fetchone()[0]
            == 1
        )
