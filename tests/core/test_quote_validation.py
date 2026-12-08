"""Quote accuracy, independent summary acceptance, and the actual failed batch."""

import pytest

from test_evidence_workflow import Corpus, review
from test_execution_retrieval import setup
from thesis_research.records import ResearchRecords, QuoteValidationError


def prepare(tmp_path, text, end=None):
    _, store, task, safety = setup(tmp_path)
    rag = Corpus()
    row = rag.rows[0]
    row.update(text=text, normalized_text=text)
    records = ResearchRecords(safety, rag)
    review(safety, records, "original", row, end=end)
    item = dict(
        claim="作者讨论这一叙事现象，与当前问题有关。",
        nature="direct_author_statement",
        source_chunk_ids=[row["chunk_id"]],
    )
    return records, row, item, store, task, safety


@pytest.mark.parametrize(
    "original,quote,method",
    [
        ("消解精英意识，颠覆既有叙事模式", "消解精英意识，颠覆既有叙事模式", "exact"),
        (
            "消解精英意识\u0082颠覆既有叙事模式",
            "消解精英意识 颠覆既有叙事模式",
            "format_normalized",
        ),
        (
            "消解精英意识\n\n颠覆既有叙事模式",
            "消解精英意识颠覆既有叙事模式",
            "format_normalized",
        ),
        ("文学\t\u3000研究， 叙事分析", "文学研究，叙事分析", "format_normalized"),
        ("English\r\n  words", "English words", "format_normalized"),
        (
            "《四十一炮》、 《生死疲劳》",
            "《四十一炮》、《生死疲劳》",
            "format_normalized",
        ),
    ],
)
def test_exact_and_conservative_format_matching(tmp_path, original, quote, method):
    text = "开头。" + original + "。结束。"
    records, row, item, store, task, _ = prepare(tmp_path, text)
    item["quotes"] = {row["chunk_id"]: quote}
    result = records.submit([item])
    assert len(result["accepted"]) == 1 and not result["rejected"]
    assert result["quote_results"][0]["match_method"] == method
    finding = next(iter(records.snapshot()["findings"].values()))
    validated = finding["verified_quotes"][0]
    assert validated["original_text"] == original
    assert validated["submitted_text"] == quote
    assert validated["text_range"] == [3, 3 + len(original)]
    assert text[slice(*validated["text_range"])] == validated["original_text"]
    assert row["normalized_text"] == text
    assert len(store.evidence(task)) == 1


@pytest.mark.parametrize(
    "original,quote",
    [
        ("消解精英意识\u0082颠覆既有叙事模式", "消解精英意识 改变既有叙事模式"),
        ("消解精英意识，颠覆既有叙事模式", "消解精英意识 颠覆既有叙事模式"),
        ("研究并非如此", "研究如此"),
        ("年份2011", "年份2012"),
        ("an other example", "another example"),
        ("12 34", "1234"),
        ("甲\u0083乙", "甲 乙"),
        ("甲\u200b乙", "甲乙"),
    ],
)
def test_changes_are_rejected_as_quotes_but_summary_is_saved(tmp_path, original, quote):
    records, row, item, store, task, _ = prepare(tmp_path, original)
    with pytest.raises(QuoteValidationError):
        records.source_ranges(row["chunk_id"], quote)
    result = records.submit([item | {"quotes": {row["chunk_id"]: quote}}])
    assert len(result["accepted"]) == 1 and not result["rejected"]
    rejection = result["quote_results"][0]
    assert rejection["status"] == "rejected" and rejection["code"] == "quote_mismatch"
    finding = next(iter(records.snapshot()["findings"].values()))
    assert finding["claim"] == item["claim"] and "verified_quotes" not in finding
    assert len(store.evidence(task)) == 1


def test_ambiguous_and_undelivered_quotes_are_not_verified(tmp_path):
    records, row, item, _, _, _ = prepare(
        tmp_path, "甲 乙，甲\n乙。尚未交付的后半段", end=8
    )
    cid = row["chunk_id"]
    for quote in ["甲乙", "尚未交付的后半段"]:
        result = records.submit([item | {"quotes": {cid: quote}}])
        assert result["quote_results"][0]["status"] == "rejected"
    assert not next(iter(records.snapshot()["findings"].values())).get(
        "verified_quotes"
    )
    # Normalization must never join separate delivered ranges across missing text.
    with records.store.connect() as conn:
        conn.execute("DELETE FROM task_deliveries WHERE task_id=?", (records.task,))
        conn.executemany(
            "INSERT INTO task_deliveries VALUES(?,?,?,?,?)",
            [(records.task, cid, 0, 1, 0), (records.task, cid, 2, 3, 0)],
        )
    with pytest.raises(QuoteValidationError):
        records.source_ranges(cid, "甲乙")


def test_mixed_batch_and_idempotent_quote_correction(tmp_path):
    records, row, item, store, task, safety = prepare(
        tmp_path, "甲颠覆旧模式。乙提出新问题。"
    )
    cid = row["chunk_id"]
    batch = [
        item | {"quotes": {cid: "甲改变旧模式"}},
        item | {"claim": "第二条合法概括", "quotes": {cid: "乙提出新问题"}},
        item
        | {
            "claim": "没有交付来源",
            "source_chunk_ids": [records.rag.rows[1]["chunk_id"]],
        },
        item | {"claim": "不存在的来源", "source_chunk_ids": ["missing"]},
        item | {"claim": "性质错误", "nature": "invented"},
        item | {"claim": "伪造引文来源", "quotes": {"missing": "伪造"}},
    ]
    result = records.submit(batch)
    assert [r["index"] for r in result["accepted"]] == [0, 1, 5]
    assert [r["index"] for r in result["rejected"]] == [2, 3, 4]
    assert [
        r["index"] for r in result["quote_results"] if r["status"] == "rejected"
    ] == [0, 5]
    assert len(store.evidence(task)) == 3
    before = records.snapshot()
    safety.update(no_progress=7, failed_rounds=2)
    repeated = records.submit(batch)
    assert not repeated["accepted"] and len(repeated["duplicates"]) == 3
    assert records.snapshot() == before and len(store.evidence(task)) == 3
    assert safety.state()["no_progress"] == 7 and safety.state()["failed_rounds"] == 2
    fid = result["accepted"][0]["finding_id"]
    corrected = item | {"finding_id": fid, "quotes": {cid: "甲颠覆旧模式"}}
    assert records.submit([corrected])["quote_results"][0]["status"] == "verified"
    assert (
        records.snapshot()["findings"][fid]["verified_quotes"][0]["original_text"]
        == "甲颠覆旧模式"
    )
    assert len(store.evidence(task)) == 3 and safety.state()["no_progress"] == 7
    before = records.snapshot()
    assert records.submit([corrected])["duplicates"]
    assert records.snapshot() == before


@pytest.mark.parametrize("quotes", [None, [], "wrong type", {"bad": "text"}])
def test_malformed_optional_quotes_do_not_drop_valid_summary(tmp_path, quotes):
    records, _, item, _, _, _ = prepare(tmp_path, "作者讨论文学。")
    result = records.submit([item | {"quotes": quotes}])
    assert result["accepted"] and result["quote_results"][0]["status"] == "rejected"


# Production incident fixture intentionally excluded from distribution.
