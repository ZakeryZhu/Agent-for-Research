from dataclasses import replace

from langchain_core.messages import AIMessage

from test_evidence_workflow import Corpus
from test_execution_retrieval import setup
from test_research import human_text
from thesis_research.agent import ResearchAgent


def test_repeated_reads_get_a_tool_free_answer_before_task_fails(tmp_path):
    cfg, store, task, safety = setup(tmp_path)
    cfg = replace(cfg, no_progress_limit=3)
    rag = Corpus()
    source = rag.rows[0]

    class Model:
        step = 0

        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.step += 1
            if "FINALIZE（evidence_review）" in human_text(messages):
                assert source["chunk_id"] in "\n".join(
                    str(message.content) for message in messages
                )
                return AIMessage(
                    content=f"RESEARCH_COMPLETE: 根据已读证据回答。\nSOURCES: {source['chunk_id']}"
                )
            if self.step == 1:
                return AIMessage(
                    content="",
                    tool_calls=[
                        dict(
                            name="search",
                            id="s",
                            args={"query": "修辞论证", "top_k": 1},
                        )
                    ],
                )
            return AIMessage(
                content="",
                tool_calls=[
                    dict(
                        name="get_chunk",
                        id=f"read-{self.step}",
                        args={
                            "chunk_id": source["chunk_id"],
                            "purpose": "回读同一段核对它的修辞论证",
                        },
                    )
                ],
            )

    result = ResearchAgent(cfg, rag, store, model=Model()).run(
        task, "讲解论文的修辞论证"
    )
    assert result["status"] == "completed"
    assert store.get_task(task)["tool_calls"] == 3
    assert any(
        e["action"] == "模型调用" and e["details"]["kind"] == "final"
        for e in store.events(task)
    )
