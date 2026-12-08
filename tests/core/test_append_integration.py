import json
from langchain_core.messages import AIMessage
from test_research import config, FakeRAG, CHUNK_ID
from thesis_research.agent import ResearchAgent
from thesis_research.service import ResearchService
from thesis_research.store import ResearchStore
from thesis_research.context_updates import coverage_notice
from thesis_research.safety import TaskSafety


def test_next_turn_inherits_visible_original_without_reopening_tool(
    tmp_path, monkeypatch
):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    models = []

    class Model:
        def __init__(self):
            self.calls = 0

        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.calls += 1
            if len(models) == 1 and self.calls == 1:
                return AIMessage(
                    content="",
                    tool_calls=[
                        dict(name="search", id="firstread", args={"query": "内因果"})
                    ],
                )
            assert FakeRAG.row["text"] in "\n".join(str(m.content) for m in messages)
            assert "OTHER_CONVERSATION_SECRET" not in str(messages)
            return AIMessage(
                content=f"RESEARCH_COMPLETE: 作者讨论了内因果。\nSOURCES: {CHUNK_ID}"
            )

    def factory(cfg, rag, store):
        model = Model()
        models.append(model)
        return ResearchAgent(cfg, rag, store, model=model)

    def forbidden(*args, **kwargs):
        raise AssertionError("legacy memory must not run")

    monkeypatch.setattr(
        "thesis_research.memory_processor.ResearchMemoryProcessor.update_after_task",
        forbidden,
    )
    service = ResearchService(cfg, rag=FakeRAG(), store=store, agent_factory=factory)
    other = store.create_conversation()
    store.add_conversation_message(other, "user", "OTHER_CONVERSATION_SECRET")
    cid = store.create_conversation()
    first = service.ask("读一下测试论文", conversation_id=cid)
    assert first["status"] == "completed", first
    # A different service instance models reopening the chat/backend.
    service = ResearchService(cfg, rag=FakeRAG(), store=store, agent_factory=factory)
    second = service.ask("上文的论点是什么，沿用已读原文回答", conversation_id=cid)
    assert second["status"] == "completed", second
    assert second["tool_calls"] == 0
    assert second["references"][0]["chunk_id"] == CHUNK_ID
    assert models[-1].calls == 1
    with store.connect() as db:
        assert (
            db.execute(
                "SELECT COUNT(*) FROM task_history_sources WHERE task_id=?",
                (second["task_id"],),
            ).fetchone()[0]
            == 1
        )
        assert db.execute("SELECT COUNT(*) FROM research_memories").fetchone()[0] == 0
        assert (
            db.execute(
                "SELECT COUNT(*) FROM conversation_context_turns WHERE conversation_id=?",
                (cid,),
            ).fetchone()[0]
            == 2
        )


def test_coverage_is_factual_reminder_never_stops_task(tmp_path):
    from langchain_core.messages import ToolMessage

    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    task = store.create_task("文献综述", "AGENT", "test", cfg.agent_model)
    safety = TaskSafety(cfg, store, task)
    batch = [
        ToolMessage(
            content=json.dumps({"items": [FakeRAG.row]}),
            name="get_document_chunks",
            tool_call_id="a",
        )
    ]
    assert coverage_notice(safety, "文献综述", batch) == ""
    assert coverage_notice(safety, "文献综述", batch) == ""
    assert "不是停止要求" in coverage_notice(safety, "文献综述", batch)
    assert safety.state()["stop_reason"] is None
    for _ in range(30):
        coverage_notice(safety, "精读这一篇", batch)
    assert safety.state()["stop_reason"] is None


def test_online_sources_reopen_and_resume_keep_identity_and_actual_citations(tmp_path):
    from thesis_research.online_history import save, restore, cited_references
    from thesis_research.tinyfish import OnlinePaperReader
    from langchain_core.messages import ToolMessage

    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    cid = store.create_conversation()
    paper = {"source": "〔网1〕", "title": "已引用论文", "url": "https://example.org/a"}
    reader = OnlinePaperReader("", [paper], lambda: None, None)
    reader.pages = {"〔网1〕": [{"text": "原文"}]}
    reader.issued = {"page1": ("〔网1〕", 0)}
    reader.requests = 2
    reader.tokens_read = 20
    reader.delivered = {("〔网1〕", 0)}
    save(reader, store, cid, "task1")
    resumed = OnlinePaperReader("", [], lambda: None, None)
    restore(resumed, store, cid, "task1")
    assert resumed.delivered == {("〔网1〕", 0)} and resumed.requests == 2
    next_turn = OnlinePaperReader(
        "",
        [{"source": "〔网1〕", "title": "候选新论文", "url": "https://example.org/b"}],
        lambda: None,
        None,
    )
    restore(next_turn, store, cid, "task2")
    assert next_turn.papers["〔网1〕"] == paper
    assert next_turn.papers["〔网2〕"]["url"] == "https://example.org/b"
    assert next_turn.requests == 0
    assert cited_references(next_turn, "这是结论〔网1〕。") == [
        {"document": "已引用论文", "chunk_ids": []}
    ]
    task = store.create_task("文献综述", "AGENT", "test", cfg.agent_model)
    safety = TaskSafety(cfg, store, task)
    batch = [
        ToolMessage(
            content=json.dumps({"source": "〔网1〕", "passage": {"text": "原文"}}),
            name="read_online_paper",
            tool_call_id="online",
        )
    ]
    coverage_notice(safety, "文献综述", batch)
    assert safety.state()["coverage_documents"] == ["online:〔网1〕"]
