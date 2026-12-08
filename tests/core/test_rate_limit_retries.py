"""Real SDK HTTP 429 handling, offline transports and a deterministic clock."""

import json
import threading
from types import SimpleNamespace
from email.utils import formatdate

import httpx
import pytest
from langchain_core.messages import HumanMessage
from langchain_openai import ChatOpenAI
from openai import RateLimitError

from test_connection_retries import clock as clock  # Re-export the pytest fixture.
from test_model_capacity_budget import setup
from test_long_answers import response
from thesis_research import safety as module
from thesis_research.model_retries import (
    rate_limit_diagnostics,
    retry_after_seconds,
    rate_limit_text,
)
from thesis_research.streaming import active_turn, TurnCancelled
from thesis_research.workspace import progress_text


def limited(
    request,
    code="rate_limit_reached",
    message="TPM limit reached: limit 100000, requested 140000.",
    headers=None,
):
    return httpx.Response(
        429,
        request=request,
        json={"error": {"code": code, "message": message}},
        headers=headers,
    )


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("protocol", ["chat_completions", "responses"])
def test_429_replays_only_identical_request_then_recovers(
    tmp_path, clock, streaming, protocol
):
    _, store, task, safety = setup(tmp_path, agent_api_protocol=protocol)
    calls, deltas, successes = [], [], []

    def transport(request):
        calls.append(json.loads(request.content))
        if len(calls) <= 2:
            return limited(
                request, headers={"retry-after": "2", "x-request-id": "test-request-42"}
            )
        if protocol == "responses":
            from test_responses_protocol import response as result, sse

            return sse(result()) if streaming else httpx.Response(200, json=result())
        return response(
            request,
            successes,
            [dict(text="RESEARCH_COMPLETE: 恢复成功。", finish="stop")],
        )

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
        with httpx.Client(transport=httpx.MockTransport(transport)) as client:
            options = (
                {"use_responses_api": True, "output_version": "responses/v1"}
                if protocol == "responses"
                else {}
            )
            model = ChatOpenAI(
                model="test",
                api_key="offline",
                base_url="https://offline.invalid/v1",
                http_client=client,
                max_retries=0,
                streaming=True,
                **options,
            )
            safety.invoke(model, [HumanMessage(content="question")])
    finally:
        if token is not None:
            active_turn.reset(token)
    assert len(calls) == 3 and calls[0] == calls[1] == calls[2]
    assert sum(clock.waits) == pytest.approx(4)
    assert safety.state()["model_calls"] == 3
    events = [e for e in store.events(task) if e["action"] == "模型限流等待"]
    assert len(events) == 2 and all(
        e["details"]["rate_limit_kind"] == "tokens" for e in events
    )
    assert "140000" in progress_text(events[0]) and "1/5" in progress_text(events[0])
    assert len([e for e in store.events(task) if e["action"] == "模型连接恢复"]) == 1
    if streaming:
        assert "".join(deltas) in {"恢复成功。", "已完成。"}


@pytest.mark.parametrize(
    "code,message,expected",
    [
        ("insufficient_quota", "Your quota is depleted.", "quota"),
        ("rate_limit_reached", "RPM limit exceeded.", "requests"),
        ("rate_limit_reached", "Too many concurrent requests.", "concurrency"),
        ("rate_limit_reached", "Too many requests.", "unknown"),
    ],
)
def test_exhaustion_or_quota_are_diagnosable(tmp_path, clock, code, message, expected):
    _, store, task, safety = setup(tmp_path)
    calls = []

    def transport(request):
        calls.append(request)
        return limited(request, code, message)

    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        model = ChatOpenAI(
            model="test", api_key="offline", http_client=client, max_retries=0
        )
        with pytest.raises(RateLimitError) as raised:
            safety.invoke(model, [HumanMessage(content="question")])
    d = rate_limit_diagnostics(raised.value)
    assert d["rate_limit_kind"] == expected and message in rate_limit_text(d)
    assert len(calls) == (1 if expected == "quota" else 6)
    stopped = [e for e in store.events(task) if e["action"] == "限流重试停止"]
    assert len(stopped) == 1 and ("HTTP 429" in progress_text(stopped[0]))


def test_stop_interrupts_rate_limit_wait_without_next_request(
    tmp_path, clock, monkeypatch
):
    _, _, task, safety = setup(tmp_path)
    cancelled = threading.Event()
    calls = []
    monkeypatch.setattr(module.time, "sleep", lambda _: cancelled.set())

    def transport(request):
        calls.append(request)
        return limited(request, headers={"retry-after": "60"})

    token = active_turn.set(
        SimpleNamespace(task_id=task, cancelled=cancelled, on_delta=lambda _: None)
    )
    try:
        with httpx.Client(transport=httpx.MockTransport(transport)) as client:
            model = ChatOpenAI(
                model="test", api_key="offline", http_client=client, max_retries=0
            )
            with pytest.raises(TurnCancelled):
                safety.invoke(model, [HumanMessage(content="question")])
    finally:
        active_turn.reset(token)
    assert len(calls) == 1


