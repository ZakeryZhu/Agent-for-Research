from langchain_core.messages import AIMessage, HumanMessage
from thesis_research.agent import ResearchAgent, audit_agent_result
from thesis_research.citation_repair import inspect_draft
from thesis_research.quote_focus import resolve_focus
from thesis_research.conversation_context import (
    ConversationContext,
    finalize_context_turn,
)
from thesis_research.safety import TaskSafety
from thesis_research.store import ResearchStore
from test_research import config, FakeRAG, CHUNK_ID
from test_prompt_cache_layout import (
    CapturedModel,
    call,
    answer,
    prepare,
    assert_complete_tool_groups,
)


def test_bad_draft_reads_missing_chunk_then_corrects_without_fabricating_receipts(
    tmp_path,
):
    script = [
        answer(f"作者讨论了内因果〔{CHUNK_ID}〕。"),
        call(
            "get_chunk",
            dict(chunk_id=CHUNK_ID, purpose="核对草稿所称的内因果论断"),
            "repair-read",
        ),
        answer(f"该文讨论内因果〔{CHUNK_ID}〕。"),
    ]
    model = CapturedModel(script)
    cfg, store, tid, agent = prepare(tmp_path, model)
    result = agent.run(tid, "解释这一观点")
    assert result["status"] == "completed", result
    assert "核验未通过" in model.requests[1]["messages"][-1].content
    assert CHUNK_ID in store.read_ids(tid)
    assert len(model.requests) == 3
    with store.connect() as db:
        assert (
            db.execute(
                "SELECT COUNT(*) FROM task_deliveries WHERE task_id=?", (tid,)
            ).fetchone()[0]
            == 1
        )
        assert [
            r[0]
            for r in db.execute(
                "SELECT kind FROM task_model_responses WHERE task_id=? ORDER BY request_number",
                (tid,),
            )
        ] == ["main", "citation_repair", "citation_repair"]
    for request in model.requests:
        assert_complete_tool_groups(request["messages"])
    assert (
        audit_agent_result(result["result"], tid, agent.rag, store)[1][0]["chunk_id"]
        == CHUNK_ID
    )


def test_repair_failure_is_bounded_and_does_not_hide_warning_but_keep_claim(tmp_path):
    invalid = "doc_bbbbbbbbbbbbbbbb_chunk_0003"
    model = CapturedModel([answer(f"未经支持的强结论〔{invalid}〕。")] * 3)
    cfg, store, tid, agent = prepare(tmp_path, model)
    result = agent.run(tid, "核对")
    assert result["end_reason"] == "citation_verification_incomplete"
    assert "未经支持的强结论" not in result["result"]
    assert "未核实 Chunk ID" not in result["result"]
    assert store.read_ids(tid) == [] and len(model.requests) == 3


def test_citation_server_outage_keeps_original_draft_and_marks_it_pending(
    tmp_path, monkeypatch
):
    import httpx
    from openai import InternalServerError
    from thesis_research.workspace import ChatWorkspace
    from types import SimpleNamespace

    def script(step, messages):
        if step == 1:
            return answer(f"草稿原文。第二处论点〔{CHUNK_ID}〕。")
        raise InternalServerError(
            "test",
            response=httpx.Response(
                503, request=httpx.Request("POST", "https://offline.invalid")
            ),
            body=None,
        )

    model = CapturedModel(script)
    cfg, store, tid, agent = prepare(tmp_path, model)
    monkeypatch.setattr(TaskSafety, "_wait_before_retry", lambda *a: None)
    result = agent.run(tid, "核对")
    assert len(model.requests) == 5
    assert result["end_reason"] == "model_request_failed"
    assert "草稿原文" in result["result"]
    assert not store.read_ids(tid)
    view = ChatWorkspace(SimpleNamespace(store=store))
    monkeypatch.setattr(view, "_review_presentation", lambda *a: None)
    row = dict(
        role="assistant",
        task_id=tid,
        message_id=1,
        stream_seq=1,
        created_at="2026-01-01 00:00:00",
        content=result["result"],
    )
    task = dict(result, task_id=tid, model="test", mode="AGENT")
    shown = view._message(row, task)
    assert shown["model_retry"]["citation_pending"]
    assert "尚待核对" in shown["incomplete_notice"]
    assert "草稿原文" in shown["text"]


