import json
from dataclasses import replace

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from thesis_research.agent import ResearchAgent, audit_agent_result
from thesis_research.delivery import Delivery
from thesis_research.records import ResearchRecords
from thesis_research.safety import FinalizeRequired, SafetyStop, TaskSafety
from test_execution_retrieval import setup
from test_research import FakeRAG, human_text, last_tool_content


class Corpus(FakeRAG):
    def __init__(self):
        self.rows = []
        for paper in range(10):
            for index in range(10):
                doc = f"doc_{paper:016x}"
                text = (
                    f"第{paper}篇第{index}段。"
                    + "这是一段讨论叙事修辞及其文学功能的原文。" * 28
                )
                self.rows.append(
                    self.row
                    | dict(
                        document_id=doc,
                        chunk_id=f"{doc}_chunk_{index:04d}",
                        text=text,
                        normalized_text=text,
                    )
                )

    def search(self, query, top_k=5, document_id=None):
        return self.rows[:top_k]

    def get_chunk(self, chunk_id):
        return next((r for r in self.rows if r["chunk_id"] == chunk_id), None)

    def get_document_chunks(self, document_id):
        return [r for r in self.rows if r["document_id"] == document_id]


def review(safety, records, call, row, outcome="insufficient", end=None):
    records.register(call, "get_chunk")
    text_range = [0, len(row["text"]) if end is None else end]
    payload = json.dumps(
        {"items": [row | {"text_range": text_range, "text_length": len(row["text"])}]}
    )
    Delivery(safety).delivered(
        [ToolMessage(content=payload, tool_call_id=call, name="get_chunk")],
        records=records,
    )
    return {"reviews": {call: outcome}}


def test_twenty_chunks_fit_and_overflow_is_retrievable_without_splitting(tmp_path):
    _, _, _, s = setup(tmp_path)
    d = Delivery(s)
    corpus = Corpus()
    rows = [row for index, row in enumerate(corpus.rows) if index % 10 < 2]
    cursor = json.loads(d.new({"evidence": rows, "plan_id": "p"}, defer=True))[
        "queued_cursor"
    ]
    whole = json.loads(d.page(cursor, budget=18000, whole=True))
    assert len(whole["items"]) == 20 and whole["next_cursor"] is None
    first = json.loads(d.page(cursor, budget=2300, whole=True))
    second_cursor = json.loads(d.new(rows[5:], defer=True))["queued_cursor"]
    remaining = 2500 - len(d.enc.encode(json.dumps(first, ensure_ascii=False)))
    second = json.loads(d.page(second_cursor, budget=remaining, whole=True))
    assert first["next_cursor"] and second["next_cursor"]
    assert all(item["complete_chunk"] for item in first["items"] + second["items"])
    recovered = list(first["items"])
    while first["next_cursor"]:
        first = json.loads(d.page(first["next_cursor"], budget=2300, whole=True))
        recovered.extend(first["items"])
    assert [r["chunk_id"] for r in recovered] == [r["chunk_id"] for r in rows]


def test_twenty_new_chunks_without_findings_are_reading_progress(tmp_path):
    cfg, store, task, s = setup(tmp_path)
    corpus = Corpus()
    doc = corpus.rows[0]["document_id"]
    corpus.rows = [
        row | {"document_id": doc, "chunk_id": f"{doc}_chunk_{i:04d}"}
        for i, row in enumerate(corpus.rows)
    ]
    records = ResearchRecords(s, corpus)
    for i, row in enumerate(corpus.rows[:20]):
        review(s, records, str(i), row)
        records.settle()  # No model reviews: delivery must not block safety accounting.
        if i == 8:
            s = TaskSafety(cfg, store, task)
            records = ResearchRecords(s, corpus)
    assert s.state()["no_progress"] == 0
    s.check()


