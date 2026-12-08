"""Exercise real SDK requests through an offline transport, including tool SSE."""

from dataclasses import replace
import json
from types import SimpleNamespace

import httpx
import pytest
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI

from thesis_research.agent import ResearchAgent
from thesis_research.context_manager import ContextManager, LegacyContextManager
from thesis_research.library import LibraryRetrieval
from thesis_research.model_protocol import chat_options
from thesis_research.store import ResearchStore
from test_research import config, FakeRAG


class ProtocolRAG(FakeRAG):
    def lexical_search(self):
        return object()


def test_custom_clients_use_each_roles_url_key_and_generic_protocol(
    tmp_path, monkeypatch
):
    requests = []

    def reply(request):
        body = json.loads(request.content)
        requests.append((str(request.url), request.headers["authorization"], body))
        assert not {"thinking", "enable_thinking", "temperature"} & body.keys()
        assert request.url.path == "/v1/chat/completions"
        if body.get("stream"):
            assert body["tools"][0]["function"]["name"] == "lookup"
            assert body["max_completion_tokens"] == 37
            chunks = [
                {
                    "id": "offline",
                    "object": "chat.completion.chunk",
                    "created": 0,
                    "model": body["model"],
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "read-1",
                                        "type": "function",
                                        "function": {
                                            "name": "lookup",
                                            "arguments": '{"query":"example"}',
                                        },
                                    }
                                ],
                            },
                            "finish_reason": None,
                        }
                    ],
                },
                {
                    "id": "offline",
                    "object": "chat.completion.chunk",
                    "created": 0,
                    "model": body["model"],
                    "choices": [
                        {"index": 0, "delta": {}, "finish_reason": "tool_calls"}
                    ],
                },
            ]
            text = (
                "".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks)
                + "data: [DONE]\n\n"
            )
            return httpx.Response(
                200, text=text, headers={"content-type": "text/event-stream"}
            )
        return httpx.Response(
            200,
            json={
                "id": "offline",
                "object": "chat.completion",
                "created": 0,
                "model": body["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": '{"ok":true}'},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 5,
                    "total_tokens": 15,
                },
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(reply))

    def local_client(**kwargs):
        return ChatOpenAI(http_client=client, **kwargs)

    for module in ("agent", "context_manager", "library"):
        monkeypatch.setattr("thesis_research." + module + ".ChatOpenAI", local_client)
    cfg = replace(
        config(tmp_path),
        agent_provider="openai_compatible",
        agent_model="main-custom",
        agent_api_base="https://main.invalid/v1",
        agent_api_key="dummy-main",
        context_manager_enabled=True,
        context_manager_provider="openai_compatible",
        context_manager_model="memory-custom",
        context_manager_api_base="https://memory.invalid/v1",
        context_manager_api_key="dummy-memory",
        expansion_provider="openai_compatible",
        expansion_model="expansion-custom",
        expansion_api_base="https://expansion.invalid/v1",
        expansion_api_key="dummy-expansion",
    )
    store = ResearchStore(cfg.sqlite_path)
    rag = ProtocolRAG()
    main = ResearchAgent(cfg, rag, store).model
    tools = [
        {
            "type": "function",
            "function": {
                "name": "lookup",
                "description": "Read an example",
                "parameters": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
            },
        }
    ]
    history = [
        SystemMessage(content="Use supplied tools"),
        HumanMessage(content="example"),
    ]
    chunks = list(main.bind_tools(tools).bind(max_completion_tokens=37).stream(history))
    tool_call = chunks[0]
    for chunk in chunks[1:]:
        tool_call += chunk
    assert tool_call.tool_calls[0]["args"] == {"query": "example"}
    # Round-trip the streamed tool request and result through a real SDK request.
    main.bind(stream=False).invoke(
        history
        + [tool_call, ToolMessage(content="example text", tool_call_id="read-1")]
    )
    assert ContextManager(cfg, store, rag, retrieval=object()).model is None
    # Explicit offline compatibility exercise, never used by the plugin route.
    memory = LegacyContextManager(cfg, store, rag, retrieval=object()).model
    memory.invoke([HumanMessage(content="memory")])
    expansion = LibraryRetrieval(rag, SimpleNamespace(config=cfg)).model
    expansion.bind(max_completion_tokens=55).invoke([HumanMessage(content="expansion")])
    assert [(url, auth, body["model"]) for url, auth, body in requests] == [
        (
            "https://main.invalid/v1/chat/completions",
            "Bearer dummy-main",
            "main-custom",
        ),
        (
            "https://main.invalid/v1/chat/completions",
            "Bearer dummy-main",
            "main-custom",
        ),
        (
            "https://memory.invalid/v1/chat/completions",
            "Bearer dummy-memory",
            "memory-custom",
        ),
        (
            "https://expansion.invalid/v1/chat/completions",
            "Bearer dummy-expansion",
            "expansion-custom",
        ),
    ]
    assert requests[1][2]["messages"][-1]["tool_call_id"] == "read-1"
    assert requests[-1][2]["max_completion_tokens"] == 55
    client.close()