def save_quoted_turn(cfg, store, chat, rag, raw, visible):
    tid = store.create_task("前一轮综述", "AGENT", "test", cfg.agent_model, chat)
    store.add_conversation_message(chat, "user", "前一轮综述", task_id=tid)
    mid = store.add_conversation_message(chat, "assistant", visible, task_id=tid)
    ctx = ConversationContext(
        cfg, store, rag, TaskSafety(cfg, store, tid), None, chat, tid
    )
    ctx.save_current([HumanMessage("前一轮综述"), AIMessage(raw)])
    finalize_context_turn(store, tid, visible, [], "completed")
    store.finish_task(tid, "completed", "done", visible)
    return tid, mid


def test_selected_one_paragraph_uses_its_original_id_after_intervening_followups(
    tmp_path,
):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    rag = FakeRAG()
    extra = "doc_bbbbbbbbbbbbbbbb_chunk_0001"
    raw = f"Lee 的分析〔{extra}〕。\n\nCheng 的学位论文研究知识生产〔{CHUNK_ID}〕。"
    visible = raw.replace(CHUNK_ID, "[未核实 Chunk ID]")
    old, mid = save_quoted_turn(cfg, store, chat, rag, raw, visible)
    prior = store.create_task("上段出处", "AGENT", "test", cfg.agent_model, chat)
    store.add_conversation_message(chat, "user", "上段出处", task_id=prior)
    store.add_conversation_message(
        chat, "assistant", f"Lee 等三篇。〔{extra}〕", task_id=prior
    )
    store.finish_task(prior, "completed", "done", f"Lee 等三篇。〔{extra}〕")
    quote = dict(
        source_type="assistant",
        source_message_id=mid,
        conversation_id=chat,
        text="Cheng 的学位论文研究知识生产〔来源待核对〕。",
    )
    tid, _, _ = store.prepare_chat_turn(
        chat, "这出自哪篇文献", cfg.agent_model, "quoted-source-1", quote
    )
    focus = resolve_focus(store, tid, "这出自哪篇文献")
    assert focus["chunk_ids"] == [CHUNK_ID] and focus["source_task_id"] == old
    assert focus["source_only"] and not store.read_ids(tid)
    model = CapturedModel(
        [
            call(
                "get_chunk",
                dict(chunk_id=CHUNK_ID, purpose="核对当前选区唯一出处"),
                "read",
            ),
            answer(f"选区对应的文献〔{CHUNK_ID}〕。"),
        ]
    )
    agent = ResearchAgent(cfg, rag, store, model=model)
    result = agent.run(tid, "这出自哪篇文献")
    assert result["status"] == "completed"
    latest = [m.content for m in model.requests[0]["messages"] if m.type == "human"][-1]
    assert CHUNK_ID in latest and "当前选区定位" in latest
    assert "上一轮实际引用" not in latest
    assert inspect_draft(
        f"Cheng〔{CHUNK_ID}〕；Lee〔{extra}〕。",
        [dict(chunk_id=CHUNK_ID), dict(chunk_id=extra)],
        focus,
    )["outside_selected_passage"] == [extra.split("_chunk_")[0]]
    assert (
        inspect_draft(f"Cheng〔{CHUNK_ID}〕。", [dict(chunk_id=CHUNK_ID)], focus) == {}
    )
    # Same task, new store instance: selection identity survives closing chat.
    assert resolve_focus(ResearchStore(cfg.sqlite_path), tid, "这出自哪篇文献") == focus


def test_changed_archived_answer_and_multisource_partial_selection_are_not_guessed(
    tmp_path,
):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    rag = FakeRAG()
    b = "doc_bbbbbbbbbbbbbbbb_chunk_0001"
    raw = f"共同分析的前半句〔{CHUNK_ID}〕，另一个判断〔{b}〕。"
    _, mid = save_quoted_turn(cfg, store, chat, rag, raw, raw)
    quote = dict(
        source_type="assistant",
        source_message_id=mid,
        conversation_id=chat,
        text="共同分析的前半句",
    )
    tid, _, _ = store.prepare_chat_turn(
        chat, "这是哪篇", cfg.agent_model, "partial-source", quote
    )
    assert resolve_focus(store, tid, "这是哪篇")["chunk_ids"] == []
    store.finish_task(tid, "completed", "done", "Partial selection not guessed")
    quote["conversation_id"] = "another-chat"
    tid, _, _ = store.prepare_chat_turn(
        chat, "这是哪篇", cfg.agent_model, "foreign-source", quote
    )
    assert resolve_focus(store, tid, "这是哪篇") is None
