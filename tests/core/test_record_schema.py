"""Wire schema compatibility must not replace per-record research validation."""

import copy
import json

import jsonschema
import pytest
import tiktoken
from langchain_core.utils.function_calling import convert_to_openai_tool

from thesis_research.agent import ResearchAgent
from thesis_research.paper_evidence import PaperEvidence
from thesis_research.record_schema import RECORD_FINDINGS_SCHEMA, record_items
from thesis_research.records import ResearchRecords
from test_evidence_workflow import Corpus, review
from test_execution_retrieval import setup


def make_tool(tmp_path):
    cfg, store, task, safety = setup(tmp_path)
    rag = Corpus()
    records = ResearchRecords(safety, rag)
    notes = PaperEvidence(safety, rag, tiktoken.get_encoding("cl100k_base"))
    agent = ResearchAgent(cfg, rag, store, model=object())
    agent.records, agent.paper_evidence = records, notes
    tool = next(t for t in agent._tools(task, 0) if t.name == "record_findings")
    row = rag.rows[0]
    review(safety, records, "read", row)
    return tool, records, notes, row


def call(tool, **groups):
    return json.loads(tool.invoke(groups))


def assert_strict(node):
    if "anyOf" in node:
        for branch in node["anyOf"]:
            assert_strict(branch)
        return
    assert "type" in node
    if node["type"] == "object":
        assert node["additionalProperties"] is False
        assert set(node["required"]) == set(node["properties"])
        for child in node["properties"].values():
            assert_strict(child)
    elif node["type"] == "array":
        assert_strict(node["items"])


def strict_item(group, values):
    item = RECORD_FINDINGS_SCHEMA["properties"][group]["anyOf"][0]["items"]
    return {key: values.get(key) for key in item["properties"]}


def strict_payload(**groups):
    return {key: groups.get(key) for key in RECORD_FINDINGS_SCHEMA["properties"]}


def test_real_tool_definition_is_strict_compatible_and_conversion_does_not_mutate(
    tmp_path,
):
    tool, *_ = make_tool(tmp_path)
    before = copy.deepcopy(RECORD_FINDINGS_SCHEMA)
    schema = convert_to_openai_tool(tool, strict=True)
    assert schema["function"]["strict"] is True
    assert_strict(schema["function"]["parameters"])
    jsonschema.Draft202012Validator.check_schema(schema["function"]["parameters"])
    assert RECORD_FINDINGS_SCHEMA == before
    assert schema == convert_to_openai_tool(tool, strict=True)
    assert "quotes 使用 [{source_chunk_id,text}]" in schema["function"]["description"]


@pytest.mark.parametrize("wire_quotes", [False, True])
def test_quotes_findings_and_notes_preserve_legacy_validation_and_deduplication(
    tmp_path, wire_quotes
):
    tool, records, notes, row = make_tool(tmp_path)
    cid, quote = row["chunk_id"], row["text"][:20]
    quotes = [{"source_chunk_id": cid, "text": quote}] if wire_quotes else {cid: quote}
    finding = dict(
        claim="作者讨论叙事修辞",
        nature="direct_author_statement",
        source_chunk_ids=[cid],
        quotes=quotes,
    )
    note = dict(summary="原文叙事修辞批次摘要", source_chunk_ids=[cid], quotes=quotes)
    payload = (
        strict_payload(
            findings=[strict_item("findings", finding)],
            reading_notes=[strict_item("reading_notes", note)],
        )
        if wire_quotes
        else dict(findings=[finding], reading_notes=[note])
    )
    if wire_quotes:
        jsonschema.validate(payload, RECORD_FINDINGS_SCHEMA)
    before = copy.deepcopy(payload)
    result = json.loads(tool.invoke(payload))
    assert {entry["group"] for entry in result["accepted"]} == {
        "findings",
        "reading_notes",
    }
    stored = next(iter(records.snapshot()["findings"].values()))
    assert stored["verified_quotes"][0]["original_text"] == quote
    assert notes.saved_notes()[0]["excerpts"][0]["text"] == quote
    assert payload == before
    repeated = json.loads(tool.invoke(payload))
    assert len(repeated["duplicates"]) == 2
    assert not repeated["accepted"] and not repeated["rejected"]


def test_bad_entries_do_not_reject_good_entries_in_any_group(tmp_path):
    tool, records, notes, row = make_tool(tmp_path)
    cid = row["chunk_id"]
    finding = dict(claim="有效发现", nature="agent_inference", source_chunk_ids=[cid])
    note = dict(summary="有效阅读摘要", source_chunk_ids=[cid])
    result = call(
        tool,
        findings=[None, finding],
        chunk_reviews=["bad", dict(source_chunk_id=cid, outcome="reread")],
        issues=[1, {"question": "后续需要核对的事实"}],
        reading_notes=[None, note],
    )
    assert {entry["group"] for entry in result["accepted"]} >= {
        "findings",
        "issues",
        "reading_notes",
    }
    assert {entry["group"] for entry in result["rejected"]} == {
        "findings",
        "chunk_reviews",
        "issues",
        "reading_notes",
    }
    assert all(entry["index"] == 0 for entry in result["rejected"])
    assert (
        len(records.snapshot()["findings"])
        == len(records.snapshot()["issues"])
        == len(notes.saved_notes())
        == 1
    )


