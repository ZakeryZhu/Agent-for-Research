"""Offline wall-clock regressions for research and final-answer time sharing."""

from types import SimpleNamespace
from dataclasses import replace
import threading

import httpx
import pytest
from openai import APITimeoutError, AuthenticationError
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage

from test_model_capacity_budget import setup, ResponseModel
from test_research import FakeRAG
from thesis_research.agent import ResearchAgent
from thesis_research.safety import FinalizeRequired, SafetyStop, TaskSafety
from thesis_research.streaming import active_turn


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def advance(self, seconds):
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    import thesis_research.safety as module

    value = Clock()
    monkeypatch.setattr(module.time, "time", lambda: value.now)
    monkeypatch.setattr(module.time, "monotonic", lambda: value.now)
    monkeypatch.setattr(module.time, "sleep", value.advance)
    return value


def record_short_decision(safety):
    safety.finish_request(
        "main",
        21000,
        {"input_tokens": 1000, "output_tokens": 200, "total_tokens": 1200},
        2,
        finish_reason="tool_calls",
    )


def test_short_tool_decision_reserves_long_output_and_local_preparation(
    tmp_path, clock
):
    cfg, store, task, safety = setup(tmp_path)
    record_short_decision(safety)
    safety.note_preparation(18)
    safety.note_preparation(6, preflight=True)
    # 20,000 tokens at 100 actual output tokens/sec, plus 25% margin and
    # the measured full local preparation. The old implementation kept 30 sec.
    assert safety.final_time_reserve() == pytest.approx(274)
    clock.advance(1420)
    assert safety.closing_reason() is None
    clock.advance(7)
    assert safety.closing_reason() == "time_limit"
    with pytest.raises(FinalizeRequired, match="time_limit"):
        safety.begin_request("main", 21000)
    assert safety.state()["retrieval_calls"] == 0
    assert safety.state()["stop_reason"] is None
    assert safety.begin_request("final", 21000) == pytest.approx(373)
    event = [e for e in store.events(task) if e["action"] == "请求时间预算"][-1][
        "details"
    ]
    assert event["final_reserve_seconds"] == pytest.approx(274)
    assert event["reason"] == "observed_output_rate"
    resumed = TaskSafety(cfg, store, task)
    assert resumed.final_time_reserve() == pytest.approx(274)
    assert resumed.state()["model_calls"] == 1
    assert resumed.state()["elapsed_seconds"] == pytest.approx(1427)


def test_time_prediction_ignores_unknown_usage_and_auxiliary_calls(tmp_path, clock):
    _, _, _, safety = setup(tmp_path)
    safety.finish_request("main", 21000, None, 200)
    safety.finish_request(
        "query_expansion",
        1200,
        {"input_tokens": 1000, "output_tokens": 10, "total_tokens": 1010},
        40,
    )
    assert safety.final_time_reserve() == 80
    safety.finish_request(
        "main",
        21000,
        {"input_tokens": 1000, "output_tokens": 200, "total_tokens": 1200},
        200,
    )
    assert safety.final_time_reserve() == 600  # Existing 1/3 task-time cap.


def test_request_near_reserve_skips_expensive_research_preflight(tmp_path, clock):
    _, _, _, safety = setup(tmp_path)
    record_short_decision(safety)
    clock.advance(1600)
    safety.context_preflight = lambda *_: pytest.fail(
        "Do not re-prepare a research request already due to close"
    )
    with pytest.raises(FinalizeRequired):
        safety._invoke_once(
            ResponseModel(), [HumanMessage(content="question")], kind="main"
        )
    assert safety.state()["model_calls"] == 0


def test_final_answer_keeps_reserved_time_and_saves_complete_response(tmp_path, clock):
    _, store, task, safety = setup(tmp_path)
    record_short_decision(safety)
    clock.advance(1560)

    class LongFinal(ResponseModel):
        def invoke(self, messages):
            clock.advance(150)
            return AIMessage(
                content="RESEARCH_COMPLETE: " + ("有依据的综述。" * 800),
                response_metadata={"finish_reason": "stop"},
                usage_metadata={
                    "input_tokens": 1000,
                    "output_tokens": 5000,
                    "total_tokens": 6000,
                },
            )

    model = LongFinal()
    answer = safety._invoke_once(
        model, [HumanMessage(content="finalize")], kind="final"
    )
    assert model.options["timeout"] == pytest.approx(240)
    assert len(answer.content) > 5000
    assert safety.state()["elapsed_seconds"] == pytest.approx(1710)
    with store.connect() as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM task_model_responses WHERE task_id=?", (task,)
            ).fetchone()[0]
            == 1
        )


