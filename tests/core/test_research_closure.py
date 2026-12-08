import json

import pytest
from langchain_core.messages import AIMessage

from test_evidence_workflow import Corpus, review
from test_execution_retrieval import setup
from test_research import last_tool_content
from thesis_research.agent import ResearchAgent
from thesis_research.records import ResearchRecords


def tool(name, args, call_id):
    return AIMessage(content="", tool_calls=[dict(name=name, args=args, id=call_id)])


@pytest.mark.parametrize(
    "case, question, importance, limitation",
    [
        (
            "definition",
            "这个概念的原始定义是什么",
            "supplementary",
            "后续接受史仍待核实。",
        ),
        ("comparison", "这两种理论如何比较", "essential", "目前只有第一种理论的原文。"),
        (
            "existence",
            "是否有文献提出这一特定命题",
            "essential",
            "本轮核查未找到可以确认这一命题的文献。",
        ),
        (
            "close_reading",
            "请细读这篇文章的论证",
            "essential",
            "后续章节的反例仍待核实。",
        ),
    ],
)
def test_evidence_gap_review_and_qualified_answer(
    tmp_path, case, question, importance, limitation
):
    cfg, store, tid, safety = setup(tmp_path)
    corpus = Corpus()
    doc = corpus.rows[0]["document_id"]

    class Model:
        step = 0
        issue = None

        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.step += 1
            if self.step == 1:
                return tool(
                    "record_findings",
                    {
                        "issues": [
                            dict(
                                question=question,
                                importance=importance,
                                kind="existence" if case == "existence" else "evidence",
                                affects="结论可以覆盖的范围",
                            )
                        ]
                    },
                    "gap",
                )
            if self.step == 2:
                self.issue = json.loads(last_tool_content(messages))["accepted"][0][
                    "issue_id"
                ]
                return tool(
                    "search",
                    {"query": "理论证据", "top_k": 1, "issue_id": self.issue},
                    "first",
                )
            if self.step == 3:
                return tool(
                    "record_findings",
                    {
                        "chunk_reviews": [
                            dict(
                                source_chunk_id=corpus.rows[0]["chunk_id"],
                                outcome="insufficient",
                            )
                        ]
                    },
                    "review",
                )
            if self.step == 4:
                return tool(
                    "get_document_chunks",
                    {
                        "document_id": doc,
                        "start": 1,
                        "limit": 1,
                        "issue_id": self.issue,
                    },
                    "second",
                )
            if self.step == 5:
                return tool(
                    "record_findings",
                    {
                        "chunk_reviews": [
                            dict(
                                source_chunk_id=corpus.rows[1]["chunk_id"],
                                outcome="insufficient",
                            )
                        ]
                    },
                    "review_again",
                )
            assert any(
                '"review_now": true' in m.content
                for m in messages
                if m.type == "human"
                and m.content.startswith("研究记录新增或修订（资料）：")
            )
            if case == "close_reading" and self.step == 6:
                return tool(
                    "get_document_chunks",
                    {
                        "document_id": doc,
                        "start": 2,
                        "limit": 1,
                        "issue_id": self.issue,
                    },
                    "new_section",
                )
            final = dict(
                answer="RESEARCH_COMPLETE: 归纳已核实部分。",
                issues=[
                    dict(issue_id=self.issue, status="deferred", limitation=limitation)
                ],
            )
            if case == "close_reading":
                final["chunk_reviews"] = [
                    dict(
                        source_chunk_id=corpus.rows[2]["chunk_id"],
                        outcome="insufficient",
                    )
                ]
            return AIMessage(content=json.dumps(final, ensure_ascii=False))

    result = ResearchAgent(cfg, corpus, store, model=Model()).run(tid, question)
    assert result["status"] == "completed"
    assert limitation in result["result"]
    assert len(store.read_ids(tid)) == (3 if case == "close_reading" else 2)
    assert safety.state()["model_calls"] < cfg.model_call_limit
    records = ResearchRecords(safety, corpus)
    issue_id, item = next(iter(records.snapshot()["issues"].items()))
    assert item["importance"] == importance and item["status"] == "deferred"
    assert records.submit(issues=[{"issue_id": issue_id, "status": "open"}])["rejected"]


def test_only_linking_evidence_from_the_attempt_advances_gap(tmp_path):
    _, _, _, safety = setup(tmp_path)
    corpus = Corpus()
    records = ResearchRecords(safety, corpus)
    item = records.submit(
        issues=[
            dict(
                question="两种理论的证据差异",
                importance="essential",
                affects="理论比较",
            )
        ]
    )
    issue = item["accepted"][0]["issue_id"]
    for call, row in zip(("other", "target"), corpus.rows[:2], strict=True):
        review(safety, records, call, row)
        if call == "target":
            records.note_issue_attempt(issue, call, "定向取证")
        result = records.submit(
            findings=[
                dict(
                    claim=f"发现 {call}",
                    nature="direct_author_statement",
                    source_chunk_ids=[row["chunk_id"]],
                )
            ]
        )
        if call == "other":
            unrelated = result["accepted"][0]["finding_id"]
        else:
            relevant = result["accepted"][0]["finding_id"]
    records.submit(issues=[dict(issue_id=issue, finding_id=unrelated)])
    assert "evidence_checkpoint" not in records.snapshot()["issues"][issue]
    records.submit(issues=[dict(issue_id=issue, finding_id=relevant)])
    checkpoint = records.snapshot()["issues"][issue]["evidence_checkpoint"]
    assert not records.issue_attempts(issue, checkpoint)


def test_existence_resolution_requires_a_scope_note(tmp_path):
    _, _, _, safety = setup(tmp_path)
    corpus = Corpus()
    records = ResearchRecords(safety, corpus)
    gap = records.submit(
        issues=[dict(question="是否有文献直接讨论这一命题", kind="existence")]
    )
    issue = gap["accepted"][0]["issue_id"]
    review(safety, records, "source", corpus.rows[0])
    saved = records.submit(
        findings=[
            dict(
                claim="一条实例",
                nature="direct_author_statement",
                source_chunk_ids=[corpus.rows[0]["chunk_id"]],
            )
        ]
    )
    resolution = dict(
        issue_id=issue, status="resolved", finding_id=saved["accepted"][0]["finding_id"]
    )
    assert records.submit(issues=[resolution])["rejected"]
    assert records.submit(
        issues=[resolution | {"limitation": "仅确认这一篇所述的单个实例。"}]
    )["accepted"]
