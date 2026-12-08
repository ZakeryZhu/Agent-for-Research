"""A concrete reading purpose must survive an unusable optional issue ID."""

import json

import pytest
from langchain_core.messages import AIMessage

from test_evidence_workflow import Corpus, review
from test_execution_retrieval import setup
from test_research import last_tool_content
from thesis_research.agent import ResearchAgent
from thesis_research.records import ResearchRecords


PURPOSE = "通读第129-142页关于现代色彩观念确立的完整论述，包括印象主义色彩革命、传统到现代的转变、现代色彩观特征及传入中国"
UNSAVED_ISSUE = "modern_color_concept_establishment"


def attempts(store, task):
    with store.connect() as conn:
        return [
            tuple(row)
            for row in conn.execute(
                "SELECT issue_id,call_id FROM task_issue_attempts WHERE task_id=? ORDER BY call_id",
                (task,),
            )
        ]


def make_issue(records, safety, corpus, status):
    if status == "unknown":
        return UNSAVED_ISSUE
    issue = records.submit(issues=[{"question": "现代色彩观念如何确立"}])["accepted"][
        0
    ]["issue_id"]
    if status == "deferred":
        assert records.submit(
            issues=[
                {
                    "issue_id": issue,
                    "status": status,
                    "limitation": "前次尚未核实传播路径。",
                }
            ]
        )["accepted"]
    elif status == "resolved":
        review(safety, records, "previous-evidence", corpus.rows[0])
        finding = records.submit(
            findings=[
                {
                    "claim": "作者讨论叙事修辞的文学功能",
                    "nature": "direct_author_statement",
                    "source_chunk_ids": [corpus.rows[0]["chunk_id"]],
                }
            ]
        )["accepted"][0]["finding_id"]
        assert records.submit(
            issues=[{"issue_id": issue, "status": status, "finding_id": finding}]
        )["accepted"]
    return issue


@pytest.mark.parametrize("status", ["unknown", "deferred", "resolved"])
def test_concrete_purpose_does_not_reopen_or_bind_unusable_issue(tmp_path, status):
    _, store, task, safety = setup(tmp_path)
    corpus = Corpus()
    records = ResearchRecords(safety, corpus)
    issue = make_issue(records, safety, corpus, status)
    before = records.snapshot()

    assert records.validate_purpose(PURPOSE, issue) is None
    assert records.snapshot() == before
    assert attempts(store, task) == []


@pytest.mark.parametrize(
    "purpose",
    [None, "", "继续核实", "继续核实有关问题", "继续看看是否相关", "核实更多文献证据"],
)
def test_missing_issue_cannot_replace_a_specific_purpose(tmp_path, purpose):
    _, _, _, safety = setup(tmp_path)
    records = ResearchRecords(safety, Corpus())
    with pytest.raises(ValueError):
        records.validate_purpose(purpose, UNSAVED_ISSUE)


def test_open_issue_is_sufficient_without_redundant_purpose(tmp_path):
    _, _, _, safety = setup(tmp_path)
    corpus = Corpus()
    records = ResearchRecords(safety, corpus)
    issue = make_issue(records, safety, corpus, "open")
    assert records.validate_purpose("", issue) == issue
    assert records.validate_purpose(PURPOSE, issue) == issue