def test_hard_deadline_still_stops_stream_and_keeps_published_prefix(tmp_path, clock):
    _, _, task, safety = setup(tmp_path)
    clock.advance(1790)
    deltas = []

    class LateFinal(ResponseModel):
        def stream(self, messages):
            clock.advance(2)
            yield AIMessageChunk(content="RESEARCH_COMPLETE: 已输出的有据正文。")
            clock.advance(9)
            yield AIMessageChunk(content="不得越过30分钟继续写。")

    token = active_turn.set(
        SimpleNamespace(
            task_id=task, cancelled=threading.Event(), on_delta=deltas.append
        )
    )
    try:
        with pytest.raises(SafetyStop, match="time_limit"):
            safety._invoke_once(
                LateFinal(), [HumanMessage(content="finalize")], kind="final"
            )
    finally:
        active_turn.reset(token)
    assert "".join(deltas) == "已输出的有据正文。"
    assert safety.state()["stop_reason"] == "time_limit"


def test_soft_deadline_inside_tool_returns_to_final_answer(tmp_path, clock):
    cfg, store, task, safety = setup(tmp_path)

    class DeadlineRAG(FakeRAG):
        def search(self, *args, **kwargs):
            clock.advance(1550)
            TaskSafety(cfg, store, task).check_research_time()
            pytest.fail("Research must not run into the final-answer reserve")

    class Model(ResponseModel):
        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.messages.append(messages)
            clock.advance(2)
            if len(self.messages) == 1:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "search",
                            "args": {"query": "synthetic"},
                            "id": "search1",
                        }
                    ],
                    usage_metadata={
                        "input_tokens": 1000,
                        "output_tokens": 200,
                        "total_tokens": 1200,
                    },
                )
            assert any(m.type == "tool" and "FINALIZE" in m.content for m in messages)
            return AIMessage(
                content="RESEARCH_COMPLETE: 当前未取得所需原文，因此不能形成有据的学术结论。",
                response_metadata={"finish_reason": "stop"},
                usage_metadata={
                    "input_tokens": 1200,
                    "output_tokens": 100,
                    "total_tokens": 1300,
                },
            )

    result = ResearchAgent(cfg, DeadlineRAG(), store, model=Model()).run(
        task, "解释合成研究"
    )
    assert result["status"] == "completed"
    assert "当前未取得所需原文" in result["result"]
    assert TaskSafety(cfg, store, task).state()["stop_reason"] is None
    assert len([e for e in store.events(task) if e["action"] == "模型调用"]) == 2


@pytest.mark.parametrize("limit", [1500, 1800])
def test_incident_with_ten_seconds_left_goes_straight_to_final(tmp_path, clock, limit):
    cfg, store, task, safety = setup(tmp_path, time_limit_seconds=limit)
    started = safety.state()["started"]

    class IncidentRAG(FakeRAG):
        def search(self, *args, **kwargs):
            clock.now = started + limit - limit / 3 - 10.715
            return super().search(*args, **kwargs)

    class Model(ResponseModel):
        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.messages.append(messages)
            if len(self.messages) == 1:
                clock.advance(15.234)
                return AIMessage(
                    content="",
                    tool_calls=[
                        {"name": "search", "args": {"query": "synthetic"}, "id": "s1"}
                    ],
                    usage_metadata={
                        "input_tokens": 1000,
                        "output_tokens": 237,
                        "total_tokens": 1237,
                    },
                )
            assert len(self.messages) == 2
            assert any("FINALIZE" in str(m.content) for m in messages)
            assert self.options["timeout"] == pytest.approx(limit / 3 + 10.715)
            assert len([m for m in messages if m.type == "tool"]) == 1
            clock.advance(120)
            return AIMessage(
                content="RESEARCH_COMPLETE: 已根据取得的材料完成回答。",
                response_metadata={"finish_reason": "stop"},
                usage_metadata={
                    "input_tokens": 1200,
                    "output_tokens": 100,
                    "total_tokens": 1300,
                },
            )

    result = ResearchAgent(cfg, IncidentRAG(), store, model=Model()).run(
        task, "解释合成研究"
    )
    assert result["status"] == "completed"
    calls = [e["details"] for e in store.events(task) if e["action"] == "模型调用"]
    assert [e["kind"] for e in calls] == ["main", "final"]
    assert TaskSafety(cfg, store, task).state()["elapsed_seconds"] < limit


