"""Actual installed SDK, offline HTTP: cumulative and terminal usage contracts."""

import json
import threading
from types import SimpleNamespace
import httpx
import pytest
from langchain_core.messages import HumanMessage, AIMessage, AIMessageChunk
from langchain_openai import ChatOpenAI
from thesis_research.streaming import active_turn
from test_execution_retrieval import setup


def http_reply(request, requests, *, mode="cumulative", missing=False, enormous=False):
    body = json.loads(request.content)
    requests.append(body)
    base = dict(
        id="offline", object="chat.completion.chunk", created=0, model=body["model"]
    )

    def usage(n):
        return dict(
            prompt_tokens=7663308 if enormous else 1000,
            completion_tokens=2350568 if enormous else n,
            total_tokens=10020702 if enormous else 1000 + n,
            prompt_tokens_details={"cached_tokens": 800},
        )

    if body.get("stream"):
        chunks = []
        for n, text in enumerate(["RESEARCH_COMPLETE: ", "a", "b"], 1):
            c = dict(
                base,
                choices=[
                    dict(
                        index=0,
                        delta={"content": text},
                        finish_reason="stop" if n == 3 else None,
                    )
                ],
            )
            if not missing and (
                mode == "cumulative" or (mode == "last_content" and n == 3)
            ):
                c["usage"] = usage(n)
            chunks.append(c)
        if not missing and mode in {"terminal", "duplicate_final"}:
            tail = dict(base, choices=[], usage=usage(3))
            chunks.append(tail)
            if mode == "duplicate_final":
                chunks.append(tail)
        return httpx.Response(
            200,
            text="".join("data: " + json.dumps(c) + "\n\n" for c in chunks)
            + "data: [DONE]\n\n",
            headers={"content-type": "text/event-stream"},
        )
    response = dict(
        base,
        object="chat.completion",
        choices=[
            dict(
                index=0,
                message=dict(role="assistant", content="result"),
                finish_reason="stop",
            )
        ],
    )
    if not missing:
        response["usage"] = usage(3)
    return httpx.Response(200, json=response)


@pytest.mark.parametrize(
    "model_name", ["zai-org/GLM-5.3-Flash", "deepseek-flash", "custom/model"]
)
@pytest.mark.parametrize(
    "kind",
    [
        "memory",
        "query_expansion",
        "paper_read",
        "explain",
        "post_answer_memory",
        "main",
        "final",
    ],
)
def test_every_nonpublic_role_disables_inherited_streaming(tmp_path, model_name, kind):
    cfg, store, task, safety = setup(tmp_path)
    requests = []
    with httpx.Client(
        transport=httpx.MockTransport(lambda r: http_reply(r, requests))
    ) as client:
        model = ChatOpenAI(
            model=model_name,
            api_key="offline",
            base_url="https://offline.invalid/v1",
            http_client=client,
            streaming=True,
            max_retries=0,
        )
        safety.invoke(model, [HumanMessage(content="offline")], kind=kind)
    assert len(requests) == 1 and requests[0]["stream"] is False
    row = store.get_task(task)
    assert (row["prompt_tokens"], row["completion_tokens"]) == (1000, 3)
    events = [e for e in store.events(task) if e["action"] == "模型调用"]
    assert len(events) == 1 and events[0]["details"]["prompt_cache"] == {
        "hit_tokens": 800,
        "miss_tokens": 200,
    }


@pytest.mark.parametrize(
    "mode", ["cumulative", "last_content", "terminal", "duplicate_final"]
)
@pytest.mark.parametrize("kind", ["main", "final"])
def test_public_stream_counts_one_request_total_preserving_cache(tmp_path, mode, kind):
    cfg, store, task, safety = setup(tmp_path)
    requests = []
    deltas = []
    token = active_turn.set(
        SimpleNamespace(
            task_id=task, cancelled=threading.Event(), on_delta=deltas.append
        )
    )
    try:
        with httpx.Client(
            transport=httpx.MockTransport(lambda r: http_reply(r, requests, mode=mode))
        ) as client:
            model = ChatOpenAI(
                model="any-model",
                api_key="offline",
                base_url="https://offline.invalid/v1",
                http_client=client,
                streaming=True,
                max_retries=0,
            )
            answer = safety.invoke(model, [HumanMessage(content="offline")], kind=kind)
    finally:
        active_turn.reset(token)
    assert requests[0]["stream"] is True and "".join(deltas) == "ab"
    assert (
        answer.usage_metadata["input_tokens"] == 1000
        and answer.usage_metadata["output_tokens"] == 3
    )
    row = store.get_task(task)
    assert (row["prompt_tokens"], row["completion_tokens"]) == (1000, 3)
    details = next(
        e["details"] for e in store.events(task) if e["action"] == "模型调用"
    )
    assert details["prompt_cache"] == {"hit_tokens": 800, "miss_tokens": 200}
    assert details["usage_reports"] == (
        3 if mode == "cumulative" else 2 if mode == "duplicate_final" else 1
    )


