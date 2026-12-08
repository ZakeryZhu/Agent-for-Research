from dataclasses import replace
from types import SimpleNamespace
from langchain_core.messages import HumanMessage, SystemMessage
from thesis_research.safety import TaskSafety
from thesis_research.store import ResearchStore
from test_research import config


def setup(tmp_path):
    cfg = replace(config(tmp_path), tokenizer_name="")
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    tid = store.create_task("question", "AGENT", "test", cfg.agent_model, chat)
    s = TaskSafety(cfg, store, tid)
    model = SimpleNamespace(kwargs={"tools": [{"name": "read"}]})
    return cfg, store, chat, tid, s, model


def test_actual_input_prefix_prevents_inflated_estimate_prune_and_survives_next_task(
    tmp_path,
):
    cfg, store, chat, tid, s, model = setup(tmp_path)
    messages = [SystemMessage("fixed"), HumanMessage("材料" * 5000)]
    s.input_anchor.observe(messages, model, 5000)
    extended = messages + [HumanMessage("新增材料")]
    assert s.estimate(extended, model) < 6000
    assert s.input_anchor.last_diagnostics["prefix_tokens"] == 5000
    nextid = store.create_task("followup", "AGENT", "test", cfg.agent_model, chat)
    newer = TaskSafety(cfg, store, nextid)
    assert newer.estimate(extended, model) == s.estimate(extended, model)
    # The estimate has a margin; cache hits remain solely provider-reported.
    assert newer.estimate(messages, model) == 5750
    assert newer.state()["model_calls"] == 0


def test_changed_prefix_schema_model_or_chat_never_inherits_actual_size(tmp_path):
    cfg, store, chat, tid, s, model = setup(tmp_path)
    messages = [SystemMessage("fixed"), HumanMessage("材料" * 5000)]
    s.input_anchor.observe(messages, model, 5000)
    changed = [SystemMessage("changed"), messages[1]]
    assert s.estimate(changed, model) == s.estimator.messages(changed, model)
    different = SimpleNamespace(kwargs={"tools": [{"name": "different"}]})
    assert s.estimate(messages, different) == s.estimator.messages(messages, different)
    swapped = TaskSafety(replace(cfg, agent_model="other"), store, tid)
    assert swapped.estimate(messages, model) == swapped.estimator.messages(
        messages, model
    )
    other = store.create_conversation()
    task = store.create_task("new", "AGENT", "test", cfg.agent_model, other)
    foreign = TaskSafety(cfg, store, task)
    assert foreign.estimate(messages, model) == foreign.estimator.messages(
        messages, model
    )
    assert s.estimate([messages[0]], model) == s.estimator.messages(
        [messages[0]], model
    )
