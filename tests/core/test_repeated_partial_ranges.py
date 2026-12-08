from langchain_core.messages import AIMessage
from test_evidence_workflow import Corpus
from test_execution_retrieval import setup
from test_research import human_text
from thesis_research.agent import ResearchAgent


def test_alternating_old_ranges_reach_no_progress_guard_without_two_batch_cutoff(
    tmp_path,
):
    cfg, store, task, _ = setup(tmp_path)
    rag = Corpus()
    a, b = rag.rows[0], rag.rows[10]
    rag.rows = [a, b]

    class Reader:
        step = 0

        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.step += 1
            if "FINALIZE（evidence_review）" in human_text(messages):
                assert a["chunk_id"] in str(messages) and b["chunk_id"] in str(messages)
                return AIMessage(
                    content=f"RESEARCH_COMPLETE: 已核实两篇。\\nSOURCES: {a['chunk_id']}, {b['chunk_id']}"
                )
            if self.step == 1:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "start",
                            "name": "search",
                            "args": {"query": "叙事修辞", "top_k": 2},
                        }
                    ],
                )
            doc = (a if self.step % 2 == 0 else b)["document_id"]
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": f"read-{self.step}",
                        "name": "get_document_chunks",
                        "args": {
                            "document_id": doc,
                            "start": 0,
                            "limit": 1,
                            "purpose": f"核查本次论文片段的指代与原话，第{self.step}次",
                        },
                    }
                ],
            )

    result = ResearchAgent(cfg, rag, store, model=Reader()).run(
        task, "比较论文对叙事修辞的解释"
    )
    assert result["status"] == "completed"
    assert (
        store.get_task(task)["tool_calls"] == 20
    )  # one search and 19 old-body reads; final answer opportunity preserved
    assert not any(
        e["action"] == "连续回读无新增正文，转入综合" for e in store.events(task)
    )


def test_new_range_after_rereads_still_executes(tmp_path):
    cfg, store, task, _ = setup(tmp_path)
    rag = Corpus()
    a, b = rag.rows[0], rag.rows[10]
    rag.rows = [a, b]

    class Reader:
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
                            "id": "first",
                            "name": "search",
                            "args": {"query": "修辞", "top_k": 2},
                        }
                    ],
                )
            if self.step in (2, 3, 4):
                row = a if self.step == 2 else b
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": f"r{self.step}",
                            "name": "get_document_chunks",
                            "args": {
                                "document_id": row["document_id"],
                                "start": 0 if self.step < 4 else 1,
                                "limit": 1,
                                "purpose": "核查论文下一段原文的范围",
                            },
                        }
                    ],
                )
            assert "FINALIZE（evidence_review）" not in human_text(messages)
            return AIMessage(
                content=f"RESEARCH_COMPLETE: 已核查。\\nSOURCES: {a['chunk_id']}"
            )

    result = ResearchAgent(cfg, rag, store, model=Reader()).run(
        task, "比较论文的修辞研究"
    )
    assert result["status"] == "completed" and store.get_task(task)["tool_calls"] == 4