@pytest.mark.parametrize("streaming", [True, False])
@pytest.mark.parametrize("problem", ["missing", "enormous"])
def test_unknown_or_implausible_usage_reserves_budget_without_millions(
    tmp_path, streaming, problem
):
    cfg, store, task, safety = setup(tmp_path)
    requests = []
    token = (
        active_turn.set(
            SimpleNamespace(
                task_id=task, cancelled=threading.Event(), on_delta=lambda _: None
            )
        )
        if streaming
        else None
    )
    try:
        with httpx.Client(
            transport=httpx.MockTransport(
                lambda r: http_reply(
                    r,
                    requests,
                    missing=problem == "missing",
                    enormous=problem == "enormous",
                )
            )
        ) as client:
            model = ChatOpenAI(
                model="third-party-model",
                api_key="offline",
                base_url="https://offline.invalid/v1",
                http_client=client,
                streaming=True,
                max_retries=0,
            )
            answer = safety.invoke(model, [HumanMessage(content="offline")])
    finally:
        if token is not None:
            active_turn.reset(token)
    assert answer.usage_metadata is None
    assert store.get_task(task)["prompt_tokens"] == 0
    assert 0 < safety.state()["unknown_tokens"] < cfg.model_context_tokens
    safety.check()
    details = next(
        e["details"] for e in store.events(task) if e["action"] == "模型调用"
    )
    assert details["usage_status"] == (
        "missing" if problem == "missing" else "implausible"
    )


def test_metadata_only_provider_usage_and_invalid_types(tmp_path):
    cfg, store, task, safety = setup(tmp_path)

    class Model:
        def invoke(self, messages):
            return AIMessage(
                content="ok",
                response_metadata={
                    "token_usage": {
                        "prompt_tokens": 123,
                        "completion_tokens": 7,
                        "prompt_cache_hit_tokens": 100,
                    }
                },
            )

    safety.invoke(Model(), [HumanMessage(content="offline")], kind="memory")
    assert store.get_task(task)["prompt_tokens"] == 123
    from thesis_research.usage import request_usage

    for value in (-1, False, "123", 1.5, None):
        assert request_usage({"input_tokens": value, "output_tokens": 1}) == (
            None,
            "invalid",
        )


def test_stream_failure_counts_last_snapshot_once_per_attempt_and_closes(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        "thesis_research.safety.CONNECTION_RETRY_DELAYS", (0, 0, 0, 0, 0)
    )
    cfg, store, task, safety = setup(tmp_path)
    closed = []

    class Model:
        def bind(self, **kw):
            return self

        def stream(self, messages):
            try:
                yield AIMessageChunk(
                    content="",
                    usage_metadata={
                        "input_tokens": 1000,
                        "output_tokens": 1,
                        "total_tokens": 1001,
                    },
                )
                yield AIMessageChunk(
                    content="",
                    usage_metadata={
                        "input_tokens": 1000,
                        "output_tokens": 2,
                        "total_tokens": 1002,
                    },
                )
                raise ConnectionError("offline disconnection")
            finally:
                closed.append(True)

    token = active_turn.set(
        SimpleNamespace(
            task_id=task, cancelled=threading.Event(), on_delta=lambda _: None
        )
    )
    try:
        with pytest.raises(ConnectionError):
            safety.invoke(Model(), [HumanMessage(content="offline")])
    finally:
        active_turn.reset(token)
    assert closed == [True] * 6
    row = store.get_task(task)
    assert (row["prompt_tokens"], row["completion_tokens"]) == (6000, 12)
    assert len([e for e in store.events(task) if e["action"] == "模型调用"]) == 6


def test_valid_actual_total_is_statistics_not_a_task_stop(tmp_path):
    cfg, store, task, safety = setup(tmp_path)
    store.usage(task, prompt=995000)
    safety.finish_request("main", 10000, {"input_tokens": 8000, "output_tokens": 10}, 0)
    safety.check()
    assert safety.state()["tokens"] == 1_003_010
