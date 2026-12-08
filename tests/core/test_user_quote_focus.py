import json

from langchain_core.messages import HumanMessage
from thesis_research.agent import ResearchAgent
from thesis_research.quote_focus import resolve_focus, append_focus
from thesis_research.citation_repair import repair_instruction
from thesis_research.store import ResearchStore
from test_research import config, FakeRAG
from test_prompt_cache_layout import CapturedModel, answer


def exchange(store, cfg, chat, question, response=None):
    tid = store.create_task(question, "AGENT", "test", cfg.agent_model, chat)
    mid = store.add_conversation_message(chat, "user", question, task_id=tid)
    if response is not None:
        store.add_conversation_message(chat, "assistant", response, task_id=tid)
        store.finish_task(tid, "completed", "done", response)
    return tid, mid


def scenario(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    old, mid = exchange(
        store,
        cfg,
        chat,
        "这篇文献讲的什么",
        "仇峰《译笔生花，活译〈受活〉》（2020）分析译例。",
    )
    exchange(store, cfg, chat, "在知网找越新越好的文献", "推荐2026年的四篇文献。")
    quote = dict(
        conversation_id=chat,
        source_message_id=mid,
        source_type="user",
        text="这篇文献讲的什么",
    )
    tid, _, _ = store.prepare_chat_turn(
        chat,
        "这个问题的回答还是不够细致 太粗糙了",
        cfg.agent_model,
        "quote-user",
        quote,
    )
    return cfg, store, chat, old, mid, tid, quote


def test_user_quote_pairs_by_identity_despite_intervening_turn_and_survives_restart(
    tmp_path,
):
    cfg, store, chat, old, mid, tid, quote = scenario(tmp_path)
    focus = resolve_focus(store, tid, "这个问题的回答还是不够细致 太粗糙了")
    assert focus["source_task_id"] == old and focus["source_message_id"] == mid
    assert (
        "仇峰" in focus["associated_answer"]
        and "2026" not in focus["associated_answer"]
    )
    assert not focus["source_only"] and not focus["exact"] and store.read_ids(tid) == []
    assert resolve_focus(ResearchStore(cfg.sqlite_path), tid, "展开") == focus
    model = CapturedModel([answer("下面展开仇峰这篇论文的分析。")])
    result = ResearchAgent(cfg, FakeRAG(), store, model=model).run(
        tid, "这个问题的回答还是不够细致 太粗糙了"
    )
    assert result["status"] == "completed"
    sent = [m.content for m in model.requests[0]["messages"] if m.type == "human"][-1]
    assert (
        "当前追问对象" in sent
        and "仇峰" in sent
        and "不能被中间或最近一轮问答替换" in sent
    )
    assert "上一轮实际引用" not in sent


def test_repeated_question_text_and_second_quoted_followup_do_not_rebind(tmp_path):
    cfg, store, chat, old, mid, tid, quote = scenario(tmp_path)
    store.finish_task(tid, "completed", "done", "expanded")
    exchange(store, cfg, chat, quote["text"], "这是另一篇同名问题对应的回答。")
    next_id, _, _ = store.prepare_chat_turn(
        chat, "再讲一下它的方法", cfg.agent_model, "quote-again", quote
    )
    assert resolve_focus(store, next_id, "再讲一下它的方法")["source_task_id"] == old
    assert (
        "仇峰" in resolve_focus(store, next_id, "再讲一下它的方法")["associated_answer"]
    )


def test_missing_associated_answer_never_borrows_neighbour(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    old, mid = exchange(store, cfg, chat, "未完成的问题")
    store.finish_task(old, "failed", "interrupted", "")
    exchange(store, cfg, chat, "相邻问题", "不能借用的回答")
    quote = dict(
        conversation_id=chat,
        source_message_id=mid,
        source_type="user",
        text="未完成的问题",
    )
    tid, _, _ = store.prepare_chat_turn(chat, "继续", cfg.agent_model, "missing", quote)
    focus = resolve_focus(store, tid, "继续")
    assert focus["associated_answer"] == "" and focus["answer_message_id"] is None
    assert "不能借用的回答" not in append_focus(HumanMessage("继续"), focus).content


def test_tampered_selection_and_foreign_or_wrong_role_are_rejected(tmp_path):
    cfg, store, chat, old, mid, tid, quote = scenario(tmp_path)
    for changes in [
        dict(text="不是原文"),
        dict(conversation_id="foreign"),
        dict(source_type="assistant"),
    ]:
        with store.connect() as db:
            db.execute(
                "UPDATE conversation_messages SET quote_json=? WHERE task_id=? AND role=?",
                (json.dumps(quote | changes), tid, "user"),
            )
        assert resolve_focus(store, tid, "继续") is None


def test_english_followup_and_citation_repair_keep_expansion_task(tmp_path):
    cfg, store, chat, old, mid, tid, quote = scenario(tmp_path)
    focus = resolve_focus(store, tid, "Please expand the answer to this question.")
    assert focus["source_task_id"] == old
    instruction = repair_instruction({"unverified_chunk_ids": ["x"]}, focus, [])
    assert "不要把扩写任务缩成只列出处" in instruction
    assert "只回答这次选区的出处" not in instruction


def test_long_answer_anchor_is_explicit_excerpt_and_does_not_modify_history(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    chat = store.create_conversation()
    content = "原始题名" + "甲" * 30000 + "结尾限制"
    _, mid = exchange(store, cfg, chat, "说明方法", content)
    quote = dict(
        conversation_id=chat, source_message_id=mid, source_type="user", text="方法"
    )
    tid, _, _ = store.prepare_chat_turn(chat, "详细点", cfg.agent_model, "long", quote)
    focus = resolve_focus(store, tid, "详细点")
    assert (
        focus["answer_excerpted"]
        and "原始题名" in focus["associated_answer"]
        and "结尾限制" in focus["associated_answer"]
    )
    with store.connect() as db:
        assert (
            db.execute(
                "SELECT content FROM conversation_messages WHERE message_id=?",
                (focus["answer_message_id"],),
            ).fetchone()[0]
            == content
        )
