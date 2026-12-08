import json

from thesis_research.context_usage import ContextUsage, conversation_context_usage
from thesis_research.store import ResearchStore


def event(action, details, eid=1):
    return dict(action=action, details=details, event_id=eid)


def pressure(prompt, eid=2, kind="main"):
    return event(
        "请求输入压力", dict(kind=kind, P=prompt, W=128000, O=16000, T=100000), eid
    )


def test_latest_request_not_cumulative_or_auxiliary_usage():
    state = ContextUsage("task")
    state.accept(
        event(
            "范围快照",
            {
                "roles": {
                    "main": {
                        "id": "connection",
                        "model": "model",
                        "key": "never-export",
                    }
                }
            },
        )
    )
    assert state.accept(pressure(80000))
    assert state.value["input_tokens"] == 80000 and state.value["output_tokens"] is None
    assert state.accept(
        event(
            "模型调用",
            dict(kind="main", usage={"input_tokens": 70000, "output_tokens": 2000}),
            3,
        )
    )
    assert state.value["input_tokens"] == 70000
    assert state.value["output_tokens"] == 2000 and state.value["basis"] == "provider"
    for kind in (
        "query_expansion",
        "compaction",
        "citation_repair",
        "rerank_api",
        "memory",
    ):
        assert not state.accept(pressure(500, 4, kind))
        assert not state.accept(
            event(
                "模型调用",
                dict(kind=kind, usage={"input_tokens": 400, "output_tokens": 100}),
                5,
            )
        )
    assert state.value["input_tokens"] == 70000
    # A compressed follow-up replaces occupancy; it does not add the old call.
    assert state.accept(pressure(20000, 6, "final"))
    assert state.value["input_tokens"] == 20000 and state.value["output_tokens"] is None
    assert "never-export" not in json.dumps(state.value)


def test_invalid_or_missing_usage_keeps_estimate():
    state = ContextUsage("task")
    assert not state.accept(pressure(True))
    state.accept(pressure(42000))
    for usage in (
        None,
        {},
        {"input_tokens": -1, "output_tokens": 20},
        {"input_tokens": 150000, "output_tokens": 1},
        {"input_tokens": True, "output_tokens": 20},
    ):
        assert not state.accept(event("模型调用", dict(kind="main", usage=usage), 3))
    assert state.value["input_tokens"] == 42000 and state.value["basis"] == "estimate"


def test_reload_is_conversation_scoped_and_retains_last_request(tmp_path):
    store = ResearchStore(tmp_path / "research.sqlite3")
    first, second = store.create_conversation(), store.create_conversation()
    assert conversation_context_usage(store, first) is None
    for cid, amount in [(first, 80000), (second, 20000)]:
        tid = store.create_task("test", "AGENT", "test", "model", cid)
        store.record_event(
            tid,
            "Zotero",
            "范围快照",
            {"roles": {"main": {"id": "test", "model": "model"}}},
        )
        store.record_event(tid, "上下文", "请求输入压力", pressure(amount)["details"])
        store.record_event(
            tid,
            "安全",
            "模型调用",
            {
                "kind": "main",
                "usage": {"input_tokens": amount - 100, "output_tokens": 1000},
            },
        )
        # An auxiliary prompt later in the task cannot replace context size.
        store.record_event(
            tid, "上下文", "请求输入压力", pressure(200, kind="compaction")["details"]
        )
    assert conversation_context_usage(store, first)["input_tokens"] == 79900
    assert conversation_context_usage(store, second)["input_tokens"] == 19900
    # A failed/cancelled task before its first main request has no new occupancy.
    store.create_task("cancel before sending", "AGENT", "test", "model", first)
    assert conversation_context_usage(store, first)["input_tokens"] == 79900
