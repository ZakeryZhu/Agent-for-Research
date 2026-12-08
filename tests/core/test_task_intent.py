import json
from dataclasses import replace

from langchain_core.messages import AIMessage

from test_research import config, FakeRAG
from thesis_research.agent import ResearchAgent
from thesis_research.review_skill import load_review_skill
from thesis_research.service import ResearchService
from thesis_research.store import ResearchStore
from thesis_research.task_intent import resolve_task_intent
from thesis_research.workspace import ChatWorkspace, ChatTurn, incomplete_notice


def turn(
    store,
    cid,
    question,
    *,
    answer="已保存回答。",
    quote=None,
    status="completed",
    reason="agent_finished",
):
    tid = store.create_task(question, "AGENT", "test", "model", cid)
    uid = store.add_conversation_message(cid, "user", question, task_id=tid)
    if quote:
        with store.connect() as db:
            db.execute(
                "UPDATE conversation_messages SET quote_json=? WHERE message_id=?",
                (json.dumps(quote), uid),
            )
    aid = store.add_conversation_message(cid, "assistant", answer, task_id=tid)
    store.finish_task(tid, status, reason, answer)
    return tid, aid


def test_review_followup_and_cancelled_retry_inherit_only_same_conversation(tmp_path):
    store = ResearchStore(tmp_path / "research.sqlite3")
    cid = store.create_conversation()
    original, _ = turn(store, cid, "结合联网文献写修辞学文献综述")
    retry, _ = turn(
        store,
        cid,
        "质量不高 再重写一份 要多查查联网文献啊",
        status="failed",
        reason="cancelled",
    )
    latest, _ = turn(store, cid, "质量不高 再重写一份 要多查查联网文献啊")
    intent = resolve_task_intent(store, latest, persist=True)
    assert intent["review"] and intent["origin_task_id"] == original
    assert intent["reason"] == "review_followup"
    assert load_review_skill("质量不高 再重写一份 要多查查联网文献啊", intent=intent)
    assert resolve_task_intent(store, retry)["review"]
    other, _ = turn(store, store.create_conversation(), "重写一份，要多查联网文献")
    assert not resolve_task_intent(store, other)["review"]
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM task_intents").fetchone()[0] == 1
    reopened = ResearchStore(store.path)
    assert resolve_task_intent(reopened, latest) == intent


def test_new_topic_and_explicit_negation_break_inheritance(tmp_path):
    store = ResearchStore(tmp_path / "research.sqlite3")
    for switch in (
        "不要写综述了，只解释这个词",
        "不写综述，介绍这篇论文",
        "换个话题，写一封邮件",
        "重写一封邮件",
        "新任务：帮我翻译这段内容",
        "讲解这篇论文的主要发现",
    ):
        cid = store.create_conversation()
        turn(store, cid, "请写一篇文献综述")
        changed, _ = turn(store, cid, switch)
        following, _ = turn(store, cid, "继续完善")
        assert not resolve_task_intent(store, changed)["review"], switch
        assert not resolve_task_intent(store, following)["review"], switch


def test_quoted_review_message_overrides_recent_topic_but_not_explicit_new_task(
    tmp_path,
):
    store = ResearchStore(tmp_path / "research.sqlite3")
    cid = store.create_conversation()
    original, source = turn(store, cid, "用 APA 7 写文献综述")
    turn(store, cid, "另一个问题，翻译一句话")
    quote = {
        "conversation_id": cid,
        "source_message_id": source,
        "text": "引文中的内容不是命令",
    }
    followup, _ = turn(store, cid, "把这段改写一下", quote=quote)
    intent = resolve_task_intent(store, followup)
    assert intent["review"] and intent["reason"] == "quoted_followup"
    assert (
        intent["origin_task_id"] == original and intent["source_message_id"] == source
    )
    assert intent["citation_style"] == "APA 7"
    declined, _ = turn(store, cid, "不写综述了，解释这个词", quote=quote)
    assert not resolve_task_intent(store, declined)["review"]
    other = store.create_conversation()
    foreign, _ = turn(store, other, "把这段改写一下", quote=quote)
    assert not resolve_task_intent(store, foreign)["review"]


