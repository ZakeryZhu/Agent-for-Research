"""Real service/agent loop: history continuity, scope checks and source lineage."""

import json

from langchain_core.messages import AIMessage

from test_chat_workspace import WorkspaceRAG
from test_research import CHUNK_ID, config
from thesis_research.agent import ResearchAgent
from thesis_research.service import ResearchService


def service(
    path, capture, *, read_first=False, read_chunk=False, write_finding=False, rag=None
):
    def factory(cfg, corpus, store):
        class Model:
            count = 0

            def bind_tools(self, tools):
                return self

            def bind(self, **kwargs):
                return self

            def invoke(self, messages):
                self.count += 1
                capture.append([m.model_copy(deep=True) for m in messages])
                if write_finding and self.count == 1:
                    return AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "id": "note-inherited-original",
                                "name": "record_findings",
                                "args": {
                                    "findings": [
                                        {
                                            "claim": "作者讨论内因果。",
                                            "nature": "direct_author_statement",
                                            "source_chunk_ids": [CHUNK_ID],
                                        }
                                    ],
                                    "reading_notes": [
                                        {
                                            "summary": "作者讨论内因果。",
                                            "source_chunk_ids": [CHUNK_ID],
                                        }
                                    ],
                                },
                            }
                        ],
                    )
                if read_chunk and self.count == 1:
                    return AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "id": "reread-original",
                                "name": "get_chunk",
                                "args": {
                                    "chunk_id": CHUNK_ID,
                                    "purpose": "根据历史摘要核对作者关于内因果的准确原文",
                                },
                            }
                        ],
                    )
                if read_first and self.count == 1:
                    return AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "id": "read-original",
                                "name": "search",
                                "args": {"query": "内因果", "top_k": 1},
                            }
                        ],
                    )
                return AIMessage(
                    content="RESEARCH_COMPLETE: 作者讨论了内因果。\nSOURCES: "
                    + CHUNK_ID
                )

        return ResearchAgent(cfg, corpus, store, model=Model())

    return ResearchService(
        config(path), rag=rag or WorkspaceRAG(), agent_factory=factory
    )


def first_turn(path):
    requests = []
    app = service(path, requests, read_first=True)
    cid = app.create_conversation()
    first = app.ask("详细介绍这篇论文", conversation_id=cid)
    assert first["status"] == "completed"
    assert [ref["chunk_id"] for ref in first["references"]] == [CHUNK_ID]
    return app, cid, first, requests


def test_reopened_chat_preserves_body_and_inherits_provenance_without_reread(tmp_path):
    old, cid, first, first_requests = first_turn(tmp_path)
    capture = []
    reopened = service(tmp_path, capture)
    followup = reopened.ask("继续解释作者的结论", conversation_id=cid)
    assert followup["status"] == "completed"
    assert followup["tool_calls"] == 0
    assert len(capture) == 1
    assert WorkspaceRAG.row["text"] in "\n".join(
        str(m.content) for m in capture[0] if m.type == "tool"
    )
    assert [ref["chunk_id"] for ref in followup["references"]] == [CHUNK_ID]
    assert reopened.store.read_ids(followup["task_id"]) == []
    with reopened.store.connect() as conn:
        link = conn.execute(
            "SELECT source_task_id,chunk_id FROM task_history_sources WHERE task_id=?",
            (followup["task_id"],),
        ).fetchall()
    assert [(r[0], r[1]) for r in link] == [(first["task_id"], CHUNK_ID)]
    # Current question is appended once; saved user message isn't duplicated.
    assert sum("继续解释作者的结论" in str(m.content) for m in capture[0]) == 1
    assert followup["safety"]["model_calls"] == 1


def test_inherited_body_supports_findings_and_notes_without_fresh_delivery(tmp_path):
    _, cid, first, _ = first_turn(tmp_path)
    capture = []
    current = service(tmp_path, capture, write_finding=True)
    result = current.ask("根据刚才读到的原文保存这个发现", conversation_id=cid)
    assert result["status"] == "completed"
    assert result["tool_calls"] == 1
    response = next(
        m
        for m in capture[1]
        if getattr(m, "tool_call_id", "") == "note-inherited-original"
    )
    saved = json.loads(response.content)
    assert not saved["rejected"]
    assert {item["group"] for item in saved["accepted"]} == {
        "findings",
        "reading_notes",
    }
    assert current.store.read_ids(result["task_id"]) == []
    with current.store.connect() as conn:
        assert not conn.execute(
            "SELECT 1 FROM task_deliveries WHERE task_id=?", (result["task_id"],)
        ).fetchone()
        assert conn.execute(
            "SELECT 1 FROM task_history_sources WHERE task_id=? AND source_task_id=?",
            (result["task_id"], first["task_id"]),
        ).fetchone()
    assert len(current.store.evidence(result["task_id"])) == 1


