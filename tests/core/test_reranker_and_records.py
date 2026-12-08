from dataclasses import replace
import time

import httpx
import pytest

from test_evidence_workflow import Corpus, review
from test_execution_retrieval import setup
from thesis_research.records import ResearchRecords
from thesis_research.rerank import MODEL, RerankError, SiliconFlowReranker, parse_scores
from thesis_research.safety import FinalizeRequired, TaskSafety
from thesis_research.ui import display_status


def test_accept_valid_chunk_id_and_reject_undelivered_or_out_of_range(tmp_path):
    _, store, task, safety = setup(tmp_path)
    rag = Corpus()
    a, b, c = rag.rows[:3]
    records = ResearchRecords(safety, rag)
    review(safety, records, "a", a, end=30)
    review(safety, records, "b", b)
    claim = dict(claim="有出处的叙事发现", nature="direct_author_statement")
    item = claim | {
        "source_chunk_ids": [a["chunk_id"]],
        "quotes": {a["chunk_id"]: a["text"][:15]},
    }
    result = records.submit(
        [
            item,
            claim | {"source_chunk_ids": [c["chunk_id"]]},
            item | {"quotes": {a["chunk_id"]: a["text"][26:60]}},
            item | {"source_chunk_ids": ["missing"], "quotes": {}},
        ]
    )
    assert len(result["accepted"]) == 1
    assert [e["index"] for e in result["rejected"]] == [1, 3]
    assert result["duplicates"][0]["index"] == 2
    assert [
        e["index"] for e in result["quote_results"] if e["status"] == "rejected"
    ] == [2]
    assert list(records.pending()) == ["b"]
    assert len(store.evidence(task)) == 1
    assert records.submit([item])["duplicates"] == result["accepted"]


def test_exact_request_cache_and_rerank_usage(tmp_path):
    cfg, store, task, _ = setup(tmp_path)
    safety = TaskSafety(replace(cfg, rerank_api_key="test"), store, task)
    calls = []

    def post(url, **kwargs):
        calls.append(kwargs["content"])
        return httpx.Response(
            200,
            json={
                "results": [
                    {"index": 1, "relevance_score": 0.9},
                    {"index": 0, "relevance_score": 0.1},
                ],
                "meta": {
                    "tokens": {"input_tokens": 162, "output_tokens": 0},
                    "billed_units": {"input_tokens": 162},
                },
            },
        )

    client = SiliconFlowReranker(safety, post)
    deadline = time.monotonic() + 5
    assert client.request("q", ["a", "b"], deadline) == [0.1, 0.9]
    client.request("q", ["a", "b"], deadline)
    assert len(calls) == 1 and MODEL.encode() in calls[0]
    client.request("new query", ["a", "b"], deadline)
    client.request("q", ["a", "changed"], deadline)
    assert (
        len(calls) == 3
        and safety.state()["rerank_api_calls"] == 3
        and safety.state()["tokens"] == 486
    )
    safety.update(model_calls=99)
    with pytest.raises(FinalizeRequired):
        client.request("new", ["a", "b"], deadline)
    assert len(calls) == 3


def test_api_retry_counts_unknown_and_401_is_not_retried(tmp_path, monkeypatch):
    monkeypatch.setattr("thesis_research.rerank.time.sleep", lambda _: None)
    cfg, store, task, _ = setup(tmp_path)
    safety = TaskSafety(replace(cfg, rerank_api_key="test"), store, task)
    responses = iter([429, 401])
    client = SiliconFlowReranker(
        safety,
        lambda *a, **k: httpx.Response(
            next(responses), headers={"x-siliconcloud-trace-id": "trace"}
        ),
    )
    with pytest.raises(RerankError, match="http_401") as error:
        client.request("q", ["a", "b"], time.monotonic() + 5)
    assert error.value.trace_id == "trace"
    assert (
        safety.state()["rerank_api_calls"] == 2 and safety.state()["unknown_tokens"] > 0
    )
    with pytest.raises(RerankError, match="missing_result_index"):
        parse_scores([{"index": 0, "relevance_score": 0.5}], 2)
    with pytest.raises(RerankError, match="invalid_result_index"):
        parse_scores([{"index": 0, "relevance_score": 0.5}] * 2, 2)


def test_legacy_tool_failure_is_displayed_with_real_reason():
    assert (
        display_status({"status": "budget_exhausted", "end_reason": "tool_failures"})
        == "工具错误（tool_failures）"
    )
    assert (
        display_status({"status": "budget_exhausted", "end_reason": "model_call_limit"})
        == "budget_exhausted"
    )