def test_retry_after_is_not_shortened_past_server_minimum_or_task_budget(
    tmp_path, clock
):
    _, store, task, safety = setup(tmp_path)

    def transport(request):
        return limited(request, headers={"retry-after": "3600"})

    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        model = ChatOpenAI(
            model="test", api_key="offline", http_client=client, max_retries=0
        )
        with pytest.raises(RateLimitError):
            safety.invoke(model, [HumanMessage(content="q")])
    assert not clock.waits and safety.state()["model_calls"] == 1
    assert any(
        e["details"].get("reason") == "task_time_remaining" for e in store.events(task)
    )


def test_retry_headers_and_redacted_provider_diagnostics():
    request = httpx.Request("POST", "https://offline.invalid/v1")
    error = RateLimitError(
        "failed",
        response=limited(
            request, headers={"retry-after": formatdate(1800000060, usegmt=True)}
        ),
        body={
            "error": {
                "code": "rate_limit_reached",
                "message": "TPM 1000; Bearer secret-key; api_key=do-not-log; https://private.invalid/?token=secret",
            }
        },
    )
    assert retry_after_seconds(error, now=1800000000) == 60
    safe = json.dumps(rate_limit_diagnostics(error))
    assert "TPM 1000" in safe and not any(
        s in safe for s in ["secret-key", "do-not-log", "private.invalid"]
    )


def test_full_chat_429_does_not_repeat_successful_search(tmp_path, monkeypatch):
    from test_chat_workspace import fixture_service, FixtureModel
    from thesis_research.workspace import ChatWorkspace, TurnInput

    monkeypatch.setattr(module, "RATE_LIMIT_RETRY_DELAYS", (0.01,) * 5)
    original = FixtureModel.stream
    calls = []

    def stream(model, messages):
        calls.append(messages)
        if len(calls) == 2:
            request = httpx.Request("POST", "https://offline.invalid")
            raise RateLimitError(
                "TPM exceeded",
                response=limited(request),
                body={"error": {"message": "TPM exceeded"}},
            )
        yield from original(model, messages)

    monkeypatch.setattr(FixtureModel, "stream", stream)
    service = fixture_service(tmp_path, delay=0)
    chat = ChatWorkspace(service)
    cid = service.create_conversation()
    task = chat.start(
        cid,
        TurnInput(
            question="先检索", model=service.config.agent_model, request_id="rate-test"
        ),
    )["task_id"]
    events = [
        json.loads(e[6:]) for e in chat._events(cid, task) if e.startswith("data: ")
    ]
    assert events[-1]["type"] == "completed"
    assert service.get_task(task)["tool_calls"] == 1
    assert calls[1] == calls[2] and len(calls) == 3
    assert any("HTTP 429" in e.get("text", "") for e in events)


@pytest.mark.parametrize("quota", [False, True])
def test_terminal_chat_preserves_specific_provider_reason(tmp_path, monkeypatch, quota):
    from test_chat_workspace import fixture_service, FixtureModel
    from thesis_research.workspace import ChatWorkspace, TurnInput

    monkeypatch.setattr(module, "RATE_LIMIT_RETRY_DELAYS", (0.001,) * 5)

    def stream(model, messages):
        request = httpx.Request("POST", "https://offline.invalid")
        code = "insufficient_quota" if quota else "rate_limit_reached"
        raise RateLimitError(
            "failed",
            response=limited(request),
            body={"error": {"code": code, "message": "provider diagnostic 123"}},
        )
        yield

    monkeypatch.setattr(FixtureModel, "stream", stream)
    service = fixture_service(tmp_path, delay=0)
    chat = ChatWorkspace(service)
    cid = service.create_conversation()
    task = chat.start(
        cid,
        TurnInput(
            question="先检索",
            model=service.config.agent_model,
            request_id="failed-rate-test",
        ),
    )["task_id"]
    events = [
        json.loads(e[6:]) for e in chat._events(cid, task) if e.startswith("data: ")
    ]
    result = service.get_task(task)
    assert events[-1]["type"] == "error"
    assert result["end_reason"] == (
        "model_quota_exceeded" if quota else "model_rate_limited"
    )
    assert (
        "provider diagnostic 123" in result["result"] and "HTTP 429" in result["result"]
    )
    assert result["safety"]["model_failure"]["provider_code"] == code_for(quota)
    assert "provider diagnostic 123" in chat.detail(cid, task)["status"]


def code_for(quota):
    return "insufficient_quota" if quota else "rate_limit_reached"
