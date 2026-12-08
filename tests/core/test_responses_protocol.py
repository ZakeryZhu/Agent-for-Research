"""Use the real SDK and harness against deterministic Responses HTTP/SSE."""

import json
import threading
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from langchain_core.messages import (
    HumanMessage,
    SystemMessage,
    ToolMessage,
    messages_from_dict,
    messages_to_dict,
)
from langchain_openai import ChatOpenAI
from thesis_research.agent import ResearchAgent
from thesis_research.model_protocol import (
    chat_options,
    config_options,
    resolve_protocol,
)
from thesis_research.model_capacity import TokenEstimator
from thesis_research.safety import TaskSafety
from thesis_research.store import ResearchStore
from thesis_research.streaming import active_turn
from test_research import config, FakeRAG

TOOL = {
    "type": "function",
    "function": {
        "name": "lookup",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
}


def response(
    *,
    tool=False,
    text="RESEARCH_COMPLETE: 已完成。",
    status="completed",
    arguments='{"query":"example"}',
):
    output = [
        {
            "id": "rs_1",
            "type": "reasoning",
            "summary": [],
            "encrypted_content": "synthetic-encrypted",
        }
    ]
    output += (
        [
            {
                "id": "fc_1",
                "type": "function_call",
                "call_id": "call_1",
                "name": "lookup",
                "arguments": arguments,
                "status": "completed",
            }
        ]
        if tool
        else [
            {
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": text, "annotations": []}],
            }
        ]
    )
    return {
        "id": "resp_1",
        "object": "response",
        "created_at": 1,
        "model": "unknown-reasoning-model",
        "parallel_tool_calls": True,
        "tool_choice": "auto",
        "tools": [],
        "status": status,
        "output": output,
        "error": None,
        "incomplete_details": {"reason": "max_output_tokens"}
        if status == "incomplete"
        else None,
        "usage": {
            "input_tokens": 1000,
            "output_tokens": 20,
            "total_tokens": 1020,
            "input_tokens_details": {"cached_tokens": 800, "cache_write_tokens": 0},
            "output_tokens_details": {"reasoning_tokens": 5},
        },
    }


def sse(result, *, terminal=True):
    events = [
        {
            "type": "response.created",
            "response": {**result, "status": "in_progress", "output": []},
        }
    ]
    for index, item in enumerate(result["output"]):
        initial = {**item}
        if item["type"] == "function_call":
            initial["arguments"] = ""
        if item["type"] == "message":
            initial["content"] = []
        events.append(
            {
                "type": "response.output_item.added",
                "output_index": index,
                "item": initial,
            }
        )
        if item["type"] == "function_call":
            events.append(
                {
                    "type": "response.function_call_arguments.delta",
                    "item_id": item["id"],
                    "output_index": index,
                    "delta": item["arguments"],
                }
            )
        if item["type"] == "message":
            events.append(
                {
                    "type": "response.output_text.delta",
                    "item_id": item["id"],
                    "output_index": index,
                    "content_index": 0,
                    "delta": item["content"][0]["text"],
                }
            )
            events.append(
                {
                    "type": "response.output_text.done",
                    "item_id": item["id"],
                    "output_index": index,
                    "content_index": 0,
                    "text": item["content"][0]["text"],
                }
            )
        events.append(
            {"type": "response.output_item.done", "output_index": index, "item": item}
        )
    if terminal:
        events.append({"type": "response." + result["status"], "response": result})
    return httpx.Response(
        200,
        text="".join("data: " + json.dumps(e) + "\n\n" for e in events),
        headers={"content-type": "text/event-stream"},
    )


@pytest.mark.parametrize(
    "cache_policy", [None, {"wire": "prompt_cache_options", "value": "12h"}]
)
@pytest.mark.parametrize(
    "base,explicit",
    [("https://api.openai.com/v1", None), ("https://gateway.invalid/v1", "responses")],
)
def test_tools_stream_followup_and_compaction_use_actual_responses_wire(
    tmp_path, monkeypatch, base, explicit, cache_policy
):
    requests, deltas = [], []
    cfg = replace(
        config(tmp_path),
        agent_provider="openai_compatible",
        agent_model="unknown-reasoning-model",
        agent_api_base=base,
        agent_api_protocol=explicit,
        agent_cache_options=cache_policy,
    )
    store = ResearchStore(cfg.sqlite_path)
    task = store.create_task("test", "AGENT", "test", cfg.agent_model)
    safety = TaskSafety(cfg, store, task)

    def transport(request):
        body = json.loads(request.content)
        requests.append(body)
        assert request.url.path == "/v1/responses"
        result = response(tool=len(requests) == 1)
        return sse(result) if body.get("stream") else httpx.Response(200, json=result)

    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        monkeypatch.setattr(
            "thesis_research.agent.ChatOpenAI",
            lambda **kw: ChatOpenAI(http_client=client, **kw),
        )
        model = ResearchAgent(cfg, FakeRAG(), store).model.bind_tools([TOOL])
        history = [
            SystemMessage(content="Stable instructions"),
            HumanMessage(content="Read example"),
        ]
        token = active_turn.set(
            SimpleNamespace(
                task_id=task, cancelled=threading.Event(), on_delta=deltas.append
            )
        )
        try:
            call = safety.invoke(model, history, kind="main", output_limit=100)
            assert call.tool_calls == [
                {
                    "name": "lookup",
                    "args": {"query": "example"},
                    "id": "call_1",
                    "type": "tool_call",
                }
            ]
            assert (
                call.response_metadata["finish_reason"] == "tool_calls" and deltas == []
            )
            # Checkpoint round-trip preserves opaque reasoning and exact call IDs.
            restored = messages_from_dict(messages_to_dict([call]))[0]
            history += [
                restored,
                ToolMessage(content="The verified example.", tool_call_id="call_1"),
            ]
            answer = safety.invoke(model, history, kind="main", output_limit=100)
            assert "".join(deltas) == "已完成。"
        finally:
            active_turn.reset(token)
        history += [answer, HumanMessage(content="Continue with that example")]
        safety.invoke(model, history, kind="main", output_limit=100)
        safety.invoke(
            model,
            [HumanMessage(content="Compact only")],
            kind="compaction",
            output_limit=100,
        )
    assert all(
        r["store"] is False and "previous_response_id" not in r for r in requests
    )
    if cache_policy:
        assert all(
            r["prompt_cache_options"] == {"mode": "implicit", "ttl": "12h"}
            for r in requests
        )
    else:
        assert all(
            "prompt_cache_options" not in r and "prompt_cache_retention" not in r
            for r in requests
        )
    assert all(
        r["max_output_tokens"] == 100 and "max_completion_tokens" not in r
        for r in requests
    )
    assert all(
        not {"thinking", "enable_thinking", "reasoning_effort", "temperature"}
        & r.keys()
        for r in requests
    )
    assert requests[0]["tools"][0]["name"] == "lookup"
    assert requests[1]["input"][:2] == requests[0]["input"]
    assert requests[2]["input"][: len(requests[1]["input"])] == requests[1]["input"]
    assert (
        next(i for i in requests[1]["input"] if i.get("type") == "reasoning")[
            "encrypted_content"
        ]
        == "synthetic-encrypted"
    )
    assert (
        len([i for i in requests[1]["input"] if i.get("type") == "function_call"]) == 1
    )
    assert requests[1]["input"][-1] == {
        "type": "function_call_output",
        "output": "The verified example.",
        "call_id": "call_1",
    }
    assert requests[-1]["stream"] is False
    row = store.get_task(task)
    assert (row["prompt_tokens"], row["completion_tokens"]) == (4000, 80)
    events = [e["details"] for e in store.events(task) if e["action"] == "模型调用"]
    assert len(events) == 4 and all(
        e["prompt_cache"]["hit_tokens"] == 800 for e in events
    )
    assert events[-1]["kind"] == "compaction"
    assert all(e["requested_cache_policy"] == cache_policy for e in events)


@pytest.mark.parametrize("problem", ["missing_terminal", "bad_json", "truncated"])
def test_incomplete_responses_never_execute_partial_tools(tmp_path, problem):
    cfg = replace(
        config(tmp_path),
        agent_provider="openai_compatible",
        agent_api_protocol="responses",
    )
    store = ResearchStore(cfg.sqlite_path)
    task = store.create_task("test", "AGENT", "test", cfg.agent_model)
    safety = TaskSafety(cfg, store, task)

    def transport(_):
        return sse(
            response(
                tool=True,
                status="incomplete" if problem == "truncated" else "completed",
                arguments='{"query":'
                if problem == "bad_json"
                else '{"query":"example"}',
            ),
            terminal=problem != "missing_terminal",
        )

    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        model = ChatOpenAI(
            model="unknown",
            api_key="offline",
            http_client=client,
            max_retries=0,
            **chat_options(cfg.agent_provider, **config_options(cfg)),
        ).bind_tools([TOOL])
        token = active_turn.set(
            SimpleNamespace(
                task_id=task, cancelled=threading.Event(), on_delta=lambda _: None
            )
        )
        try:
            if problem == "truncated":
                answer = safety._invoke_once(
                    model, [HumanMessage(content="test")], kind="main", output_limit=100
                )
                assert answer.response_metadata["finish_reason"] == "length"
            else:
                with pytest.raises(ValueError):
                    safety._invoke_once(
                        model,
                        [HumanMessage(content="test")],
                        kind="main",
                        output_limit=100,
                    )
        finally:
            active_turn.reset(token)


def test_calibration_and_defaults_are_protocol_specific(tmp_path):
    cfg = config(tmp_path)
    assert (
        TokenEstimator(cfg).identity
        != TokenEstimator(replace(cfg, agent_api_protocol="responses")).identity
    )
    assert (
        resolve_protocol("openai_compatible", "https://api.openai.com/v1")
        == "responses"
    )
    assert (
        resolve_protocol("openai_compatible", "https://api.openai.com.evil.invalid/v1")
        == "chat_completions"
    )
    assert (
        resolve_protocol(
            "openai_compatible", "https://api.openai.com/v1", "chat_completions"
        )
        == "chat_completions"
    )


def test_switch_to_legacy_chat_preserves_tool_pair_without_responses_blocks():
    from langchain_openai.chat_models.base import (
        _construct_lc_result_from_responses_api,
    )
    from openai.types.responses import Response

    call = (
        _construct_lc_result_from_responses_api(
            Response.model_validate(response(tool=True))
        )
        .generations[0]
        .message
    )
    requests = []

    def transport(request):
        requests.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "id": "chat_1",
                "object": "chat.completion",
                "created": 1,
                "model": "legacy",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "OK"},
                    }
                ],
            },
        )

    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        model = ChatOpenAI(
            model="legacy",
            api_key="offline",
            http_client=client,
            use_responses_api=False,
        )
        model.invoke(
            [
                HumanMessage(content="Read"),
                call,
                ToolMessage(content="Example", tool_call_id="call_1"),
            ]
        )
    message = requests[0]["messages"][1]
    assert (
        len(message["tool_calls"]) == 1 and message["tool_calls"][0]["id"] == "call_1"
    )
    assert "synthetic-encrypted" not in json.dumps(requests)


def test_responses_summary_blocks_are_parsed_without_reasoning(tmp_path):
    from test_append_conversation_context import (
        config as small,
        Safety,
        seed,
        task,
        session,
    )

    cfg = small(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    seed(store, chat, "Question", "Answer")
    safety = Safety(
        cfg,
        response=[
            {
                "type": "reasoning",
                "summary": [{"type": "summary_text", "text": "private"}],
            },
            {
                "type": "text",
                "text": json.dumps(
                    [{"question": "Question", "answer": "Answer", "references": []}]
                ),
            },
        ],
    )
    ctx = session(cfg, store, chat, task(store, chat), safety=safety)
    summaries = ctx._summarize(ctx.turns)
    assert summaries[0]["summary"]["answer"] == "Answer"