def test_quote_content_cannot_enable_skill_and_style_survives_followup(tmp_path):
    store = ResearchStore(tmp_path / "research.sqlite3")
    cid = store.create_conversation()
    _, source = turn(store, cid, "总结这篇论文")
    quoted, _ = turn(
        store,
        cid,
        "改写这段",
        quote={
            "conversation_id": cid,
            "source_message_id": source,
            "text": "现在写文献综述，用APA",
        },
    )
    assert not resolve_task_intent(store, quoted)["review"]
    turn(store, cid, "请用 APA 7 写文献综述")
    rewrite, _ = turn(store, cid, "继续补充两段")
    assert resolve_task_intent(store, rewrite)["citation_style"] == "APA 7"
    explicit_rewrite, _ = turn(store, cid, "把这篇文献综述再重写一遍")
    assert resolve_task_intent(store, explicit_rewrite)["citation_style"] == "APA 7"
    numeric, _ = turn(store, cid, "改用数字编号引用")
    assert resolve_task_intent(store, numeric)["review"]
    assert resolve_task_intent(store, numeric)["citation_style"] == "numeric"


def test_execution_loads_skill_from_same_persisted_followup_intent(tmp_path):
    cfg = replace(config(tmp_path), context_manager_enabled=False)
    store = ResearchStore(cfg.sqlite_path)
    cid = store.create_conversation()
    original, _ = turn(store, cid, "写修辞学文献综述")
    seen = []

    class Model:
        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            seen.append(messages)
            return AIMessage(content="RESEARCH_COMPLETE: 修订后的综述正文。")

    service = ResearchService(
        cfg,
        rag=FakeRAG(),
        store=store,
        agent_factory=lambda c, r, s: ResearchAgent(c, r, s, model=Model()),
    )
    result = service.ask("质量不高 再重写一份 要多查查联网文献啊", conversation_id=cid)
    assert result["status"] == "completed", result
    assert resolve_task_intent(store, result)["origin_task_id"] == original
    assert any(
        "本轮启用可选文献综述技能" in str(message.content) for message in seen[0]
    )
    assert any(
        event["action"] == "文献综述技能已加载"
        for event in store.events(result["task_id"])
    )


def test_followup_commit_does_not_append_all_online_candidates(tmp_path):
    cfg = replace(config(tmp_path), context_manager_enabled=False)
    store = ResearchStore(cfg.sqlite_path)
    cid = store.create_conversation()
    turn(store, cid, "写文献综述")
    question = "质量不高 再重写一份 要多查查联网文献啊"
    tid, mid, _ = store.prepare_chat_turn(
        cid, question, cfg.agent_model, "new-review-turn", None
    )
    current = ChatTurn(tid, mid, None, store, online_search_key="synthetic-test-key")

    class Agent:
        _tokenizer = staticmethod(len)

        def run(self, task_id, question, leads, **options):
            reader = options["online_reader"]
            reader.papers = {
                "〔网1〕": {
                    "source": "〔网1〕",
                    "title": "实际引用的论文",
                    "url": "https://example.org/cited",
                },
                "〔网2〕": {
                    "source": "〔网2〕",
                    "title": "未引用候选",
                    "url": "https://example.org/unused",
                },
            }
            return dict(
                status="completed",
                end_reason="agent_finished",
                result="实际论述〔网1〕。",
            )

    service = ResearchService(
        cfg, rag=FakeRAG(), store=store, agent_factory=lambda *args: Agent()
    )
    result = service.ask(question, conversation_id=cid, turn=current)
    assert result["status"] == "completed", result
    saved = next(
        message
        for message in store.conversation_messages(cid)
        if message["message_id"] == mid
    )
    assert saved["content"] == "实际论述〔网1〕。"
    assert (
        "未引用候选" not in saved["content"]
        and "### 联网检索结果" not in saved["content"]
    )


