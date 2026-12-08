import json
import time
from dataclasses import replace

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from thesis_research.config import ResearchConfig
from thesis_research.model_capacity import (
    ModelCapacity,
    ModelCapacityError,
    TokenEstimator,
)
from thesis_research.safety import TaskSafety, SafetyStop, FinalizeRequired
from thesis_research.store import ResearchStore


def setup(tmp_path, **changes):
    config = ResearchConfig(
        data_dir=tmp_path,
        sqlite_path=tmp_path / "research.sqlite3",
        checkpoint_path=tmp_path / "checkpoints.sqlite3",
        agent_provider="openai_compatible",
        agent_model="configured-model",
        agent_api_base="https://offline.invalid/v1",
        agent_api_key="offline",
        model_context_tokens=1_000_000,
        model_max_output_tokens=32_000,
        **changes,
    )
    store = ResearchStore(config.sqlite_path)
    task = store.create_task("test", "AGENT", "test", config.agent_model)
    return config, store, task, TaskSafety(config, store, task)


class ResponseModel:
    def __init__(self):
        self.options = {}
        self.messages = []

    def bind(self, **kwargs):
        self.options.update(kwargs)
        return self

    def invoke(self, messages):
        self.messages.append(messages)
        return AIMessage(
            content="RESEARCH_COMPLETE: answer",
            response_metadata={"finish_reason": "stop"},
            usage_metadata={
                "input_tokens": 100,
                "output_tokens": 20,
                "total_tokens": 120,
            },
        )


def test_exact_budget_formula_and_no_legacy_input_ceiling(tmp_path):
    config, _, _, _ = setup(tmp_path)
    capacity = ModelCapacity.from_config(config)
    assert (capacity.trigger_tokens, capacity.recent_tokens) == (800_000, 156_800)
    assert config.input_target_tokens == 980_000
    assert config.token_limit is None


@pytest.mark.parametrize(
    "changes",
    [
        dict(model_context_tokens=0),
        dict(model_max_output_tokens=0),
        dict(model_context_tokens=85_536),
        dict(model_max_output_tokens=4096),
    ],
)
def test_unknown_or_unsupported_model_is_not_silently_assumed_large(tmp_path, changes):
    config, _, _, _ = setup(tmp_path)
    with pytest.raises(ModelCapacityError):
        ModelCapacity.from_config(replace(config, **changes))


def test_explicit_small_simulated_window(tmp_path):
    config, _, _, _ = setup(tmp_path)
    capacity = ModelCapacity.from_config(
        replace(
            config,
            model_context_tokens=4096,
            output_reserve_tokens=256,
            context_safety_margin=256,
        )
    )
    assert capacity.trigger_tokens == 3276
    assert capacity.recent_tokens == 614


def test_multi_million_usage_counts_without_total_token_stop(tmp_path):
    config, store, task, safety = setup(tmp_path, token_limit=1_000_000)
    store.usage(task, prompt=3_000_000, completion=200_000)
    model = ResponseModel()
    safety.invoke(model, [HumanMessage(content="next")])
    assert safety.state()["tokens"] == 3_200_120
    assert safety.closing_reason() is None
    assert model.options["max_completion_tokens"] == 20_000
    safety = TaskSafety(config, store, task)
    safety.check()
    assert safety.state()["model_calls"] == 1


def test_resume_removes_only_obsolete_token_stop_without_resetting_budget(tmp_path):
    config, store, task, safety = setup(tmp_path)
    store.usage(task, prompt=2_100_000)
    safety.update(
        model_calls=12,
        retrieval_calls=7,
        no_progress=3,
        stop_reason="token_limit",
        finalize_reason="token_reserve",
    )
    started = safety.state()["started"]
    resumed = TaskSafety(config, store, task)
    resumed.check()
    state = resumed.state()
    assert state["started"] == started
    assert (state["model_calls"], state["retrieval_calls"], state["no_progress"]) == (
        12,
        7,
        3,
    )
    assert state["tokens"] == 2_100_000
    assert state["stop_reason"] is None and state["finalize_reason"] is None


def test_compaction_respects_last_answer_call_and_is_separately_metered(tmp_path):
    _, store, task, safety = setup(tmp_path)
    safety.update(model_calls=98)
    safety.invoke(
        ResponseModel(),
        [HumanMessage(content="summarize")],
        kind="compaction",
        output_limit=1000,
    )
    assert safety.state()["model_calls"] == 99
    assert safety.state()["compaction_input_tokens"] == 100
    assert safety.state()["compaction_output_tokens"] == 20
    with pytest.raises(FinalizeRequired, match="model_call_limit"):
        safety.invoke(
            ResponseModel(),
            [HumanMessage(content="summarize again")],
            kind="compaction",
        )
    safety.invoke(ResponseModel(), [HumanMessage(content="final")], kind="final")
    assert safety.state()["model_calls"] == 100
    with pytest.raises(SafetyStop, match="model_call_limit"):
        safety.invoke(ResponseModel(), [], kind="final")
    events = [e for e in store.events(task) if e["action"] == "模型调用"]
    assert [e["details"]["kind"] for e in events] == ["compaction", "final"]


def test_completed_response_is_saved_even_when_deadline_passes_during_return(tmp_path):
    _, store, task, safety = setup(tmp_path)

    class Finishing(ResponseModel):
        def invoke(self, messages):
            answer = super().invoke(messages)
            safety.update(started=time.time() - safety.time_limit_seconds - 1)
            return answer

    result = safety.invoke(Finishing(), [HumanMessage(content="final")], kind="final")
    assert "answer" in result.content
    with store.connect() as conn:
        saved = conn.execute(
            "SELECT response_json FROM task_model_responses WHERE task_id=?", (task,)
        ).fetchone()
    assert "answer" in json.loads(saved[0])["content"]
    assert store.get_task(task)["prompt_tokens"] == 100
    with pytest.raises(SafetyStop, match="time_limit"):
        safety.check()


def test_preflight_applies_to_each_continuation_but_not_compaction(tmp_path):
    _, _, _, safety = setup(tmp_path)
    calls = []

    def preflight(messages, model, kind):
        calls.append(kind)
        return messages

    safety.context_preflight = preflight

    class Long(ResponseModel):
        def invoke(self, messages):
            answer = super().invoke(messages)
            if len(self.messages) == 1:
                answer.response_metadata["finish_reason"] = "length"
            return answer

    safety.invoke(Long(), [HumanMessage(content="long")])
    safety.invoke(ResponseModel(), [HumanMessage(content="sum")], kind="compaction")
    assert calls == ["main", "final"]


def test_estimator_identity_and_usage_calibration_are_model_specific(tmp_path):
    config, store, task, safety = setup(tmp_path)
    original = safety.estimate([HumanMessage(content="中文内容" * 100)])
    assert safety.estimator.diagnostics["estimated"] is True
    assert safety.estimator.diagnostics["basis"] == "utf8_bytes_estimate"
    safety.estimator.calibrate(original, original // 2)
    safety.update(token_estimator=safety.estimator.diagnostics)
    restored = TaskSafety(config, store, task)
    assert restored.estimator.factor == safety.estimator.factor
    other = TokenEstimator(
        replace(config, agent_model="another-model"),
        calibration=safety.estimator.diagnostics,
    )
    assert other.factor == 1
    assert (
        restored.estimator.count(restored.estimator.truncate("长内容" * 100, 100))
        <= 100
    )
