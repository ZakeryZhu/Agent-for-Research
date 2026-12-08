import json

import pytest
from langchain_core.messages import AIMessage

from test_evidence_workflow import Corpus, review
from test_execution_retrieval import setup
from test_research import human_text, last_tool_content
from thesis_research.agent import ResearchAgent
from thesis_research.records import ResearchRecords
from thesis_research.safety import SafetyStop, TaskSafety


def test_unreviewed_rereads_cannot_freeze_safety_or_forge_processed_state(tmp_path):
    cfg, store, task, safety = setup(tmp_path)
    corpus = Corpus()
    records = ResearchRecords(safety, corpus)
    for i in range(21):
        review(safety, records, str(i), corpus.rows[0])
        records.settle()
        if i == 9:
            safety = TaskSafety(cfg, store, task)
            records = ResearchRecords(safety, corpus)
    assert safety.state()["no_progress"] == 20
    assert records.metrics()["provided"] == 1
    assert records.metrics()["processed"] == 0
    assert len(records.pending()) == 1
    with pytest.raises(SafetyStop, match="no_progress"):
        safety.check()


def test_finding_credit_after_delivery_settlement_is_once_only(tmp_path):
    _, store, task, safety = setup(tmp_path)
    corpus = Corpus()
    records = ResearchRecords(safety, corpus)
    for i in range(3):
        review(safety, records, str(i), corpus.rows[i])
        records.settle()
    assert safety.state()["no_progress"] == 0
    finding = dict(
        claim="作者讨论文学功能",
        nature="direct_author_statement",
        source_chunk_ids=[corpus.rows[0]["chunk_id"]],
    )
    assert records.submit([finding])["accepted"]
    assert safety.state()["no_progress"] == 0
    assert len(records.pending()) == 2  # Other sources need no administrative review.
    review(safety, records, "again", corpus.rows[0])
    records.settle()
    assert safety.state()["no_progress"] == 1
    assert records.submit([finding])["duplicates"]
    # A renamed claim on the same already-credited material does not reset counting.
    records.submit([finding | {"claim": "换个说法重复记录文学功能"}])
    records.submit(issues=[{"question": "另一个待查问题"}])
    assert safety.state()["no_progress"] == 1
    assert len(store.evidence(task)) == 2


def test_reread_appends_without_rewriting_previous_delivered_body(tmp_path):
    cfg, store, task, safety = setup(tmp_path)
    corpus = Corpus()
    source, unrelated = corpus.rows[:2]

    class Model:
        step = 0

        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.step += 1
            if self.step == 1:
                return AIMessage(
                    content="",
                    tool_calls=[
                        dict(name="search", id="s", args={"query": "修辞", "top_k": 2})
                    ],
                )
            if self.step == 2:
                assert unrelated["text"] in last_tool_content(messages)
                return AIMessage(
                    content="",
                    tool_calls=[
                        dict(
                            name="get_chunk",
                            id="r",
                            args={
                                "chunk_id": source["chunk_id"],
                                "purpose": "重新核对这一段对理论的解释",
                            },
                        )
                    ],
                )
            combined = "\n".join(str(m.content) for m in messages)
            assert combined.count(source["text"]) == 2
            assert (
                unrelated["text"] in combined
            )  # No note exists; don't erase usable context merely because another chunk is reread.
            assert (
                unrelated["chunk_id"] in combined
            )  # Recoverable read history retained.
            assert "上一轮问的是修辞原型" not in human_text(
                messages
            )  # Old synthesized Memory context is no longer injected.
            assert (
                json.loads(last_tool_content(messages))["items"][0]["text"]
                == source["text"]
            )
            assert "review_required" not in combined
            return AIMessage(
                content=f"RESEARCH_COMPLETE: 说明性示例：以月亮说明团圆联想。\nSOURCES: {source['chunk_id']}"
            )

    result = ResearchAgent(cfg, corpus, store, model=Model()).run(
        task,
        "还是没懂，举个例子",
        context={"text": "上一轮问的是修辞原型", "source_chunk_ids": []},
    )
    assert result["status"] == "completed"
    assert not store.evidence(task)
    traces = [e["details"] for e in store.events(task) if e["action"] == "模型输入组成"]
    assert traces[-1]["context_layout"] == "append_only_v2"
    assert traces[-1]["repeated_body"] > 0


def test_optional_assessment_does_not_delay_gap_review(tmp_path):
    _, _, _, safety = setup(tmp_path)
    corpus = Corpus()
    records = ResearchRecords(safety, corpus)
    issue = records.submit(
        issues=[
            dict(question="两种理论的区别", importance="essential", affects="理论比较")
        ]
    )["accepted"][0]["issue_id"]
    for i in range(2):
        review(safety, records, str(i), corpus.rows[i])
        records.note_issue_attempt(issue, str(i), "定向阅读")
        records.settle()
    assert '"review_now": true' in records.context("比较理论", records.snapshot())
    assert records.metrics()["processed"] == 0
