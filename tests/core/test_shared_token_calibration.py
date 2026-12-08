from dataclasses import replace

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from thesis_research.conversation_context import ConversationContext
from thesis_research.model_capacity import TokenEstimator
from thesis_research.safety import TaskSafety
from thesis_research.store import ResearchStore
from test_model_capacity_budget import setup, ResponseModel


class UsageModel(ResponseModel):
    def __init__(self, incoming):
        super().__init__()
        self.incoming = incoming

    def invoke(self, messages):
        return AIMessage(
            content="RESEARCH_COMPLETE: done",
            response_metadata={"finish_reason": "stop"},
            usage_metadata=None
            if self.incoming is None
            else {
                "input_tokens": self.incoming,
                "output_tokens": 1,
                "total_tokens": self.incoming + 1,
            },
        )


def next_task(config, store):
    task = store.create_task("followup", "AGENT", "test", config.agent_model)
    return task, TaskSafety(config, store, task)


def test_calibration_survives_new_task_and_reopening_database(tmp_path):
    config, store, task, first = setup(tmp_path)
    first.invoke(UsageModel(1000), [HumanMessage(content="资料" * 2000)])
    factor = first.estimator.factor
    assert 0.1 <= factor < 0.2
    store = ResearchStore(config.sqlite_path)
    task2, second = next_task(config, store)
    assert second.estimator.factor == factor
    assert second.estimator.observations == 1
    assert second.state()["model_calls"] == second.state()["tokens"] == 0
    second.invoke(UsageModel(1100), [HumanMessage(content="资料" * 2000)])
    assert second.estimator.observations == 2
    assert store.get_task(task)["prompt_tokens"] == 1000
    assert store.get_task(task2)["prompt_tokens"] == 1100


@pytest.mark.parametrize(
    "change",
    [
        dict(agent_provider="another-provider"),
        dict(agent_model="another-model"),
        dict(agent_api_base="https://another.invalid/v1"),
        dict(tokenizer_name="cl100k_base"),
    ],
)
def test_provider_endpoint_model_and_tokenizer_do_not_share_calibration(
    tmp_path, change
):
    config, store, _, first = setup(tmp_path)
    first.invoke(UsageModel(1000), [HumanMessage(content="资料" * 2000)])
    _, other = next_task(replace(config, **change), store)
    assert other.estimator.factor == 1 and other.estimator.observations == 0
    _, same = next_task(replace(config, agent_api_key="another-key"), store)
    assert same.estimator.factor == first.estimator.factor


def test_existing_verified_task_calibrations_are_imported_once(tmp_path):
    config, store, task, first = setup(tmp_path)
    first.update(
        token_estimator=first.estimator.diagnostics
        | {"factor": 0.288, "observations": 41}
    )
    _, second = next_task(config, store)
    assert second.estimator.factor == 0.288 and second.estimator.observations == 41
    # Later task-local inherited snapshots must not be counted as new samples.
    _, third = next_task(config, store)
    assert third.estimator.observations == 41
    first.update(
        token_estimator=first.estimator.diagnostics
        | {"factor": 0.9, "observations": 100}
    )
    _, fourth = next_task(config, store)
    assert fourth.estimator.factor == 0.288


@pytest.mark.parametrize(
    "bad",
    [
        dict(factor=True),
        dict(factor=float("nan")),
        dict(factor=float("inf")),
        dict(factor=0),
        dict(factor=9),
        dict(observations=0),
        dict(observations=-1),
        dict(observations=True),
        dict(observations="41"),
        dict(basis="different"),
        dict(identity="different"),
    ],
)
def test_invalid_or_mismatched_legacy_samples_are_ignored(tmp_path, bad):
    config, store, _, first = setup(tmp_path)
    first.update(
        token_estimator=first.estimator.diagnostics
        | {"factor": 0.288, "observations": 41}
        | bad
    )
    _, new = next_task(config, store)
    assert new.estimator.factor == 1 and new.estimator.observations == 0


@pytest.mark.parametrize(
    "incoming,kind",
    [(None, "main"), (99_000_000, "main"), (0, "main"), (1000, "query_expansion")],
)
def test_unknown_invalid_or_other_model_usage_does_not_calibrate(
    tmp_path, incoming, kind
):
    config, store, _, first = setup(tmp_path)
    first.invoke(UsageModel(incoming), [HumanMessage(content="资料" * 2000)], kind=kind)
    _, new = next_task(config, store)
    assert new.estimator.factor == 1 and new.estimator.observations == 0


def test_resume_keeps_budget_and_parallel_updates_cannot_lower_shared_factor(tmp_path):
    config, store, first_task, first = setup(tmp_path)
    first.invoke(UsageModel(1000), [HumanMessage(content="资料" * 2000)])
    _, concurrent = next_task(config, store)
    started = first.state()["started"]
    first.update(retrieval_calls=7, no_progress=2)
    first.invoke(UsageModel(5000), [HumanMessage(content="资料" * 2000)])
    higher = first.estimator.factor
    concurrent.invoke(UsageModel(1000), [HumanMessage(content="资料" * 2000)])
    assert concurrent.estimator.factor == higher
    resumed = TaskSafety(config, store, first_task)
    assert resumed.estimator.factor == higher and resumed.estimator.observations == 3
    assert resumed.state()["started"] == started
    assert (
        resumed.state()["model_calls"] == 2 and resumed.state()["retrieval_calls"] == 7
    )
    assert resumed.state()["no_progress"] == 2


def test_same_history_below_calibrated_threshold_remains_byte_identical(tmp_path):
    config, store, _, previous = setup(tmp_path)
    previous.update(
        token_estimator=previous.estimator.diagnostics
        | {"factor": 0.288, "observations": 41}
    )
    conversation = store.create_conversation()
    older = store.create_task(
        "paper", "AGENT", "test", config.agent_model, conversation
    )
    body = "资料" * 140000  # 840000 UTF-8 bytes, resembling the reported regression.
    store.add_conversation_message(conversation, "user", "paper", task_id=older)
    store.finish_task(older, "completed", "done", body)
    store.add_conversation_message(conversation, "assistant", body, task_id=older)
    current = store.create_task(
        "rewrite", "AGENT", "test", config.agent_model, conversation
    )
    safety = TaskSafety(config, store, current)
    ctx = ConversationContext(
        config, store, None, safety, object(), conversation, current
    )
    before = [dict(row) for row in ctx.turns]
    prefix, question = (
        [SystemMessage(content="stable instructions")],
        [HumanMessage(content="rewrite")],
    )
    assert (
        TokenEstimator(config).messages([*prefix, *ctx.history_messages, *question])
        >= ctx.capacity.trigger_tokens
    )
    first = ctx.prepare(prefix, question)
    continued = ctx.prepare(
        prefix,
        [
            *question,
            AIMessage(content="completed segment"),
            HumanMessage(content="continue"),
        ],
    )
    assert continued[:-2] == first and body == first[2].content
    assert ctx.version == 0 and ctx.turns == before and not ctx.summaries
    assert all(
        e["details"]["reason"] == "below_threshold"
        for e in store.events(current)
        if e["action"] == "输入压力"
    )
    assert safety.state()["model_calls"] == 0


def test_exact_tokenizer_is_not_calibrated_below_its_count(tmp_path):
    config, store, _, first = setup(tmp_path, tokenizer_name="cl100k_base")
    first.invoke(UsageModel(100), [HumanMessage(content="token " * 1000)])
    _, new = next_task(config, store)
    assert new.estimator.factor >= 1 and new.estimator.observations == 1