@pytest.mark.parametrize(
    "provider,field,value",
    [
        ("deepseek", "thinking", {"type": "disabled"}),
        ("siliconflow", "enable_thinking", False),
    ],
)
def test_existing_provider_parameters_remain_scoped(provider, field, value):
    opts = chat_options(provider, temperature=0.2)
    assert opts == {
        "temperature": 0.2,
        "extra_body": {field: value},
        "use_responses_api": False,
    }
    assert chat_options("openai_compatible", temperature=0.2) == {
        "use_responses_api": False
    }


def test_unconfigured_memory_or_expansion_never_borrows_another_connections_key(
    tmp_path,
):
    cfg = replace(
        config(tmp_path),
        context_manager_enabled=True,
        context_manager_provider="openai_compatible",
        context_manager_api_base="https://memory.invalid/v1",
        context_manager_api_key=None,
        expansion_provider="openai_compatible",
        expansion_model="custom",
        expansion_api_base="https://expansion.invalid/v1",
        expansion_api_key=None,
    )
    store = ResearchStore(cfg.sqlite_path)
    rag = ProtocolRAG()
    assert ContextManager(cfg, store, rag, retrieval=object()).model is None
    same_endpoint = replace(
        cfg,
        context_manager_provider=cfg.agent_provider,
        context_manager_api_base=cfg.agent_api_base,
    )
    assert ContextManager(same_endpoint, store, rag, retrieval=object()).model is None
    assert (
        LibraryRetrieval(
            rag,
            SimpleNamespace(config=replace(cfg, context_manager_api_key="memory-only")),
        ).model
        is None
    )


@pytest.mark.parametrize("provider", ["deepseek", "siliconflow", "openai_compatible"])
@pytest.mark.parametrize("kind", ["main", "final", "query_expansion", "compaction"])
@pytest.mark.parametrize("model_name", ["synthetic-model", "gpt-6-sol"])
def test_safety_sends_provider_output_limit_on_actual_sdk_wire(
    tmp_path, provider, kind, model_name
):
    from thesis_research.safety import TaskSafety

    calls = []

    def reply(request):
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        calls.append(body)
        return httpx.Response(
            200,
            json={
                "id": "offline",
                "object": "chat.completion",
                "created": 0,
                "model": body["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "RESEARCH_COMPLETE: OK",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 100,
                    "completion_tokens": 10,
                    "total_tokens": 110,
                },
            },
        )

    cfg = replace(
        config(tmp_path), agent_provider=provider, expansion_provider=provider
    )
    store = ResearchStore(cfg.sqlite_path)
    task = store.create_task("test", "AGENT", "test", cfg.agent_model)
    safety = TaskSafety(cfg, store, task)
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        model = ChatOpenAI(
            model=model_name,
            api_key="offline",
            base_url="https://offline.invalid/v1",
            http_client=client,
            max_retries=0,
            **chat_options(provider),
        )
        model = model.bind_tools(
            [
                {
                    "type": "function",
                    "function": {
                        "name": "lookup",
                        "parameters": {"type": "object", "properties": {}},
                    },
                }
            ]
        )
        if provider == "deepseek":
            model = model.bind(extra_body={"custom_probe": True})
        safety.invoke(
            model, [HumanMessage(content="bounded check")], kind=kind, output_limit=37
        )
    assert len(calls) == 1
    body = calls[0]
    if provider == "deepseek":
        assert body["max_tokens"] == 37 and "max_completion_tokens" not in body
        assert body["thinking"] == {"type": "disabled"} and body["custom_probe"] is True
    else:
        assert body["max_completion_tokens"] == 37 and "max_tokens" not in body
        if provider == "siliconflow":
            assert body["enable_thinking"] is False
        else:
            assert "thinking" not in body and "enable_thinking" not in body