@pytest.mark.parametrize("error", [APITimeoutError, TimeoutError])
def test_boundary_timeout_hands_same_evidence_to_final_once(tmp_path, clock, error):
    cfg, store, task, safety = setup(tmp_path)
    started = safety.state()["started"]

    class BoundaryRAG(FakeRAG):
        def search(self, *args, **kwargs):
            clock.now = started + 1100
            return super().search(*args, **kwargs)

    class Model(ResponseModel):
        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.messages.append(messages)
            if len(self.messages) == 1:
                clock.advance(15.234)
                return AIMessage(
                    content="",
                    tool_calls=[
                        {"name": "search", "args": {"query": "synthetic"}, "id": "s1"}
                    ],
                    usage_metadata={
                        "input_tokens": 1000,
                        "output_tokens": 237,
                        "total_tokens": 1237,
                    },
                )
            if len(self.messages) == 2:
                assert self.options["timeout"] == pytest.approx(100)
                clock.advance(105)
                if error is APITimeoutError:
                    raise error(
                        request=httpx.Request(
                            "POST", "https://offline.invalid/v1/responses"
                        )
                    )
                raise error("synthetic timeout")
            assert len(self.messages) == 3
            assert self.options["timeout"] == pytest.approx(595)
            assert any("FINALIZE" in str(m.content) for m in messages)
            assert [m.content for m in messages if m.type == "tool"] == [
                m.content for m in self.messages[1] if m.type == "tool"
            ]
            clock.advance(120)
            return AIMessage(
                content="RESEARCH_COMPLETE: 已根据原有材料完成回答。",
                response_metadata={"finish_reason": "stop"},
                usage_metadata={
                    "input_tokens": 1200,
                    "output_tokens": 100,
                    "total_tokens": 1300,
                },
            )

    result = ResearchAgent(cfg, BoundaryRAG(), store, model=Model()).run(
        task, "解释合成研究"
    )
    assert result["status"] == "completed"
    events = store.events(task)
    calls = [e["details"] for e in events if e["action"] == "模型调用"]
    assert [e["kind"] for e in calls] == ["main", "main", "final"]
    assert len([e for e in events if e["action"] == "研究请求超时，转入收尾"]) == 1
    assert calls[1]["exception_type"] == error.__name__
    assert (
        TaskSafety(cfg, store, task).state()["unknown_tokens"]
        == calls[1]["reserved_unknown_tokens"]
    )
    assert store.get_task(task)["prompt_tokens"] == 2200


def test_slow_reasoning_gets_full_research_time_and_updates_estimate(tmp_path, clock):
    _, _, _, safety = setup(tmp_path)

    class SlowModel(ResponseModel):
        def invoke(self, messages):
            clock.advance(240)
            return AIMessage(
                content="decision",
                usage_metadata={
                    "input_tokens": 1000,
                    "output_tokens": 500,
                    "total_tokens": 1500,
                },
            )

    model = SlowModel()
    safety._invoke_once(model, [HumanMessage(content="research")], kind="main")
    assert model.options["timeout"] == 1720
    assert safety.next_decision_time() == 300
    clock.advance(661)
    assert safety.closing_reason() == "time_limit"