def test_partial_source_and_deduplicated_finding_survive_reopen(tmp_path):
    cfg, store, task, s = setup(tmp_path)
    corpus = Corpus()
    records = ResearchRecords(s, corpus)
    row = corpus.rows[0]
    update = review(s, records, "call", row, "finding", end=30)
    finding = dict(
        document_id=row["document_id"],
        claim="作者讨论叙事修辞的文学功能",
        nature="direct_author_statement",
        sources=[[row["chunk_id"], 0, 31]],
    )
    with pytest.raises(ValueError, match="尚未确认交付"):
        records.apply(update | {"findings": [finding]})
    assert not store.read_ids(task)
    finding["sources"][0][2] = 30
    records.apply(update | {"findings": [finding]})
    records = ResearchRecords(TaskSafety(cfg, store, task), corpus)
    records.apply({"findings": [finding]})
    snapshot = records.snapshot()
    assert len(snapshot["findings"]) == len(store.evidence(task)) == 1
    assert finding["claim"] in records.context("叙事修辞", snapshot)
    assert row["chunk_id"] in records.partial("time_limit")


def test_reread_only_registers_unreviewed_ranges(tmp_path):
    _, store, task, safety = setup(tmp_path)
    corpus = Corpus()
    records = ResearchRecords(safety, corpus)
    row = corpus.rows[0]
    cid = row["chunk_id"]
    records.apply(review(safety, records, "partial", row, end=30))
    delivery = Delivery(safety)
    cursor = json.loads(delivery.new(row, defer=True))["queued_cursor"]
    for call in ("rest", "reread"):
        records.register(call, "get_chunk")
        content = delivery.page(cursor, reread=True, whole=True, records=records)
        item = json.loads(content)["items"][0]
        assert item["text"] == row["text"]
        assert "review_required" not in item
        assert "before_next_read" not in json.loads(content)
        delivery.delivered(
            [ToolMessage(content=content, tool_call_id=call, name="get_chunk")],
            records=records,
        )
        if call == "rest":
            assert records.remaining_spans() == [(call, cid, 30, len(row["text"]))]
            records.submit(
                [], [{"source_chunk_id": cid, "outcome": "insufficient"}], []
            )
    records.settle()
    assert not records.pending()
    assert store.read_ids(task) == [cid]
    assert safety.state()["no_progress"] == 1


def test_reread_of_pending_body_does_not_create_another_review(tmp_path):
    _, _, _, safety = setup(tmp_path)
    corpus = Corpus()
    records = ResearchRecords(safety, corpus)
    source = corpus.rows[0]
    review(safety, records, "first_delivery", source)
    review(safety, records, "reread", source)
    assert list(records.pending()) == ["first_delivery"]
    records.submit(
        [], [{"source_chunk_id": source["chunk_id"], "outcome": "insufficient"}], []
    )
    assert not records.pending()
    assert safety.state()["no_progress"] == 1


@pytest.mark.parametrize("retain_tokens", [0, 8000])
def test_legacy_recent_budget_does_not_evict_body_after_recording(
    tmp_path, retain_tokens
):
    cfg, store, task, safety = setup(tmp_path)
    cfg = replace(cfg, recent_context_token_budget=retain_tokens)
    corpus = Corpus()
    source = corpus.rows[0]

    class Model:
        step = 0

        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.step += 1
            if self.step == 1:
                calls = [
                    dict(
                        name="search",
                        id="search",
                        args={"query": "修辞定义", "top_k": 1},
                    )
                ]
            elif self.step == 2:
                calls = [
                    dict(
                        name="get_chunk",
                        id="reread",
                        args={
                            "chunk_id": source["chunk_id"],
                            "purpose": "回读用于解释概念的原文",
                        },
                    )
                ]
            elif self.step == 3:
                assert (
                    json.loads(last_tool_content(messages))["items"][0]["text"]
                    == source["text"]
                )
                assert list(ResearchRecords(safety, corpus).pending()) == ["search"]
                calls = [
                    dict(
                        name="record_findings",
                        id="record",
                        args={
                            "chunk_reviews": [
                                {
                                    "source_chunk_id": source["chunk_id"],
                                    "outcome": "reread",
                                }
                            ]
                        },
                    )
                ]
            else:
                visible = any(
                    source["text"] in str(message.content) for message in messages
                )
                assert visible
                assert not ResearchRecords(safety, corpus).pending()
                assert any(
                    source["text"] in str(m.content)
                    for m in messages
                    if m.type == "tool"
                )
                return AIMessage(
                    content=f"RESEARCH_COMPLETE: 说明性示例与展开解释。\nSOURCES: {source['chunk_id']}"
                )
            return AIMessage(content="", tool_calls=calls)

    result = ResearchAgent(cfg, corpus, store, model=Model()).run(task, "详细讲解")
    assert result["status"] == "completed"
    assert not [e for e in store.events(task) if e["action"] == "调用失败"]


