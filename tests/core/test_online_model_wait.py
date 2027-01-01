"""Use the real cancellation callback without waiting for a stalled provider."""

import threading
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessageChunk, HumanMessage
from thesis_research import safety as module
from thesis_research.cancellable_io import check_request
from thesis_research.streaming import active_turn, TurnCancelled
from test_model_capacity_budget import setup, ResponseModel


@pytest.mark.parametrize(
    "mode,want",
    [
        ("no_data", 2),
        ("recovers", 2),
        ("public", 1),
        ("cancelled", 1),
        ("thinking", 1),
        ("long_answer", 1),
    ],
)
def test_online_model_recovery(monkeypatch, tmp_path, mode, want):
    now = [1_800_000_000.0]

    def advance(seconds):
        now[0] += seconds

    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(module.time, "time", lambda: now[0])
    monkeypatch.setattr(module.time, "sleep", advance)
    _, store, task, safety = setup(tmp_path)
    safety.watch_online = True
    attempts = []
    closed = []
    deltas = []
    turn = SimpleNamespace(
        task_id=task, cancelled=threading.Event(), on_delta=deltas.append
    )

    class Model(ResponseModel):
        def stream(self, messages):
            attempts.append(list(messages))
            try:
                if len(attempts) == 1 and mode == "public":
                    yield AIMessageChunk(content="RESEARCH_COMPLETE: 先保留这段输出。")
                if mode == "cancelled":
                    turn.cancelled.set()
                if mode in ("thinking", "long_answer"):
                    for n in range(12):
                        advance(10)
                        check_request()
                        text = (
                            ("RESEARCH_COMPLETE: " if not n else "") + "正文。"
                            if mode == "long_answer"
                            else ""
                        )
                        yield AIMessageChunk(content=text)
                elif len(attempts) == 1 or mode != "recovers":
                    advance(31)
                    check_request()
                yield AIMessageChunk(
                    content="RESEARCH_COMPLETE: 结束。",
                    response_metadata={"finish_reason": "stop"},
                )
            finally:
                closed.append(True)

    context = active_turn.set(turn)
    try:

        def ask():
            return safety.invoke(
                Model(), [HumanMessage(content="online evidence here")]
            )

        if mode in {"no_data", "public"}:
            with pytest.raises(module.SilentStream):
                ask()
        elif mode == "thinking":
            with pytest.raises(module.FinalizeRequired, match="model_wait"):
                ask()
        elif mode == "cancelled":
            with pytest.raises(TurnCancelled):
                ask()
        else:
            ask()
    finally:
        active_turn.reset(context)
    assert len(attempts) == len(closed) == want
    assert attempts[0] == attempts[-1]
    assert store.get_task(task)["tool_calls"] == 0
    if mode == "public":
        assert "".join(deltas) == "先保留这段输出。"
    if mode == "long_answer":
        assert "".join(deltas).count("正文。") == 12
    if want == 2:
        retried = [e for e in store.events(task) if e["action"] == "模型连接重试"]
        assert len(retried) == 1 and retried[0]["details"]["max_retries"] == 1