@pytest.mark.parametrize(
    "scenario",
    ["early_timeout", "authentication", "final_timeout", "hard_deadline", "call_limit"],
)
def test_other_failures_do_not_start_unbounded_final_retries(tmp_path, clock, scenario):
    _, store, task, safety = setup(tmp_path)
    safety.finish_request(
        "main",
        21000,
        {"input_tokens": 1000, "output_tokens": 237, "total_tokens": 1237},
        15.234,
    )
    if scenario != "early_timeout":
        clock.advance(1100)
    if scenario == "call_limit":
        safety.update(model_calls=98)

    class FailedModel(ResponseModel):
        def invoke(self, messages):
            clock.advance(701 if scenario == "hard_deadline" else 105)
            request = httpx.Request("POST", "https://offline.invalid/v1/responses")
            if scenario == "authentication":
                raise AuthenticationError(
                    "invalid test key",
                    response=httpx.Response(401, request=request),
                    body=None,
                )
            raise APITimeoutError(request=request)

    expected = (
        AuthenticationError
        if scenario == "authentication"
        else FinalizeRequired
        if scenario == "call_limit"
        else SafetyStop
        if scenario == "hard_deadline"
        else APITimeoutError
    )
    with pytest.raises(expected):
        safety._invoke_once(
            FailedModel(),
            [HumanMessage(content="q")],
            kind="final" if scenario == "final_timeout" else "main",
        )
    if scenario == "call_limit":
        with pytest.raises(SafetyStop, match="model_call_limit"):
            safety._invoke_once(
                FailedModel(), [HumanMessage(content="finalize")], kind="final"
            )
        assert safety.state()["model_calls"] == 100
        with pytest.raises(SafetyStop, match="model_call_limit"):
            safety.begin_request("final", 21000)
    else:
        assert not any(
            e["action"] == "研究请求超时，转入收尾" for e in store.events(task)
        )


def test_timeout_does_not_restart_already_published_answer(tmp_path, clock):
    _, store, task, safety = setup(tmp_path)
    safety.finish_request(
        "main",
        21000,
        {"input_tokens": 1000, "output_tokens": 237, "total_tokens": 1237},
        15.234,
    )
    clock.advance(1100)
    deltas = []

    class PartialModel(ResponseModel):
        def stream(self, messages):
            clock.advance(10)
            yield AIMessageChunk(content="RESEARCH_COMPLETE: 已经输出的正文。")
            clock.advance(95)
            raise APITimeoutError(
                request=httpx.Request("POST", "https://offline.invalid/v1/responses")
            )

    token = active_turn.set(
        SimpleNamespace(
            task_id=task, cancelled=threading.Event(), on_delta=deltas.append
        )
    )
    try:
        with pytest.raises(APITimeoutError):
            safety._invoke_once(
                PartialModel(), [HumanMessage(content="q")], kind="main"
            )
    finally:
        active_turn.reset(token)
    assert "".join(deltas) == "已经输出的正文。"
    assert safety.state()["model_calls"] == 1
    assert not any(e["action"] == "研究请求超时，转入收尾" for e in store.events(task))


def test_upgrade_preserves_elapsed_counts_and_completed_historical_limit(
    tmp_path, clock
):
    cfg, store, task, safety = setup(tmp_path, time_limit_seconds=1500)
    safety.update(model_calls=12, retrieval_calls=36)
    started = safety.state()["started"]
    clock.advance(1510)
    upgraded = TaskSafety(replace(cfg, time_limit_seconds=1800), store, task)
    upgraded.check()
    assert upgraded.state()["time_limit_seconds"] == 1800
    assert upgraded.state()["started"] == started
    assert upgraded.state()["elapsed_seconds"] == 1510
    assert upgraded.state()["model_calls"] == 12
    assert upgraded.state()["retrieval_calls"] == 36
    upgraded.update(finished=clock.now, time_limit_seconds=1500)
    completed = TaskSafety(replace(cfg, time_limit_seconds=1800), store, task)
    assert completed.summary()["time_limit_seconds"] == 1500


def test_final_progress_is_visible_without_changing_prompt():
    from thesis_research.workspace import progress_text

    assert "正在用已取得的材料" in progress_text(
        {"action": "研究请求超时，转入收尾", "details": {}}
    )
    assert "撰写回答" in progress_text(
        {"action": "请求时间预算", "details": {"kind": "final"}}
    )