def test_oversized_reread_batch_can_replan_and_finish_a_named_paper(tmp_path):
    cfg, store, task, safety = setup(tmp_path)
    cfg = replace(cfg, recent_context_token_budget=0)

    class Paper(Corpus):
        def __init__(self):
            template = FakeRAG.row
            self.doc = template["document_id"]
            self.rows = [
                template | {"chunk_id": f"{self.doc}_chunk_{i:04d}"} for i in range(32)
            ]

        def list_documents(self):
            return [
                {
                    "document_id": self.doc,
                    "document_name": "测试论文.pdf",
                    "status": "ready",
                    "chunk_count": 32,
                }
            ]

    rag = Paper()

    class Model:
        step = 0

        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.step += 1
            if self.step == 2:
                assert len(json.loads(last_tool_content(messages))["items"]) == 20
            if self.step == 3:
                assert len(json.loads(last_tool_content(messages))["items"]) == 2
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "get_chunk",
                            "id": f"excess_{i}",
                            "args": {"chunk_id": row["chunk_id"]},
                        }
                        for i, row in enumerate(rag.rows[1:20])
                    ],
                )
            if self.step == 4:
                assert "上一批提出 19 个工具调用，整批未执行" in human_text(messages)
                assert all(
                    not c["id"].startswith("excess_")
                    for m in messages
                    for c in getattr(m, "tool_calls", [])
                )
                assert store.get_task(task)["tool_calls"] == 2
            if self.step == 5:
                body = json.loads(last_tool_content(messages))["items"]
                assert [row["chunk_id"] for row in body] == [
                    row["chunk_id"] for row in rag.rows[1:20]
                ]
                assert list(ResearchRecords(safety, rag).pending()) == [
                    "range_1",
                    "range_2",
                ]
                assert len(store.read_ids(task)) == 21
                return AIMessage(
                    content=f"RESEARCH_COMPLETE: 详解论文。\nSOURCES: {body[14]['chunk_id']}"
                )
            start, limit = {1: (0, 20), 2: (19, 2), 4: (1, 19)}[self.step]
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "get_document_chunks",
                        "id": f"range_{self.step}",
                        "args": {
                            "document_id": rag.doc,
                            "start": start,
                            "limit": limit,
                            "purpose": "核对论文论证框架和原文依据",
                        },
                    }
                ],
            )

    result = ResearchAgent(cfg, rag, store, model=Model()).run(
        task, "详细讲解《测试论文》"
    )
    assert result["status"] == "completed"
    assert store.get_task(task)["tool_calls"] == 3
    assert safety.state()["failed_rounds"] == 0
    assert (
        audit_agent_result(result["result"], task, rag, store)[1][0]["chunk_id"]
        == rag.rows[15]["chunk_id"]
    )


def test_followup_can_use_an_explanatory_example_without_new_findings(tmp_path):
    cfg, store, task, _ = setup(tmp_path)
    corpus = Corpus()
    source = corpus.rows[0]
    question = "还是没太懂，能举个例子吗？"
    conversation = store.create_conversation()
    old = store.create_task(
        "修辞原型是指什么",
        "AGENT",
        "test",
        cfg.agent_model,
        conversation_id=conversation,
    )
    store.add_conversation_message(
        conversation, "user", "修辞原型是指什么", task_id=old
    )
    store.add_conversation_message(
        conversation, "assistant", "之前介绍了修辞原型。", task_id=old
    )
    store.finish_task(old, "completed", "answer", "之前介绍了修辞原型。")
    with store.connect() as conn:
        conn.execute(
            "UPDATE research_tasks SET conversation_id=? WHERE task_id=?",
            (conversation, task),
        )

    class Model:
        calls = 0

        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.calls += 1
            assert "说明性示例" in messages[0].content
            assert "修辞原型是指什么" in human_text(messages)
            assert question in human_text(messages)
            assert any(
                source["chunk_id"] in m.content
                for m in messages
                if m.type == "human" and m.content.startswith("上一轮可核查原文")
            )
            return AIMessage(
                content=f"RESEARCH_COMPLETE: 说明性示例：一提到月亮，就想到团圆。\nSOURCES: {source['chunk_id']}"
            )

    model = Model()
    result = ResearchAgent(cfg, corpus, store, model=model).run(
        task,
        question,
        [source],
        context={
            "text": "上一轮用户问修辞原型是指什么",
            "source_chunk_ids": [source["chunk_id"]],
        },
    )
    assert result["status"] == "completed"
    assert "说明性示例" in result["result"]
    assert model.calls == 1 and not store.evidence(task)
    _, citations = audit_agent_result(result["result"], task, corpus, store)
    assert [item["chunk_id"] for item in citations] == [source["chunk_id"]]


