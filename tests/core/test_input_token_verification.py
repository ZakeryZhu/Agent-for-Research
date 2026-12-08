import json
import httpx
from langchain_core.messages import HumanMessage, SystemMessage
from thesis_research.chat_model import ChatOpenAI
from thesis_research.input_tokens import InputTokenCounter
from thesis_research.store import ResearchStore
from test_append_conversation_context import config, seed, task, session


def model(handler, base="https://api.openai.com/v1"):
    return ChatOpenAI(
        model="future-model",
        api_key="fixture",
        base_url=base,
        use_responses_api=True,
        store=False,
        max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )


def test_exact_count_uses_actual_tools_messages_reasoning_and_is_memoized():
    requests = []

    def handler(r):
        requests.append((str(r.url), json.loads(r.content)))
        return httpx.Response(
            200, json={"input_tokens": 333, "object": "response.input_tokens"}
        )

    m = model(handler).bind_tools(
        [
            {
                "type": "function",
                "function": {
                    "name": "check",
                    "description": "check",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ],
        reasoning={"effort": "high"},
    )
    messages = [SystemMessage(content="fixed"), HumanMessage(content="你好")]
    counter = InputTokenCounter()
    count, info = counter.count(m, messages)
    assert count == 333 and not info["reused"]
    assert requests[0][0] == "https://api.openai.com/v1/responses/input_tokens"
    wire = m.bound._get_request_payload(messages, **m.kwargs)
    assert (
        requests[0][1]["input"] == wire["input"]
        and requests[0][1]["tools"] == wire["tools"]
    )
    assert requests[0][1]["reasoning"] == {"effort": "high"}
    assert "max_output_tokens" not in requests[0][1] and "store" not in requests[0][1]
    assert counter.count(m, messages)[1]["reused"] and len(requests) == 1


def test_no_speculative_endpoint_calls_and_failure_is_bounded():
    calls = []

    def failure(r):
        calls.append(r)
        return httpx.Response(404, json={"error": {"message": "secret"}})

    counter = InputTokenCounter()
    custom = model(failure, base="https://custom.invalid/v1")
    assert counter.count(custom, [HumanMessage(content="q")])[0] is None and not calls
    official = model(failure)
    for _ in range(3):
        assert counter.count(official, [HumanMessage(content="q")])[0] is None
    assert len(calls) == 1


def test_cold_byte_estimate_does_not_compact_when_provider_count_is_below_threshold(
    tmp_path,
):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    seed(store, chat, "历史问题" * 200, "完整答案" * 400)
    tid = task(store, chat)
    ctx = session(cfg, store, chat, tid)
    original = ctx.turns[0]["messages_json"]
    calls = []

    def handler(r):
        calls.append(r)
        return httpx.Response(
            200, json={"input_tokens": 2000, "object": "response.input_tokens"}
        )

    m = model(handler)
    prefix = [SystemMessage(content="fixed")]
    current = [HumanMessage(content="Current question")]
    assert (
        ctx._estimate([*prefix, *ctx.history_messages, *current], m)
        >= ctx.capacity.trigger_tokens
    )
    result = ctx.prepare(prefix, current, m)
    assert (
        len(calls) == 1
        and not ctx.safety.requests
        and not ctx.summaries
        and ctx.version == 0
    )
    assert (
        ctx.turns[0]["messages_json"] == original
        and result[1].content == "历史问题" * 200
    )
    event = store.events(tid)[-1]["details"]
    assert (
        event["P"] == 2000
        and event["estimated_before_count"] > event["T"]
        and event["pressure_source"] == "provider_count"
    )
    again = ctx.prepare(prefix, current, m)
    assert again == result and len(calls) == 1
