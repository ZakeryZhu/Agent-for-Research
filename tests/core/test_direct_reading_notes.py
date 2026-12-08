import json
from dataclasses import replace
import tiktoken
import pytest
from langchain_core.messages import AIMessage
from langchain_core.messages import ToolMessage
from thesis_research.agent import ResearchAgent
from thesis_research.paper_evidence import PaperEvidence
from thesis_research.records import ResearchRecords
from test_execution_retrieval import setup
from test_evidence_workflow import Corpus
from test_research import last_tool_content


def call(name, args, key):
    return AIMessage(content="", tool_calls=[dict(name=name, args=args, id=key)])


@pytest.mark.parametrize("count", [3, 31, 90])
def test_full_read_is_paged_raw_text_without_hidden_model_calls(tmp_path, count):
    cfg, store, task, safety = setup(tmp_path)
    cfg = replace(cfg, input_target_tokens=12000)
    doc = "doc_6133cdbf7299971c"

    class Paper(Corpus):
        def __init__(self):
            self.rows = [
                dict(
                    self.row,
                    document_id=doc,
                    chunk_id=f"{doc}_chunk_{i:04d}",
                    text=f"第{i}段真实论点。" + "具体原文材料。" * 35,
                    normalized_text=f"第{i}段真实论点。" + "具体原文材料。" * 35,
                )
                for i in range(count)
            ]

        def list_documents(self):
            return [
                dict(
                    document_id=doc,
                    document_name="测试论文.pdf",
                    chunk_count=count,
                    status="ready",
                )
            ]

    rag = Paper()

    class Model:
        def __init__(self):
            self.calls = 0
            self.read = []

        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.calls += 1
            assert not messages[0].content.startswith("为用户问题分析")
            if self.calls == 1:
                return call(
                    "paper_read",
                    dict(
                        document_id=doc,
                        mode="full",
                        purpose="按原文顺序完整核查论文论证",
                    ),
                    "read",
                )
            payload = json.loads(last_tool_content(messages))
            self.read.extend(x["chunk_id"] for x in payload["items"])
            assert all("具体原文材料" in x["text"] for x in payload["items"])
            if payload["next_cursor"]:
                return call(
                    "read_tool_page",
                    dict(
                        cursor=payload["next_cursor"],
                        purpose="继续阅读尚未提供的后续章节",
                    ),
                    "page-" + str(self.calls),
                )
            return AIMessage(
                content="RESEARCH_COMPLETE: 已阅读原文。\nSOURCES: " + self.read[0]
            )

    model = Model()
    result = ResearchAgent(cfg, rag, store, model=model).run(
        task, "详细讲解《测试论文》"
    )
    assert result["status"] == "completed"
    assert model.read == [r["chunk_id"] for r in rag.rows]
    assert safety.state()["model_calls"] == model.calls
    assert all(
        e["details"]["kind"] != "paper_read"
        for e in store.events(task)
        if e["action"] == "模型调用"
    )
    with store.connect() as conn:
        assert (
            conn.execute("SELECT count(*) FROM task_paper_batches").fetchone()[0] == 0
        )
        assert (
            conn.execute("SELECT count(*) FROM task_reading_notes").fetchone()[0] == 0
        )


def test_notes_save_with_next_read_and_reread_returns_real_body(tmp_path):
    cfg, store, task, safety = setup(tmp_path)
    rag = Corpus()
    a, b = rag.rows[0], rag.rows[10]
    rag.rows = [a, b]

    class Model:
        step = 0

        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.step += 1
            if self.step == 1:
                return call("search", dict(query="论证", top_k=2), "first")
            if self.step == 2:
                return AIMessage(
                    content="",
                    tool_calls=[
                        dict(
                            name="record_findings",
                            id="notes",
                            args={
                                "reading_notes": [
                                    dict(
                                        summary="已读首段论述，需要与另一篇比较。",
                                        source_chunk_ids=[a["chunk_id"]],
                                    )
                                ]
                            },
                        ),
                        dict(
                            name="get_document_chunks",
                            id="next",
                            args=dict(
                                document_id=b["document_id"],
                                purpose="比较第二篇论文对同一问题的论证",
                            ),
                        ),
                    ],
                )
            if self.step == 3:
                # Notes append as a delta. Before the pressure threshold, already
                # delivered body messages remain unchanged in the prefix.
                whole = "\n".join(str(m.content) for m in messages)
                assert "已读首段论述，需要与另一篇比较。" in whole
                assert a["text"] in whole
                assert b["text"] in whole
                return call(
                    "get_chunk",
                    dict(
                        chunk_id=a["chunk_id"],
                        purpose="根据已保存摘要核查首段的具体原话",
                    ),
                    "reread",
                )
            assert self.step == 4
            assert (
                json.loads(last_tool_content(messages))["items"][0]["text"] == a["text"]
            )
            # B has no reading note; reading A must not silently erase B.
            assert b["text"] in "\n".join(str(m.content) for m in messages)
            return AIMessage(
                content=f"RESEARCH_COMPLETE: 比较完成。\nSOURCES: {a['chunk_id']}, {b['chunk_id']}"
            )

    # Permit discovery of B before requesting its body, just like a library catalog.
    rag.list_documents = lambda: [
        dict(
            document_id=r["document_id"],
            document_name="测试论文",
            status="ready",
            chunk_count=1,
        )
        for r in rag.rows
    ]
    model = Model()
    result = ResearchAgent(cfg, rag, store, model=model).run(task, "比较测试论文")
    assert result["status"] == "completed"
    assert safety.state()["model_calls"] == 4
    with store.connect() as conn:
        assert (
            conn.execute("SELECT count(*) FROM task_reading_notes").fetchone()[0] == 1
        )