def test_followup_can_request_a_historical_source_beyond_the_preloaded_three(tmp_path):
    cfg, store, task, _ = setup(tmp_path)
    corpus = Corpus()
    leads = corpus.rows[:4]
    cid = leads[-1]["chunk_id"]

    class Model:
        calls = 0

        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.calls += 1
            if self.calls == 1:
                assert cid not in store.read_ids(task)
                _, citations = audit_agent_result(
                    f"SOURCES: {cid}", task, corpus, store
                )
                assert not citations
                return AIMessage(
                    content="",
                    tool_calls=[
                        dict(
                            name="record_findings",
                            id="review",
                            args={
                                "chunk_reviews": [
                                    {
                                        "source_chunk_id": row["chunk_id"],
                                        "outcome": "insufficient",
                                    }
                                    for row in leads[:3]
                                ]
                            },
                        ),
                        dict(
                            name="get_chunk",
                            id="read",
                            args={
                                "chunk_id": cid,
                                "purpose": "核查上一轮提及的文献原例",
                            },
                        ),
                    ],
                )
            item = json.loads(last_tool_content(messages))["items"][0]
            assert item["chunk_id"] == cid
            assert item["text"] == leads[-1]["text"]
            return AIMessage(
                content=f"RESEARCH_COMPLETE: 已核对文献原例。\nSOURCES: {cid}"
            )

    result = ResearchAgent(cfg, corpus, store, model=Model()).run(
        task,
        "能给出上一轮提到的文献原例吗？",
        leads[:3],
        context={
            "text": "上一轮引用了四个来源",
            "source_chunk_ids": [row["chunk_id"] for row in leads],
        },
    )
    assert result["status"] == "completed"
    _, citations = audit_agent_result(result["result"], task, corpus, store)
    assert [item["chunk_id"] for item in citations] == [cid]


def test_last_model_request_is_reserved_and_returned(tmp_path):
    cfg, store, task, s = setup(tmp_path)
    s.update(model_calls=99)

    class Model:
        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            assert "FINALIZE" in human_text(messages)
            return AIMessage(
                content="RESEARCH_COMPLETE: 收尾答案",
                usage_metadata=dict(input_tokens=10, output_tokens=10, total_tokens=20),
            )

    with pytest.raises(FinalizeRequired):
        s.invoke(Model(), [], kind="rerank")
    result = ResearchAgent(cfg, FakeRAG(), store, model=Model()).run(task, "核查")
    assert result["result"] == "收尾答案"
    assert s.state()["model_calls"] == 100
    with pytest.raises(SafetyStop, match="model_call_limit"):
        s.invoke(Model(), [], kind="final")


def test_reject_guessed_id_then_read_more_than_five_with_purpose(tmp_path):
    cfg, store, task, _ = setup(tmp_path)
    corpus = Corpus()
    doc = corpus.rows[0]["document_id"]

    def call(name, args, id):
        return dict(name=name, args=args, id=id)

    purpose = "逐段对照这篇论文对叙事修辞功能的论证"

    class Model:
        step = 0

        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.step += 1
            if self.step == 1:
                tools = [call("search", {"query": "叙事修辞", "top_k": 1}, "search")]
            elif self.step == 2:
                page = json.loads(last_tool_content(messages))
                assert "review_required" not in page["items"][0]
                assert "before_next_read" not in page
                tools = [
                    call(
                        "get_document_chunks",
                        {"document_id": doc, "limit": 8, "purpose": purpose},
                        "deep",
                    )
                ]
            elif self.step == 3:
                feedback = json.loads(last_tool_content(messages))
                assert len(feedback["items"]) == 8
                tools = [
                    call(
                        "get_chunk",
                        {"chunk_id": corpus.rows[9]["chunk_id"], "purpose": purpose},
                        "guess",
                    ),
                    call(
                        "get_document_chunks",
                        {"document_id": doc, "limit": 8, "purpose": purpose},
                        "reread",
                    ),
                ]
            else:
                assert any(
                    "未知 Chunk ID" in m.content for m in messages if m.type == "tool"
                )
                delivered = json.loads(last_tool_content(messages))
                assert len(delivered["items"]) == 8
                return AIMessage(content="RESEARCH_COMPLETE: 精读完成")
            return AIMessage(
                content="",
                tool_calls=tools,
                usage_metadata=dict(input_tokens=10, output_tokens=10, total_tokens=20),
            )

    result = ResearchAgent(cfg, corpus, store, model=Model()).run(task, "精读这一篇")
    assert result["status"] == "completed" and len(store.read_ids(task)) == 8


