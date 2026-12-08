import json
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from thesis_research.agent import audit_agent_result
from thesis_research.conversation_context import finalize_context_turn
from thesis_research.history_provenance import historical_citations, recover_display
from test_append_conversation_context import config, task, session, CID, Rag
from thesis_research.store import ResearchStore


class FullRag(Rag):
    def get_chunk(self, cid):
        row = super().get_chunk(cid)
        return (
            row
            | {
                "pages": [1],
                "source_path": "paper.pdf",
                "document_id": cid.split("_chunk_")[0],
            }
            if row
            else None
        )


def setup(tmp_path):
    cfg = config(tmp_path, model_context_tokens=100000)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    old = task(store, chat, "Read")
    rag = FullRag("Verified original passage")
    ctx = session(cfg, store, chat, old, rag)
    with store.connect() as db:
        db.execute("CREATE TABLE task_deliveries(task_id,chunk_id,start,end,full)")
        db.execute(
            "INSERT INTO task_deliveries VALUES(?,?,?,?,?)",
            (old, CID, 0, len(rag.text), 1),
        )
    raw = f"Conclusion {CID}."
    messages = [
        HumanMessage(content="Read"),
        AIMessage(
            content="", tool_calls=[{"id": "c", "name": "get_chunk", "args": {}}]
        ),
        ToolMessage(
            content=json.dumps(
                {
                    "items": [
                        {
                            "chunk_id": CID,
                            "text": rag.text,
                            "text_range": [0, len(rag.text)],
                        }
                    ]
                }
            ),
            tool_call_id="c",
        ),
        AIMessage(content=raw),
    ]
    ctx.save_current(messages)
    finalize_context_turn(
        store,
        old,
        raw,
        [{"chunk_id": CID, "document_name": "Actual paper"}],
        "completed",
    )
    store.finish_task(old, "completed", "done", raw)
    with store.connect() as db:
        pruned = json.loads(
            db.execute(
                "SELECT messages_json FROM conversation_context_turns WHERE task_id=?",
                (old,),
            ).fetchone()[0]
        )
        payload = json.loads(pruned[2]["data"]["content"])
        payload["items"][0].pop("text")
        pruned[2]["data"]["content"] = json.dumps(payload)
        db.execute(
            "UPDATE conversation_context_turns SET messages_json=? WHERE task_id=?",
            (json.dumps(pruned), old),
        )
    new = task(store, chat, "Rewrite")
    return cfg, store, chat, old, new, rag


def test_pruned_history_can_cite_but_is_not_new_raw_delivery(tmp_path):
    cfg, store, chat, old, new, rag = setup(tmp_path)
    ctx = session(cfg, store, chat, new, rag)
    ctx.prepare([], [HumanMessage(content="Rewrite")])
    assert (
        audit_agent_result(f"Conclusion {CID}.", new, rag, store)[1] == []
    )  # Not yet delivered to model.
    ctx.confirm_history_delivery()
    answer, refs = audit_agent_result(f"Conclusion {CID}.", new, rag, store)
    assert CID in answer and refs[0]["verification"] == "historical_citation"
    assert refs[0]["source_task_id"] == old
    with store.connect() as db:
        assert (
            db.execute(
                "SELECT COUNT(*) FROM task_deliveries WHERE task_id=?", (new,)
            ).fetchone()[0]
            == 0
        )
        assert (
            db.execute(
                "SELECT COUNT(*) FROM task_history_sources WHERE task_id=?", (new,)
            ).fetchone()[0]
            == 0
        )
    from thesis_research.records import ResearchRecords

    records = ResearchRecords.__new__(ResearchRecords)
    records.store = store
    records.task = new
    records.rag = rag
    # An archived conclusion must not permit newly invented quotes/findings.
    assert records._provided_spans(CID, rag.get_chunk(CID)) == []


def test_changed_source_scope_and_other_conversations_are_rejected(tmp_path):
    cfg, store, chat, old, new, rag = setup(tmp_path)
    assert not historical_citations(store, chat, new, FullRag("Changed text"))
    assert not historical_citations(store, chat, new, FullRag(""))
    other = store.create_conversation()
    foreign = task(store, other, "Rewrite")
    assert not historical_citations(store, other, foreign, rag)
    ctx = session(cfg, store, chat, new, rag)
    ctx.prepare([], [HumanMessage(content="Rewrite")])
    ctx.confirm_history_delivery()
    assert not audit_agent_result(CID, new, FullRag("Changed text"), store)[1]


def test_summary_keeps_provenance_without_becoming_raw_evidence(tmp_path):
    cfg, store, chat, old, new, rag = setup(tmp_path)
    summary = [
        dict(
            task_id=old,
            summary={
                "question": "q",
                "answer": "Conclusion",
                "references": [{"document": "Actual paper", "chunk_ids": [CID]}],
            },
        )
    ]
    assert historical_citations(store, chat, new, rag, summaries=summary)
    summary[0]["summary"]["references"] = []
    assert not historical_citations(store, chat, new, rag, summaries=summary)
    with store.connect() as db:
        db.execute("DELETE FROM task_deliveries WHERE task_id=?", (old,))
    assert not historical_citations(store, chat, new, rag)


def test_display_restores_only_exact_archived_answer_and_never_changes_database(
    tmp_path,
):
    cfg, store, chat, old, new, rag = setup(tmp_path)
    ctx = session(cfg, store, chat, new, rag)
    raw = f"Rewritten conclusion {CID}."
    ctx.save_current([HumanMessage(content="Rewrite"), AIMessage(content=raw)])
    damaged = raw.replace(CID, "[未核实 Chunk ID]")
    finalize_context_turn(store, new, damaged, [], "completed")
    row = store.get_task(new)
    restored, refs = recover_display(store, row, damaged, rag)
    assert restored == raw and refs[0]["chunk_id"] == CID
    assert recover_display(store, row, "Altered " + damaged, rag) == (
        "Altered " + damaged,
        [],
    )
    assert recover_display(store, row, damaged, FullRag("changed")) == (damaged, [])
    with store.connect() as db:
        assert (
            db.execute(
                "SELECT answer FROM conversation_context_turns WHERE task_id=?", (new,)
            ).fetchone()[0]
            == damaged
        )


def test_legacy_page_archive_requires_actual_delivery_and_audited_reference(tmp_path):
    cfg, store, chat, old, new, rag = setup(tmp_path)
    with store.connect() as db:
        db.execute("CREATE TABLE task_page_receipts(task_id,cursor,response)")
        raw = json.loads(
            db.execute(
                "SELECT original_messages_json FROM conversation_context_turns WHERE task_id=?",
                (old,),
            ).fetchone()[0]
        )
        db.execute(
            "INSERT INTO task_page_receipts VALUES(?,?,?)",
            (old, "page", raw[2]["data"]["content"]),
        )
        db.execute(
            "UPDATE conversation_context_turns SET original_messages_json=? WHERE task_id=?",
            (json.dumps([raw[0], raw[-1]]), old),
        )
    assert historical_citations(store, chat, new, rag)
    with store.connect() as db:
        db.execute(
            "UPDATE conversation_context_turns SET references_json=? WHERE task_id=?",
            ("[]", old),
        )
    assert not historical_citations(store, chat, new, rag)