def test_strict_null_issue_update_keeps_omitted_existing_fields(tmp_path):
    tool, records, _, row = make_tool(tmp_path)
    created = call(
        tool,
        issues=[
            dict(
                question="需要补足的证据",
                status="deferred",
                importance="essential",
                affects="理论判断",
                limitation="当前缺少证据",
                kind="evidence",
                document_id=row["document_id"],
            )
        ],
    )
    iid = created["accepted"][0]["issue_id"]
    previous = copy.deepcopy(records.snapshot()["issues"][iid])
    update = strict_item("issues", {"issue_id": iid, "question": "调整后的待核实问题"})
    payload = strict_payload(issues=[update])
    jsonschema.validate(payload, RECORD_FINDINGS_SCHEMA)
    result = json.loads(tool.invoke(payload))
    assert result["accepted"] and not result["rejected"]
    current = records.snapshot()["issues"][iid]
    assert current["question"] == "调整后的待核实问题"
    for field in ["status", "importance", "affects", "limitation", "document_id"]:
        assert current[field] == previous[field]


def test_strict_finding_revision_preserves_prior_quotes(tmp_path):
    tool, records, _, row = make_tool(tmp_path)
    cid = row["chunk_id"]
    finding = dict(
        claim="原发现",
        nature="agent_inference",
        source_chunk_ids=[cid],
        quotes={cid: row["text"][:20]},
        status="supported",
    )
    fid = call(tool, findings=[finding])["accepted"][0]["finding_id"]
    update = strict_item(
        "findings",
        dict(
            claim="修正后的发现",
            nature="direct_author_statement",
            source_chunk_ids=[cid],
            finding_id=fid,
            status="revised",
            revision_reason="重新核对原文后修正",
            quotes=[],
        ),
    )
    result = call(tool, findings=[update])
    assert not result["rejected"]
    stored = records.snapshot()["findings"][fid]
    assert (
        stored["status"] == "revised"
        and stored["revision_reason"] == "重新核对原文后修正"
    )
    assert stored["verified_quotes"][0]["original_text"] == row["text"][:20]


@pytest.mark.parametrize(
    "bad_quotes",
    [
        [{"source_chunk_id": "a"}],
        [{"source_chunk_id": "a", "text": "x"}, {"source_chunk_id": "a", "text": "y"}],
        [None],
        [{"source_chunk_id": "a", "text": "x", "extra": 1}],
    ],
)
def test_invalid_quote_pairs_rejected_without_silent_truncation_or_batch_loss(
    tmp_path, bad_quotes
):
    tool, records, notes, row = make_tool(tmp_path)
    finding = dict(
        claim="概括仍可保存",
        nature="agent_inference",
        source_chunk_ids=[row["chunk_id"]],
        quotes=bad_quotes,
    )
    note = dict(
        summary="带错误引文的笔记",
        source_chunk_ids=[row["chunk_id"]],
        quotes=bad_quotes,
    )
    good_note = dict(summary="正常笔记", source_chunk_ids=[row["chunk_id"]])
    result = call(tool, findings=[finding], reading_notes=[note, good_note])
    assert result["accepted"]
    assert any(r["code"] == "invalid_quotes" for r in result["quote_results"])
    assert (
        result["rejected"][0]["group"] == "reading_notes"
        and result["rejected"][0]["index"] == 0
    )
    assert len(notes.saved_notes()) == 1
    assert not next(iter(records.snapshot()["findings"].values())).get(
        "verified_quotes"
    )


def test_scalar_group_rejected_before_any_record_write(tmp_path):
    tool, records, _, row = make_tool(tmp_path)
    with pytest.raises(ValueError, match="记录分组"):
        call(
            tool,
            findings=[
                dict(
                    claim="不得部分写入",
                    nature="agent_inference",
                    source_chunk_ids=[row["chunk_id"]],
                )
            ],
            reading_notes="bad",
        )
    assert not records.snapshot()["findings"]


def test_normalizer_never_changes_input_or_swallows_malformed_entries():
    value = [
        {"issue_id": None, "quotes": [{"source_chunk_id": "c", "text": "quote"}]},
        False,
    ]
    before = copy.deepcopy(value)
    assert record_items(value) == [{"quotes": {"c": "quote"}}, False]
    assert value == before