def test_api_timeout_leaves_body_unconfirmed(tmp_path):
    cfg, store, task, s = setup(tmp_path)

    class Model:
        step = 0

        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.step += 1
            if self.step == 1:
                return AIMessage(
                    content="",
                    tool_calls=[dict(name="search", args={"query": "证据"}, id="s")],
                )
            raise TimeoutError()

    outcome = ResearchAgent(cfg, FakeRAG(), store, model=Model()).run(task, "核查")
    assert outcome["end_reason"] == "model_request_failed"
    assert not store.read_ids(task)
    assert s.state()["unknown_tokens"] > 0


def test_discovery_plan_paging_does_not_reset_allocations(tmp_path):
    _, _, _, s = setup(tmp_path)
    records = ResearchRecords(s, Corpus())
    document = Corpus().rows[0]["document_id"]
    Delivery(s).new(
        {"plan_id": "plan", "papers": [{"document_id": document, "title": "论文"}]},
        defer=True,
    )
    records.validate_plan("plan", [document], {}, 10, 3, 150)
    records.validate_plan("plan", [document], {}, 10, 2, 150)
    with pytest.raises(ValueError, match="累计分配超限"):
        records.validate_plan("plan", [document], {}, 10, 1, 150)
    with pytest.raises(ValueError, match="具体观点"):
        records.validate_purpose("继续核实", None)
    with pytest.raises(ValueError, match="issue_id"):
        records.validate_purpose(None, "missing")


def test_final_request_reuses_saved_finding_after_original_body_leaves_context(
    tmp_path,
):
    cfg, store, task, _ = setup(tmp_path)
    cfg = replace(cfg, recent_context_token_budget=0)
    corpus = Corpus()
    first, second = corpus.rows[0], corpus.rows[1]
    claim = "第一段提供了叙事功能的论据"

    class Model:
        step = 0

        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.step += 1
            if self.step == 1:
                calls = [
                    dict(
                        name="search",
                        id="first",
                        args={"query": "叙事功能", "top_k": 1},
                    )
                ]
            elif self.step == 2:
                calls = [
                    dict(
                        name="record_findings",
                        id="save",
                        args={
                            "findings": [
                                dict(
                                    claim=claim,
                                    nature="agent_inference",
                                    source_chunk_ids=[first["chunk_id"]],
                                )
                            ]
                        },
                    ),
                    dict(
                        name="get_document_chunks",
                        id="second",
                        args={
                            "document_id": first["document_id"],
                            "start": 1,
                            "limit": 1,
                            "purpose": "核对第一段结论是否有例证",
                        },
                    ),
                ]
            else:
                assert any(
                    claim in m.content
                    for m in messages
                    if m.type == "human" and m.content.startswith("研究记录新增或修订")
                )
                assert first["text"] in "".join(str(m.content) for m in messages)
                assert second["text"] in last_tool_content(messages)
                return AIMessage(
                    content=json.dumps(
                        {
                            "answer": f"RESEARCH_COMPLETE: {claim}\nSOURCES: {first['chunk_id']}",
                            "reviews": {"second": "insufficient"},
                        }
                    )
                )
            return AIMessage(
                content="",
                tool_calls=calls,
                usage_metadata=dict(input_tokens=10, output_tokens=10, total_tokens=20),
            )

    result = ResearchAgent(cfg, corpus, store, model=Model()).run(task, "核查叙事功能")
    assert result["status"] == "completed" and claim in result["result"]