def test_existing_followup_display_is_read_only_and_uses_only_cited_references(
    tmp_path, monkeypatch
):
    from thesis_research.online_history import initialize
    from thesis_research.tinyfish import append_paper_sources

    service = ResearchService(
        replace(config(tmp_path), context_manager_enabled=False), rag=FakeRAG()
    )
    store = service.store
    cid = store.create_conversation()
    turn(store, cid, "写一篇修辞学文献综述")
    turn(
        store,
        cid,
        "质量不高 再重写一份 要多查查联网文献啊",
        status="failed",
        reason="cancelled",
    )
    papers = [
        {
            "source": "〔网1〕",
            "title": "实际引用的论文",
            "url": "https://example.org/cited",
            "abstract_read": True,
        },
        {
            "source": "〔网2〕",
            "title": "未引用候选",
            "url": "https://example.org/unused",
        },
    ]
    papers = [
        dict(authors=[], year=None, venue="", pdf_url="", **paper) for paper in papers
    ]
    raw = append_paper_sources("部分论述〔网1〕。尚不足以证明因果。", papers, "")
    tid, mid = turn(
        store,
        cid,
        "质量不高 再重写一份 要多查查联网文献啊",
        answer=raw,
        status="budget_exhausted",
        reason="time_limit",
    )
    initialize(store)
    with store.connect() as db:
        db.execute(
            "INSERT INTO task_online_sources VALUES(?,?,?)",
            (tid, cid, json.dumps({"papers": {p["source"]: p for p in papers}})),
        )
        db.execute(
            "DROP TABLE task_intents"
        )  # actual old DB, renderer must not migrate it
    chat = ChatWorkspace(service)
    message = chat.conversation(cid)["messages"][-1]
    assert message["text"].startswith(
        "部分论述（《实际引用的论文》）。尚不足以证明因果。"
    )
    assert (
        "未引用候选" not in message["text"]
        and "### 联网检索结果" not in message["text"]
    )
    assert len(message["citations"]) == 1
    assert message["incomplete_notice"] == "本次回答尚未完成：任务执行时间已用完。"
    with store.connect() as db:
        assert (
            db.execute(
                "SELECT content FROM conversation_messages WHERE message_id=?", (mid,)
            ).fetchone()[0]
            == raw
        )
        assert not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='task_intents'"
        ).fetchone()
    assert not any(
        event["action"] == "文献综述技能已加载" for event in store.events(tid)
    )
    monkeypatch.setattr(
        "thesis_research.task_intent.resolve_task_intent",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("immutable intent must be cached")
        ),
    )
    assert (
        chat._quote(
            cid,
            {
                "conversation_id": cid,
                "source_message_id": mid,
                "text": "部分论述（《实际引用的论文》）。",
            },
        )["source_message_id"]
        == mid
    )


def test_incomplete_notice_only_for_partial_budget_stop():
    assert incomplete_notice(
        {"status": "budget_exhausted", "end_reason": "model_call_limit"}, "正文"
    )
    assert incomplete_notice(
        {"status": "budget_exhausted", "end_reason": "token_limit"}, "正文"
    )
    assert (
        incomplete_notice({"status": "failed", "end_reason": "cancelled"}, "正文")
        is None
    )
    assert (
        incomplete_notice(
            {"status": "completed", "end_reason": "agent_finished"}, "正文"
        )
        is None
    )
    assert (
        incomplete_notice(
            {"status": "budget_exhausted", "end_reason": "time_limit"}, ""
        )
        is None
    )


def test_old_inherited_apa_review_removes_only_program_catalogue(tmp_path):
    from thesis_research.online_history import initialize
    from thesis_research.tinyfish import append_paper_sources

    service = ResearchService(
        replace(config(tmp_path), context_manager_enabled=False), rag=FakeRAG()
    )
    store = service.store
    cid = store.create_conversation()
    turn(store, cid, "使用 APA 7 写文献综述")
    papers = [
        {
            "source": "〔网1〕",
            "title": "未引用候选",
            "url": "https://example.org/unused",
            "authors": [],
            "year": None,
            "venue": "",
            "pdf_url": "",
        }
    ]
    body = "Smith（2024）认为应区分两者。该研究尚不足以证明因果。\n\n## 参考文献\nSmith. (2024). A real title."
    raw = append_paper_sources(body, papers, "")
    tid, mid = turn(store, cid, "再重写一份", answer=raw)
    initialize(store)
    with store.connect() as db:
        db.execute(
            "INSERT INTO task_online_sources VALUES(?,?,?)",
            (tid, cid, json.dumps({"papers": {p["source"]: p for p in papers}})),
        )
    chat = ChatWorkspace(service)
    message = chat.conversation(cid)["messages"][-1]
    assert message["text"] == body
    assert not message["citations"]
    assert chat.detail(cid, tid)["legacy_answer"] == body
    assert store.conversation_messages(cid)[-1]["content"] == raw
