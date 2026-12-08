import json
import threading
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from thesis_research.streaming import active_turn, TurnCancelled
from thesis_research.tool_arguments import (
    ToolArgumentGuard,
    ToolArgumentRunaway,
    PURPOSE_LIMIT,
)
from test_execution_retrieval import setup


def chunks(raw, name="get_document_chunks", width=31, index=0):
    for offset in range(0, len(raw), width):
        yield AIMessageChunk(
            content="",
            tool_call_chunks=[
                dict(
                    index=index,
                    name=name if offset == 0 else None,
                    id=f"call_{index}" if offset == 0 else None,
                    args=raw[offset : offset + width],
                )
            ],
        )


@pytest.mark.parametrize("char", ["a", "核", "🙂", '"', "\\", "\n"])
@pytest.mark.parametrize("width", [1, 31, 65536])
def test_long_purpose_is_bounded_without_changing_schema(char, width):
    # Search permits long queries; only its purpose value has a safety bound.
    raw = json.dumps(
        {"query": "normal", "purpose": char * (PURPOSE_LIMIT + 1)}, ensure_ascii=True
    )[:-2]
    guard = ToolArgumentGuard()
    with pytest.raises(ToolArgumentRunaway) as exc:
        for chunk in chunks(raw, name="search", width=width):
            guard.add_chunk(chunk)
    assert exc.value.diagnostics["tool_stream_issue"] == "purpose_too_long"
    assert exc.value.diagnostics["observed_characters"] == PURPOSE_LIMIT + 1


@pytest.mark.parametrize("name", ["get_document_chunks", "parallel"])
@pytest.mark.parametrize("white", [" ", "\t", "\r\n"])
def test_outside_whitespace_only(name, white):
    raw = '{"purpose":"already finished"' + white * 2048
    with pytest.raises(ToolArgumentRunaway) as exc:
        for chunk in chunks(raw, name=name, width=19):
            # Maintain lexer across transport boundaries.
            if "guard" not in locals():
                guard = ToolArgumentGuard()
            guard.add_chunk(chunk)
    assert exc.value.diagnostics["tool_stream_issue"] == "tool_json_whitespace"


def test_queries_notes_quotes_and_public_answers_not_truncated():
    guard = ToolArgumentGuard()
    values = [
        ("search", {"query": " " * 20000 + "x" * 30000, "purpose": "核查原文说明。"}),
        (
            "library_retrieve",
            {
                "query": "x" * 50000,
                "per_paper": {"purpose": "x" * 50000},
                "purpose": "核查",
            },
        ),
        (
            "record_findings",
            {
                "reading_notes": [
                    {"summary": "x" * 100000, "quotes": {"chunk": " " * 10000}}
                ]
            },
        ),
    ]
    for index, (name, args) in enumerate(values):
        for chunk in chunks(json.dumps(args), name=name, index=index, width=500):
            guard.add_chunk(chunk)
    guard.add_chunk(AIMessageChunk(content="RESEARCH_COMPLETE: " + "x" * 100000))


def test_interleaved_calls_and_split_name_are_independent():
    guard = ToolArgumentGuard()
    a = list(chunks('{"purpose":"first"}' + (" " * 1200), width=13, index=0))
    b = list(chunks('{"purpose":"second"}' + (" " * 1200), width=13, index=1))
    for pair in zip(a, b):
        for chunk in pair:
            guard.add_chunk(chunk)
    guard = ToolArgumentGuard()
    guard.add_chunk(
        AIMessageChunk(
            content="",
            tool_call_chunks=[
                dict(index=0, name="get_document_", id="x", args='{"purpose":"ok"')
            ],
        )
    )
    with pytest.raises(ToolArgumentRunaway):
        guard.add_chunk(
            AIMessageChunk(
                content="",
                tool_call_chunks=[dict(index=0, name="chunks", args=" " * 2048)],
            )
        )


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("bad_attempts", [1, 2, 3])
def test_guard_shares_bounded_retry_and_closes_stream(
    tmp_path, streaming, bad_attempts
):
    cfg, store, task, safety = setup(tmp_path)
    seen = []
    closed = []
    raw = '{"purpose":"ok"' + (" " * 3000)

    class Model:
        def bind(self, **options):
            assert options.get("parallel_tool_calls") is not False
            return self

        def stream(self, messages):
            seen.append(messages)
            try:
                if len(seen) <= bad_attempts:
                    yield from chunks(raw, width=37)
                    raise AssertionError("runaway tail must not be consumed")
                yield AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        dict(index=0, id="ok", name="search", args='{"query":"正常"}')
                    ],
                    response_metadata={"finish_reason": "tool_calls"},
                )
            finally:
                closed.append(1)

        def invoke(self, messages):
            seen.append(messages)
            if len(seen) <= bad_attempts:
                return AIMessage(
                    content=[
                        dict(
                            type="function_call",
                            name="get_document_chunks",
                            arguments=raw,
                        )
                    ],
                    invalid_tool_calls=[
                        dict(
                            name="get_document_chunks",
                            id="bad",
                            args=raw,
                            error="invalid",
                        )
                    ],
                    response_metadata={"finish_reason": "tool_calls"},
                )
            return AIMessage(
                content="",
                tool_calls=[dict(name="search", id="ok", args={"query": "正常"})],
            )

    token = (
        active_turn.set(
            SimpleNamespace(
                task_id=task,
                cancelled=threading.Event(),
                on_delta=lambda text: pytest.fail("no public content"),
            )
        )
        if streaming
        else None
    )
    try:
        if bad_attempts == 3:
            with pytest.raises(ToolArgumentRunaway):
                safety.invoke(Model(), [HumanMessage(content="question")])
        else:
            assert (
                safety.invoke(Model(), [HumanMessage(content="question")]).tool_calls[
                    0
                ]["id"]
                == "ok"
            )
    finally:
        if token is not None:
            active_turn.reset(token)
    assert len(seen) == min(bad_attempts + 1, 3)
    assert store.get_task(task)["tool_calls"] == 0
    assert all(raw not in str(messages) for messages in seen)
    assert len(closed) == len(seen) if streaming else True
    assert safety.time_limit_seconds == cfg.time_limit_seconds


def test_cancellation_prevents_retry(tmp_path):
    _, _, task, safety = setup(tmp_path)
    cancel = threading.Event()
    seen = []

    class Model:
        def bind(self, **options):
            return self

        def stream(self, messages):
            seen.append(1)
            try:
                yield from chunks('{"purpose":"ok"' + (" " * 3000))
            finally:
                cancel.set()

    token = active_turn.set(
        SimpleNamespace(task_id=task, cancelled=cancel, on_delta=lambda _: None)
    )
    try:
        with pytest.raises(TurnCancelled):
            safety.invoke(Model(), [HumanMessage(content="q")])
    finally:
        active_turn.reset(token)
    assert len(seen) == 1
