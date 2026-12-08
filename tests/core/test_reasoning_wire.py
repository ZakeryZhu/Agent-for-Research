import json
import httpx
import pytest
from langchain_core.messages import (
    HumanMessage,
    ToolMessage,
    messages_to_dict,
    messages_from_dict,
)
from thesis_research.chat_model import ChatOpenAI
from thesis_research.model_protocol import chat_options
from thesis_research.streaming import text_blocks


@pytest.mark.parametrize("stream", [False, True])
def test_vendor_reasoning_survives_tool_and_history_roundtrip_without_answer_leak(
    stream,
):
    requests = []

    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        assert (
            body["thinking"] == {"type": "enabled"}
            and body["reasoning_effort"] == "low"
        )
        if len(requests) == 2:
            assert body["messages"][-2]["reasoning_content"] == "private reasoning"
            assert body["messages"][-1]["tool_call_id"] == "call_probe"
        msg = {
            "role": "assistant",
            "content": "answer" if len(requests) == 2 else None,
            "reasoning_content": "private reasoning",
        }
        finish = "stop" if len(requests) == 2 else "tool_calls"
        if len(requests) == 1:
            msg["tool_calls"] = [
                {
                    "id": "call_probe",
                    "type": "function",
                    "function": {"name": "probe", "arguments": "{}"},
                }
            ]
        if not stream:
            return httpx.Response(
                200,
                json={
                    "id": "chat-test",
                    "object": "chat.completion",
                    "created": 1,
                    "model": "vendor-model",
                    "choices": [{"index": 0, "message": msg, "finish_reason": finish}],
                },
            )
        delta = dict(msg)
        delta.pop("reasoning_content")
        delta["tool_calls"] = [{"index": 0, **c} for c in delta.get("tool_calls", [])]
        chunks = [
            {"role": "assistant", "reasoning_content": "private "},
            {"reasoning_content": "reasoning"},
            delta,
            {},
        ]
        data = []
        for i, d in enumerate(chunks):
            data.append(
                "data: "
                + json.dumps(
                    {
                        "id": "chat-test",
                        "object": "chat.completion.chunk",
                        "created": 1,
                        "model": "vendor-model",
                        "choices": [
                            {
                                "index": 0,
                                "delta": d,
                                "finish_reason": finish if i == 3 else None,
                            }
                        ],
                    }
                )
                + "\n\n"
            )
        return httpx.Response(
            200,
            text="".join(data) + "data: [DONE]\n\n",
            headers={"Content-Type": "text/event-stream"},
        )

    model = ChatOpenAI(
        model="vendor-model",
        api_key="fixture",
        base_url="https://vendor.invalid/v1",
        streaming=stream,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        max_retries=0,
        **chat_options(
            "deepseek", reasoning_options={"choice": "low", "wire": "thinking"}
        ),
    )
    messages = [HumanMessage(content="Use probe")]
    first = model.invoke(messages)
    assert first.additional_kwargs["reasoning_content"] == "private reasoning"
    assert not text_blocks(first.content)
    messages += messages_from_dict(messages_to_dict([first])) + [
        ToolMessage(content="ok", tool_call_id="call_probe")
    ]
    answer = model.invoke(messages)
    assert text_blocks(answer.content) == "answer"
    # Unknown/other model history must not inject another model's reasoning.
    other = model.model_copy(update={"model_name": "other-model"})
    assert (
        other._get_request_payload(messages)["messages"][-2]["reasoning_content"] == ""
    )
    assert "zra_reasoning_origin" not in json.dumps(requests)


def test_responses_effort_serializes_to_nested_reasoning_and_keeps_stateless_input():
    model = ChatOpenAI(
        model="future",
        api_key="fixture",
        base_url="https://api.openai.com/v1",
        **chat_options(
            "openai_compatible",
            api_protocol="responses",
            reasoning_options={"choice": "high", "wire": "effort"},
        ),
    )
    body = model._get_request_payload([HumanMessage(content="hello")])
    assert body["reasoning"] == {"effort": "high"} and body["store"] is False
    assert "reasoning_effort" not in body and not body.get("previous_response_id")