def test_historical_spans_reject_changed_text_and_outside_delivered_range(tmp_path):
    from thesis_research.records import ResearchRecords
    from thesis_research.safety import TaskSafety

    _, cid, _, _ = first_turn(tmp_path)
    current = service(tmp_path, [])
    result = current.ask("继续解释作者的结论", conversation_id=cid)
    corpus = WorkspaceRAG()
    records = ResearchRecords(
        TaskSafety(current.config, current.store, result["task_id"]), corpus
    )
    row, spans = records.source_ranges(CHUNK_ID)
    assert spans
    assert not records.provided(CHUNK_ID, 0, len(row["normalized_text"]) + 1)

    class Changed(WorkspaceRAG):
        def get_chunk(self, chunk_id):
            original = super().get_chunk(chunk_id)
            return original | {
                "normalized_text": "改变原文" * len(original["normalized_text"])
            }

    records.rag = Changed()
    assert not records.provided(CHUNK_ID, spans[0][1], spans[0][2])


def test_other_conversation_cannot_inherit_known_chunk_ids(tmp_path):
    old, cid, first, _ = first_turn(tmp_path)
    capture = []
    fresh = service(tmp_path, capture)
    other = fresh.create_conversation()
    result = fresh.ask("另一个聊天的问题", conversation_id=other)
    assert result["status"] == "completed"
    assert not result["references"]
    assert "[未核实 Chunk ID]" in result["result"]
    assert not any(m.type == "tool" for m in capture[0])
    with fresh.store.connect() as conn:
        assert not conn.execute(
            "SELECT 1 FROM task_history_sources WHERE task_id=?", (result["task_id"],)
        ).fetchone()


def test_changed_scope_keeps_history_but_does_not_authorize_old_source(tmp_path):
    old, cid, _, _ = first_turn(tmp_path)

    class Restricted(WorkspaceRAG):
        def get_chunk(self, chunk_id):
            return None

        def list_documents(self):
            return []

    capture = []
    current = service(tmp_path, capture, rag=Restricted())
    result = current.ask("只讨论当前范围", conversation_id=cid)
    assert result["status"] == "completed"
    assert not result["references"]
    assert WorkspaceRAG.row["text"] in "\n".join(str(m.content) for m in capture[0])
    with current.store.connect() as conn:
        assert not conn.execute(
            "SELECT 1 FROM task_history_sources WHERE task_id=?", (result["task_id"],)
        ).fetchone()


def test_summary_reference_alone_does_not_mark_original_as_read(tmp_path):
    old, cid, first, _ = first_turn(tmp_path)
    with old.store.connect() as conn:
        turn = conn.execute(
            "SELECT ordinal FROM conversation_context_turns WHERE task_id=?",
            (first["task_id"],),
        ).fetchone()
        summary = {
            "task_id": first["task_id"],
            "ordinal": turn[0],
            "summary": {
                "question": "论文讲什么",
                "answer": "作者讨论内因果。",
                "references": [
                    {
                        "document": WorkspaceRAG.row["document_name"],
                        "chunk_ids": [CHUNK_ID],
                    }
                ],
            },
        }
        conn.execute(
            "UPDATE conversation_context_views SET summaries_json=? WHERE conversation_id=?",
            (json.dumps([summary], ensure_ascii=False), cid),
        )
    capture = []
    current = service(tmp_path, capture)
    result = current.ask("继续解释", conversation_id=cid)
    assert "结构化摘要" in "\n".join(str(m.content) for m in capture[0])
    assert not any(m.type == "tool" for m in capture[0])
    assert [r["chunk_id"] for r in result["references"]] == [CHUNK_ID]
    assert result["references"][0]["verification"] == "historical_citation"
    assert current.store.read_ids(result["task_id"]) == []
    with current.store.connect() as conn:
        assert not conn.execute(
            "SELECT 1 FROM task_history_sources WHERE task_id=?", (result["task_id"],)
        ).fetchone()
        assert not conn.execute(
            "SELECT 1 FROM task_deliveries WHERE task_id=?", (result["task_id"],)
        ).fetchone()
    # A verified historical conclusion can keep its original citation, without
    # turning the summary into newly delivered original text. An explicit
    # get_chunk reread is allowed without a redundant discovery/search request.
    reread_capture = []
    reread = service(tmp_path, reread_capture, read_chunk=True)
    read_result = reread.ask("核对原文的准确措辞", conversation_id=cid)
    assert read_result["status"] == "completed"
    assert read_result["tool_calls"] == 1
    assert reread.store.read_ids(read_result["task_id"]) == [CHUNK_ID]
    assert [r["chunk_id"] for r in read_result["references"]] == [CHUNK_ID]