def test_note_validation_partial_coverage_idempotence_and_changed_source(tmp_path):
    cfg, store, task, safety = setup(tmp_path)
    rag = Corpus()
    row = rag.rows[0]
    records = ResearchRecords(safety, rag)
    notes = PaperEvidence(safety, rag, tiktoken.get_encoding("cl100k_base"))
    data = dict(summary="这一段的论证。", source_chunk_ids=[row["chunk_id"]])
    assert notes.save_notes([data], records)["rejected"]
    with store.connect() as c:
        c.execute(
            "INSERT INTO task_deliveries VALUES(?,?,?,?,?)",
            (task, row["chunk_id"], 0, 10, 0),
        )
    assert notes.save_notes([data], records)["accepted"]
    assert notes.save_notes([data], records)["duplicates"]
    assert notes.save_notes(
        [data | {"quotes": {row["chunk_id"]: "这不是实际的原话"}}], records
    )["rejected"]
    context = notes.context("论证", 4500, [], set())
    assert notes.represented(row["chunk_id"], 0, 10, context)
    assert not notes.represented(row["chunk_id"], 0, 11, context)
    assert PaperEvidence(
        safety, rag, tiktoken.get_encoding("cl100k_base")
    ).saved_notes()
    row["text"] += "版本变化"
    assert not notes.saved_notes()


def test_legacy_auxiliary_coverage_does_not_block_range_reread(tmp_path):
    cfg, store, task, safety = setup(tmp_path)
    rag = Corpus()
    row = rag.rows[0]
    records = ResearchRecords(safety, rag)
    notes = PaperEvidence(safety, rag, tiktoken.get_encoding("cl100k_base"))
    with store.connect() as c:
        c.execute(
            "INSERT INTO task_paper_batches VALUES(?,?,?,?)",
            (
                task,
                row["document_id"],
                "legacy",
                json.dumps(
                    dict(
                        batch=1,
                        digest="旧摘要",
                        chunk_ids=[r["chunk_id"] for r in rag.rows],
                        items=[],
                    )
                ),
            ),
        )
    agent = ResearchAgent(cfg, rag, store, model=object())
    agent.records = records
    agent.paper_evidence = notes
    tool = next(
        t
        for t in agent._tools(task, 0, paper_evidence=notes)
        if t.name == "get_document_chunks"
    )
    result = json.loads(
        tool.invoke(dict(document_id=row["document_id"], start=0, limit=3))
    )
    assert isinstance(result, list) and result[0]["text"] == row["text"]


def test_unsummarized_body_eviction_keeps_honest_recovery_reference(tmp_path):
    cfg, store, task, safety = setup(tmp_path)
    rag = Corpus()
    row = rag.rows[0]
    agent = ResearchAgent(cfg, rag, store, model=object())
    agent.safety = safety
    body = dict(row, text=row["text"] * 30, text_range=[0, len(row["text"]) * 30])
    decision = call("get_chunk", dict(chunk_id=row["chunk_id"]), "r")
    reply = ToolMessage(
        content=json.dumps({"items": [body]}, ensure_ascii=False),
        tool_call_id="r",
        name="get_chunk",
    )
    retained = agent._recent_working_messages([decision, reply], 1000)
    assert len(retained) == 2
    payload = json.loads(retained[1].content)
    assert payload["omitted_body"] == "context_budget"
    assert payload["items"][0]["chunk_id"] == row["chunk_id"]
    assert "text" not in payload["items"][0]
    assert "不是阅读摘要" in payload["instruction"]


def test_saved_but_unselected_note_does_not_discard_readable_body(tmp_path):
    cfg, store, task, safety = setup(tmp_path)
    rag = Corpus()
    row = rag.rows[0]
    agent = ResearchAgent(cfg, rag, store, model=object())
    agent.safety = safety
    agent.records = ResearchRecords(safety, rag)
    agent.paper_evidence = PaperEvidence(
        safety, rag, tiktoken.get_encoding("cl100k_base")
    )
    with store.connect() as c:
        c.execute(
            "INSERT INTO task_deliveries VALUES(?,?,?,?,?)",
            (task, row["chunk_id"], 0, len(row["text"]), 1),
        )
    agent.paper_evidence.save_notes(
        [dict(summary="已读论证", source_chunk_ids=[row["chunk_id"]])], agent.records
    )
    original = ToolMessage(
        content=json.dumps(
            {"items": [row | {"text_range": [0, len(row["text"])]}]}, ensure_ascii=False
        ),
        tool_call_id="old",
        name="get_chunk",
    )
    # Saved on disk is insufficient: the actual assembled request must include it.
    compact, _ = agent._focus_read_context([original], [], {})
    assert row["text"] in compact[0].content
