import copy
import json
from types import SimpleNamespace

from langchain_core.messages import HumanMessage, messages_from_dict, messages_to_dict
from thesis_research.citation_context import append_verified_bibliography

CID = "doc_aaaaaaaaaaaaaaaa_chunk_0001"
DOC = "doc_aaaaaaaaaaaaaaaa"


def setup(monkeypatch):
    calls, events = [], []

    class Resolver:
        def __init__(self, registry):
            pass

        def resolve_many(self, sources):
            calls.append(sources)
            return {
                DOC: dict(
                    authors=["林青"],
                    year="2018",
                    bibliography_verified_fields=["authors", "year"],
                )
            }

    monkeypatch.setattr("zotero_research.bibliography.BibliographyResolver", Resolver)
    previous = dict(
        task_id="old",
        conversation_id="chat",
        ordinal=1,
        completed=True,
        answer="林青（2017）的观点。",
        references_json=json.dumps([{"chunk_ids": [CID]}]),
    )
    session = SimpleNamespace(conversation_id="chat", turns=[previous])
    rag = SimpleNamespace(
        registry=object(),
        snapshot={"sources": [{"document_id": DOC}]},
        get_chunk=lambda cid: {"document_id": DOC} if cid == CID else None,
    )
    store = SimpleNamespace(record_event=lambda *args: events.append(args))
    return session, rag, store, calls, events


def test_followup_appends_once_without_mutating_history_and_resume_reuses_snapshot(
    monkeypatch,
):
    session, rag, store, calls, events = setup(monkeypatch)
    history = copy.deepcopy(session.turns)
    original = HumanMessage("当前问题：重写")
    updated = append_verified_bibliography(original, session, rag, store, "new")
    assert updated.content.startswith(original.content + "\n\n")
    assert "2018" in updated.content and DOC in updated.content
    assert "不是新正文证据" in updated.content
    assert session.turns == history and original.content == "当前问题：重写"
    restored = messages_from_dict(messages_to_dict([updated]))[0]
    assert (
        append_verified_bibliography(restored, session, rag, store, "new", resume=True)
        == restored
    )
    assert (
        append_verified_bibliography(restored, session, rag, store, "new") == restored
    )
    assert len(calls) == 1 and len(events) == 1


def test_quantity_only_followups_do_not_erase_last_sourced_bibliography(monkeypatch):
    session, rag, store, calls, events = setup(monkeypatch)
    session.turns += [
        dict(
            task_id="count" + str(n),
            conversation_id="chat",
            ordinal=n,
            completed=True,
            answer="合计24篇。",
            references_json="[]",
        )
        for n in [2, 3]
    ]
    result = append_verified_bibliography(
        HumanMessage("再重写综述"), session, rag, store, "new"
    )
    assert DOC in result.content and events[0][3]["source_task_id"] == "old"


def test_current_scope_and_authorization_both_required(monkeypatch):
    session, rag, store, calls, events = setup(monkeypatch)
    original = HumanMessage("换范围")
    rag.snapshot = {"sources": []}
    result = append_verified_bibliography(original, session, rag, store, "new")
    assert "检查不通过的历史引用" in result.content and CID in result.content
    rag.snapshot = {"sources": [{"document_id": DOC}]}
    rag.get_chunk = lambda _: None
    assert (
        "检查不通过的历史引用"
        in append_verified_bibliography(original, session, rag, store, "new").content
    )
    assert not calls


def test_delivered_bibliography_appends_changed_fields_only(monkeypatch):
    from thesis_research.citation_context import delivered_bibliography
    from langchain_core.messages import ToolMessage

    _, rag, _, calls, _ = setup(monkeypatch)
    supplied = [
        ToolMessage(
            content=json.dumps(
                {"items": [dict(chunk_id=CID, pages=[2], text="实际原文")]}
            ),
            tool_call_id="r",
        )
    ]
    prior = {}
    state, messages = delivered_bibliography(prior, supplied, rag)
    assert prior == {} and len(messages) == 1 and "2018" in messages[0].content
    assert delivered_bibliography(state, supplied, rag) == (state, [])
    rag.snapshot = {"sources": []}
    assert delivered_bibliography({}, supplied, rag) == ({}, [])


def test_foreign_chat_missing_source_and_unverified_fields_do_not_leak(monkeypatch):
    session, rag, store, calls, events = setup(monkeypatch)
    original = HumanMessage("新问题")
    session.turns[0]["conversation_id"] = "other"
    assert (
        append_verified_bibliography(original, session, rag, store, "new") == original
    )
    session.turns[0]["conversation_id"] = "chat"
    session.turns[0]["references_json"] = "[]"
    assert (
        append_verified_bibliography(original, session, rag, store, "new") == original
    )
    assert not calls


def test_optional_enrichment_failure_preserves_user_task(monkeypatch):
    session, rag, store, calls, events = setup(monkeypatch)

    def failure(*args):
        raise RuntimeError("local metadata unavailable")

    monkeypatch.setattr("zotero_research.bibliography.BibliographyResolver", failure)
    original = HumanMessage("继续")
    assert (
        append_verified_bibliography(original, session, rag, store, "new") == original
    )
    assert events[0][2] == "书目信息补充不可用"


def test_actual_agent_request_keeps_system_and_old_history_unchanged(
    monkeypatch, tmp_path
):
    from test_prompt_cache_layout import CapturedModel, prepare, answer, CatalogueRAG

    session, rag, _, calls, _ = setup(monkeypatch)

    class RAG(CatalogueRAG):
        registry = rag.registry
        snapshot = rag.snapshot

    model = CapturedModel([answer()])
    cfg, store, tid, agent = prepare(
        tmp_path,
        model,
        question="重新写",
        rag=RAG(),
        history_text="林青（2017）的观点。",
    )
    # Saved legacy source IDs become genuine context references on import.
    with store.connect() as db:
        db.execute(
            "UPDATE conversation_messages SET source_chunk_ids_json=? WHERE role='assistant'",
            (json.dumps([CID]),),
        )
    result = agent.run(tid, "重新写")
    assert result["status"] == "completed"
    messages = model.requests[0]["messages"]
    assert messages[0].type == "system" and "已核实书目信息" not in messages[0].content
    assert any(m.content == "林青（2017）的观点。" for m in messages)
    latest = next(m for m in reversed(messages) if m.type == "human")
    assert latest.content.startswith("本轮用户问题") and "2018" in latest.content
    assert sum("已核实书目信息" in str(m.content) for m in messages) == 1


def test_failed_historical_citation_is_flagged_without_forging_receipt(monkeypatch):
    from thesis_research.citation_context import rejected_historical_citations

    session, rag, store, calls, events = setup(monkeypatch)
    bad = "doc_bbbbbbbbbbbbbbbb_chunk_0001"
    turn = session.turns[0]
    turn["answer"] = "可信结论〔" + CID + "〕；未核实结论〔[未核实 Chunk ID]〕。"
    raw = "RESEARCH_COMPLETE: " + turn["answer"].replace("[未核实 Chunk ID]", bad)
    turn["original_messages_json"] = json.dumps(
        [{"type": "ai", "data": {"content": raw}}]
    )
    original = copy.deepcopy(turn)
    assert rejected_historical_citations(turn) == [bad]
    out = append_verified_bibliography(
        HumanMessage("继续"), session, rag, store, "next"
    )
    assert bad in out.content and "未通过真实阅读记录校验" in out.content
    assert turn == original and events[-1][3]["rejected_history_citations"] == 1
    turn["answer"] += "正文后来被编辑。"
    assert rejected_historical_citations(turn) == []