@pytest.mark.parametrize("status", ["unknown", "deferred", "resolved", "open"])
def test_actual_read_arguments_finish_without_fabricating_issue_attempts(
    tmp_path, status
):
    cfg, store, task, safety = setup(tmp_path)
    corpus = Corpus()
    document = "doc_c72411a8b60d29d9"
    # Synthetic corpus, but replay the failing tool's exact ID and arguments.
    corpus.rows = [
        row | {"document_id": document, "chunk_id": f"{document}_chunk_{index:04d}"}
        for index, row in enumerate(corpus.rows[:10])
    ]
    source = corpus.rows[0]
    records = ResearchRecords(safety, corpus)
    issue = make_issue(records, safety, corpus, status)
    before_issues = records.snapshot()["issues"]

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
                        {
                            "name": "search",
                            "id": "locate",
                            "args": {
                                "query": "现代色彩观念",
                                "top_k": 1,
                                "purpose": PURPOSE,
                            },
                        }
                    ],
                )
            if self.step == 2:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "get_document_chunks",
                            "id": "read",
                            "args": {
                                "document_id": document,
                                "limit": 15,
                                "purpose": PURPOSE,
                                "issue_id": issue,
                            },
                        }
                    ],
                )
            assert self.step == 3
            payload = json.loads(last_tool_content(messages))
            assert "error" not in payload
            assert len(payload["items"]) > 1
            assert payload["items"][0]["text"] == source["text"]
            return AIMessage(
                content=f"RESEARCH_COMPLETE: 作者讨论叙事修辞及其文学功能。\nSOURCES: {source['chunk_id']}"
            )

    model = Model()
    result = ResearchAgent(cfg, corpus, store, model=model).run(
        task, "现代色彩观念的确立涉及什么内容"
    )
    assert result["status"] == "completed"
    assert result["end_reason"] == "agent_finished"
    assert model.step == 3
    assert not [event for event in store.events(task) if event["action"] == "调用失败"]
    assert attempts(store, task) == ([(issue, "read")] if status == "open" else [])
    assert records.snapshot()["issues"] == before_issues
    assert UNSAVED_ISSUE not in records.snapshot()["issues"]


@pytest.mark.parametrize("status", ["unknown", "deferred", "open"])
def test_initial_discovery_only_tracks_real_open_issues(tmp_path, status):
    cfg, store, task, safety = setup(tmp_path)
    corpus = Corpus()
    records = ResearchRecords(safety, corpus)
    issue = make_issue(records, safety, corpus, status)
    source = corpus.rows[0]

    class Model:
        step = 0

        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.step += 1
            if self.step == 1:
                # Initial discovery has no prior body and permits an empty purpose.
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "search",
                            "id": "discover",
                            "args": {
                                "query": "现代色彩观念",
                                "top_k": 1,
                                "issue_id": issue,
                            },
                        }
                    ],
                )
            assert self.step == 2
            assert "error" not in json.loads(last_tool_content(messages))
            return AIMessage(
                content=f"RESEARCH_COMPLETE: 作者讨论叙事修辞及其文学功能。\nSOURCES: {source['chunk_id']}"
            )

    result = ResearchAgent(cfg, corpus, store, model=Model()).run(
        task, "解释作者的观点"
    )
    assert result["status"] == "completed"
    assert attempts(store, task) == ([(issue, "discover")] if status == "open" else [])


@pytest.mark.parametrize(
    "tool_name,id_field,error_fragment",
    [
        ("get_document_chunks", "document_id", "请先定位文献"),
        ("search_in_document", "document_id", "请先定位文献"),
        ("get_chunk", "chunk_id", "未知 Chunk ID"),
        ("get_neighbors", "chunk_id", "未知 Chunk ID"),
    ],
)
def test_specific_purpose_does_not_bypass_source_identity_checks(
    tmp_path, tool_name, id_field, error_fragment
):
    cfg, store, task, _ = setup(tmp_path)
    corpus = Corpus()
    source, unlocated = corpus.rows[0], corpus.rows[10]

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
                        {
                            "name": "search",
                            "id": "locate",
                            "args": {"query": "现代色彩观念", "top_k": 1},
                        }
                    ],
                )
            if self.step == 2:
                args = {
                    id_field: unlocated[id_field],
                    "purpose": PURPOSE,
                    "issue_id": UNSAVED_ISSUE,
                }
                if tool_name == "search_in_document":
                    args["query"] = "现代色彩观念"
                return AIMessage(
                    content="",
                    tool_calls=[{"name": tool_name, "id": "invalid", "args": args}],
                )
            assert self.step == 3
            payload = json.loads(last_tool_content(messages))
            assert payload["error"] == "ValueError"
            assert error_fragment in payload["message"]
            return AIMessage(
                content=f"RESEARCH_COMPLETE: 已有材料讨论叙事修辞及其文学功能。\nSOURCES: {source['chunk_id']}"
            )

    result = ResearchAgent(cfg, corpus, store, model=Model()).run(
        task, "解释作者的观点"
    )
    assert result["status"] == "completed"
    assert unlocated["chunk_id"] not in store.read_ids(task)
    assert attempts(store, task) == []
    failures = [event for event in store.events(task) if event["action"] == "调用失败"]
    assert len(failures) == 1
    assert error_fragment in failures[0]["details"]["message"]
    assert not [event for event in store.events(task) if event["action"] == tool_name]
