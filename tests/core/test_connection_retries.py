"""Transport recovery through real SDK adapters, with no external API calls."""

import json
import threading
from types import SimpleNamespace

import httpx
import pytest
from langchain_core.messages import AIMessageChunk, HumanMessage
from langchain_openai import ChatOpenAI
from openai import APIConnectionError, AuthenticationError, BadRequestError

from test_model_capacity_budget import setup, ResponseModel
from test_long_answers import response
from thesis_research import safety as module
from thesis_research.model_retries import connection_diagnostics
from thesis_research.safety import FinalizeRequired, SafetyStop
from thesis_research.streaming import active_turn, TurnCancelled, PublicAnswer
from thesis_research.workspace import progress_text


@pytest.fixture
def clock(monkeypatch):
    value = SimpleNamespace(now=1_800_000_000.0, waits=[])

    def sleep(seconds):
        value.waits.append(seconds)
        value.now += seconds

    monkeypatch.setattr(module.time, "time", lambda: value.now)
    monkeypatch.setattr(module.time, "monotonic", lambda: value.now)
    monkeypatch.setattr(module.time, "sleep", sleep)
    return value


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("failures", [1, 5, 6])
def test_real_sdk_recovers_or_stops_after_exactly_five_retries(
    tmp_path, clock, streaming, failures
):
    _, store, task, safety = setup(tmp_path)
    attempts, successes, deltas, preflights = [], [], [], []

    def preflight(messages, model, kind):
        preflights.append(kind)
        return messages

    safety.context_preflight = preflight

    def transport(request):
        attempts.append(json.loads(request.content))
        if len(attempts) <= failures:
            raise httpx.ConnectError(
                "private-key-in-error https://private.invalid", request=request
            )
        return response(
            request,
            successes,
            [dict(text="RESEARCH_COMPLETE: 成功恢复后的正文。", finish="stop")],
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
            model = ChatOpenAI(
                model="test",
                api_key="offline",
                base_url="https://offline.invalid/v1",
                http_client=client,
                streaming=True,
                max_retries=0,
            )
            if failures == 6:
                with pytest.raises(APIConnectionError):
                    safety.invoke(model, [HumanMessage(content="question")])
            else:
                assert (
                    "成功恢复"
                    in safety.invoke(model, [HumanMessage(content="question")]).content
                )
    finally:
        if token is not None:
            active_turn.reset(token)
    count = min(failures + 1, 6)
    assert len(attempts) == count == safety.state()["model_calls"]
    assert preflights == ["main"]
    assert all(body == attempts[0] for body in attempts)
    assert sum(clock.waits) == pytest.approx(sum((1, 2, 4, 8, 16)[: min(failures, 5)]))
    events = store.events(task)
    assert len([e for e in events if e["action"] == "模型调用"]) == count
    retry_events = [e for e in events if e["action"] == "模型连接重试"]
    assert [e["details"]["attempt"] for e in retry_events] == list(
        range(1, min(failures, 5) + 1)
    )
    assert all(f"{e['details']['attempt']}/5" in progress_text(e) for e in retry_events)
    assert "private-key-in-error" not in json.dumps(events)
    assert "private.invalid" not in json.dumps(events)
    if streaming:
        assert "".join(deltas) == ("" if failures == 6 else "成功恢复后的正文。")
    with store.connect() as conn:
        assert conn.execute(
            "SELECT count(*) FROM task_model_responses WHERE task_id=?", (task,)
        ).fetchone()[0] == (0 if failures == 6 else 1)


@pytest.mark.parametrize("partial", ["RESEARCH_COM", "private reasoning", "tool"])
def test_invisible_partial_stream_is_discarded_before_retry(tmp_path, clock, partial):
    _, store, task, safety = setup(tmp_path)
    deltas, closed = [], []

    class Model(ResponseModel):
        def stream(self, messages):
            self.messages.append(messages)
            try:
                if len(self.messages) == 1:
                    yield (
                        AIMessageChunk(
                            content="",
                            tool_call_chunks=[
                                dict(name="search", args='{"q":', id="broken", index=0)
                            ],
                        )
                        if partial == "tool"
                        else AIMessageChunk(content=partial)
                    )
                    raise httpx.ReadError("socket gone")
                yield AIMessageChunk(
                    content="RESEARCH_COMPLETE: 完整正文。",
                    response_metadata={"finish_reason": "stop"},
                )
            finally:
                closed.append(True)

    token = active_turn.set(
        SimpleNamespace(
            task_id=task, cancelled=threading.Event(), on_delta=deltas.append
        )
    )
    try:
        answer = safety.invoke(Model(), [HumanMessage(content="q")])
    finally:
        active_turn.reset(token)
    assert "".join(deltas) == "完整正文。"
    assert not answer.tool_calls and closed == [True, True]
    assert store.get_task(task)["tool_calls"] == 0


@pytest.mark.parametrize("error", [ConnectionError, httpx.ReadError, TimeoutError])
def test_public_text_is_preserved_without_replay(tmp_path, clock, error):
    _, store, task, safety = setup(tmp_path)
    deltas, closed = [], []

    class Model(ResponseModel):
        def stream(self, messages):
            try:
                yield AIMessageChunk(content="RESEARCH_COMPLETE: 已输出的正文。")
                raise error("broken")
            finally:
                closed.append(True)

    token = active_turn.set(
        SimpleNamespace(
            task_id=task, cancelled=threading.Event(), on_delta=deltas.append
        )
    )
    try:
        with pytest.raises((ConnectionError, TimeoutError)):
            safety.invoke(Model(), [HumanMessage(content="q")])
    finally:
        active_turn.reset(token)
    assert "".join(deltas) == "已输出的正文。"
    assert safety.state()["model_calls"] == 1 and closed == [True] and not clock.waits
    assert not any(e["action"] == "模型连接重试" for e in store.events(task))


@pytest.mark.parametrize(
    "error,status", [(AuthenticationError, 401), (BadRequestError, 400)]
)
def test_non_connection_api_failures_are_not_retried(tmp_path, clock, error, status):
    _, _, _, safety = setup(tmp_path)

    class Model(ResponseModel):
        def invoke(self, messages):
            request = httpx.Request("POST", "https://offline.invalid")
            raise error(
                "failed", response=httpx.Response(status, request=request), body=None
            )

    with pytest.raises(error):
        safety.invoke(Model(), [HumanMessage(content="q")])
    assert safety.state()["model_calls"] == 1 and not clock.waits


@pytest.mark.parametrize(
    "status,failures", [(500, 1), (502, 2), (503, 3), (504, 4), (501, 1)]
)
def test_server_retry_real_sdk_keeps_original_inputs(tmp_path, clock, status, failures):
    from openai import InternalServerError

    _, store, task, safety = setup(tmp_path)
    attempts = []

    def transport(request):
        attempts.append(json.loads(request.content))
        if len(attempts) <= failures:
            return httpx.Response(
                status,
                request=request,
                json={"error": {"message": "private-payload"}},
                headers={"Retry-After": "2"} if status == 502 else {},
            )
        return response(
            request, [], [dict(text="RESEARCH_COMPLETE: recovered", finish="stop")]
        )

    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        model = ChatOpenAI(
            model="test",
            api_key="offline",
            base_url="https://offline.invalid/v1",
            http_client=client,
            streaming=True,
            max_retries=0,
        )
        if failures > 3 or status == 501:
            with pytest.raises(InternalServerError):
                safety.invoke(model, [HumanMessage(content="question")])
        else:
            assert (
                "recovered"
                in safety.invoke(model, [HumanMessage(content="question")]).content
            )
    retries = 0 if status == 501 else min(failures, 3)
    assert len(attempts) == 1 + retries == safety.state()["model_calls"]
    assert all(body == attempts[0] for body in attempts)
    assert sum(clock.waits) == pytest.approx(
        4 if status == 502 else sum((1, 2, 4)[:retries])
    )
    events = store.events(task)
    assert "private-payload" not in json.dumps(events)
    waits = [e for e in events if e["action"] == "模型连接重试"]
    assert len(waits) == retries
    assert all(
        str(status) in progress_text(e) and "/3" in progress_text(e) for e in waits
    )


def test_cancel_during_backoff_does_not_send_next_request(tmp_path, clock, monkeypatch):
    _, _, task, safety = setup(tmp_path)
    cancelled = threading.Event()
    monkeypatch.setattr(module.time, "sleep", lambda seconds: cancelled.set())

    class Model(ResponseModel):
        def invoke(self, messages):
            raise ConnectionError("offline")

    token = active_turn.set(
        SimpleNamespace(task_id=task, cancelled=cancelled, on_delta=lambda delta: None)
    )
    try:
        with pytest.raises(TurnCancelled):
            safety.invoke(Model(), [HumanMessage(content="q")])
    finally:
        active_turn.reset(token)
    assert safety.state()["model_calls"] == 1


@pytest.mark.parametrize("kind", ["main", "final"])
def test_retry_respects_time_boundary(tmp_path, clock, kind):
    _, _, _, safety = setup(tmp_path)
    clock.now += 1639.8 if kind == "main" else 1799.8

    class Model(ResponseModel):
        def invoke(self, messages):
            raise ConnectionError("offline")

    with pytest.raises(
        FinalizeRequired if kind == "main" else SafetyStop, match="time_limit"
    ):
        safety.invoke(Model(), [HumanMessage(content="q")], kind=kind)
    assert safety.state()["model_calls"] == 1


def test_retry_cannot_exceed_call_limit(tmp_path, clock):
    _, _, _, safety = setup(tmp_path, model_call_limit=3)

    class Model(ResponseModel):
        def invoke(self, messages):
            raise ConnectionError("offline")

    with pytest.raises(SafetyStop, match="model_call_limit"):
        safety.invoke(Model(), [HumanMessage(content="q")], kind="final")
    assert safety.state()["model_calls"] == 3


def test_diagnostics_include_cause_codes_without_sensitive_text():
    try:
        try:
            raise OSError(10054, "Bearer super-secret https://private.invalid")
        except OSError as cause:
            raise ConnectionError("api_key=super-secret") from cause
    except ConnectionError as error:
        result = connection_diagnostics(error)
    assert result["connection_error_chain"][-1]["errno"] == 10054
    assert "super-secret" not in json.dumps(
        result
    ) and "private.invalid" not in json.dumps(result)


def test_continuation_failure_never_replays_saved_draft(tmp_path, clock):
    _, _, _, safety = setup(tmp_path)

    class Model(ResponseModel):
        def invoke(self, messages):
            raise ConnectionError("offline")

    with pytest.raises(ConnectionError):
        safety._invoke_once(
            Model(),
            [HumanMessage(content="q")],
            kind="final",
            gate=PublicAnswer(),
            continuation=True,
        )
    assert safety.state()["model_calls"] == 1 and not clock.waits


@pytest.mark.parametrize("streaming", [True, False])
def test_responses_protocol_recovers_on_fifth_retry(tmp_path, clock, streaming):
    from test_responses_protocol import response as responses_result, sse

    _, _, task, safety = setup(tmp_path, agent_api_protocol="responses")
    calls, deltas = [], []

    def transport(request):
        assert request.url.path == "/v1/responses"
        calls.append(json.loads(request.content))
        if len(calls) <= 5:
            raise httpx.ConnectTimeout("offline", request=request)
        result = responses_result()
        return sse(result) if streaming else httpx.Response(200, json=result)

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
            model = ChatOpenAI(
                model="test",
                api_key="offline",
                base_url="https://offline.invalid/v1",
                http_client=client,
                max_retries=0,
                use_responses_api=True,
                output_version="responses/v1",
            )
            answer = safety.invoke(model, [HumanMessage(content="question")])
    finally:
        if token is not None:
            active_turn.reset(token)
    assert len(calls) == 6 and all(c == calls[0] for c in calls)
    assert answer.response_metadata["finish_reason"] == "stop"
    if streaming:
        assert "".join(deltas) == "已完成。"


def test_full_chat_recovers_without_replaying_completed_tool(tmp_path, monkeypatch):
    from test_chat_workspace import fixture_service, FixtureModel
    from thesis_research.workspace import ChatWorkspace, TurnInput

    monkeypatch.setattr(module, "CONNECTION_RETRY_DELAYS", (0.01,) * 5)
    original = FixtureModel.stream
    attempts = []

    def stream(model, messages):
        attempts.append(list(messages))
        if len(attempts) in (2, 3):
            raise ConnectionError("simulated disconnection after search")
        yield from original(model, messages)

    monkeypatch.setattr(FixtureModel, "stream", stream)
    service = fixture_service(tmp_path, delay=0)
    chat = ChatWorkspace(service)
    cid = service.create_conversation()
    key = chat.start(
        cid,
        TurnInput(
            question="先检索",
            model=service.config.agent_model,
            request_id="retry-chat-test",
        ),
    )
    events = [
        json.loads(item[6:])
        for item in chat._events(cid, key["task_id"])
        if item.startswith("data: ")
    ]
    assert events[-1]["type"] == "completed"
    progress = [e["text"] for e in events if e["type"] == "progress"]
    assert any("1/5" in text for text in progress) and any(
        "2/5" in text for text in progress
    )
    assert len(attempts) == 4 and attempts[1] == attempts[2] == attempts[3]
    assert service.get_task(key["task_id"])["tool_calls"] == 1
    messages = chat.conversation(cid)["messages"]
    assert len(messages) == 2 and messages[-1]["text"].count("第一段真实增量") == 1
    assert any("1/5" in e["text"] for e in chat.detail(cid, key["task_id"])["timeline"])
