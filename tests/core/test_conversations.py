from __future__ import annotations

from pathlib import Path
import re

from thesis_research.config import ResearchConfig
from thesis_research.service import ResearchService
from thesis_research.store import ResearchStore
from thesis_research.ui import APP_CSS, build_app, format_work_log, queue_pdf_uploads

CHUNK_ID = "doc_aaaaaaaaaaaaaaaa_chunk_0001"


def config(tmp_path: Path) -> ResearchConfig:
    return ResearchConfig(
        data_dir=tmp_path,
        sqlite_path=tmp_path / "research.sqlite3",
        checkpoint_path=tmp_path / "checkpoints.sqlite3",
        agent_provider="deepseek",
        agent_model="deepseek-v4-pro",
        agent_api_base="https://example.invalid",
        agent_api_key="test",
    )


class FakeRAG:
    row = {
        "chunk_id": CHUNK_ID,
        "document_id": "doc_aaaaaaaaaaaaaaaa",
        "document_name": "概念研究.pdf",
        "pages": [12],
        "normalized_text": "修辞幻象指语言建构的象征性现实。",
        "text": "修辞幻象指语言建构的象征性现实。",
        "source_path": "D:/concept.pdf",
    }

    def get_chunk(self, chunk_id):
        return self.row if chunk_id == CHUNK_ID else None

    def list_documents(self):
        return []


class FakeAgent:
    histories = []

    def __init__(self, cfg, rag, store):
        self.store = store

    def run(self, task_id, question, leads, *, conversation_history=None):
        self.histories.append(conversation_history or [])
        self.store.record_read(task_id, CHUNK_ID)
        return {
            "status": "completed",
            "end_reason": "agent_finished",
            "result": f"RESEARCH_COMPLETE: 已研究：{question}。\nSOURCES: {CHUNK_ID}",
            "retrieval_method": "semantic_or_no_search",
        }


def test_all_new_turns_use_agent_and_history_survives_restart(tmp_path: Path):
    FakeAgent.histories = []
    cfg, rag = config(tmp_path), FakeRAG()
    service = ResearchService(cfg, rag=rag, agent_factory=FakeAgent)
    conversation = service.create_conversation()
    first = service.ask("查找修辞幻象的原文", conversation_id=conversation)
    second = service.ask("它与叙事陌生化有什么关系", conversation_id=conversation)
    assert first["task_kind"] == second["task_kind"] == "AGENT"
    assert first["route_reason"] == second["route_reason"] == "unified_agent"
    assert first["task_id"] != second["task_id"]
    assert any("修辞幻象" in x["content"] for x in FakeAgent.histories[1])
    assert all(e["phase"] != "路由" for e in second["events"])
    restarted = ResearchService(cfg, rag=rag, agent_factory=FakeAgent)
    recovered = restarted.get_conversation(conversation)
    assert [x["role"] for x in recovered["messages"]] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert len(recovered["tasks"]) == 2
    third = restarted.ask("再深入一点", conversation_id=conversation)
    assert (
        third["mode"] == "AGENT"
        and len(restarted.get_conversation(conversation)["messages"]) == 6
    )


def test_legacy_rag_explain_and_agent_records_still_display(tmp_path: Path):
    cfg, store = config(tmp_path), ResearchStore(tmp_path / "research.sqlite3")
    conversation = store.create_conversation()
    for mode, answer in [
        ("RAG", "找到 5 个原文 Chunk。"),
        ("EXPLAIN", "概念解释。"),
        ("AGENT", "研究回答。"),
    ]:
        task = store.create_task(
            "旧任务", mode, "legacy_route", "old-model", conversation
        )
        store.add_conversation_message(conversation, "user", "旧任务", task_id=task)
        store.finish_task(task, "completed", "legacy_finished", answer)
        store.add_conversation_message(conversation, "assistant", answer, task_id=task)
    service = ResearchService(cfg, rag=FakeRAG(), store=store, agent_factory=FakeAgent)
    recovered = service.get_conversation(conversation)
    assert [x["task_kind"] for x in recovered["tasks"]] == ["RAG", "EXPLAIN", "AGENT"]
    assert len(recovered["messages"]) == 6
    assert "找到 5 个原文 Chunk" in recovered["messages"][1]["display_content"]
    assert "历史摘要" in format_work_log(
        service.get_task(recovered["tasks"][0]["task_id"])
    )


def test_legacy_migration_uses_real_messages_only(tmp_path: Path):
    store = ResearchStore(tmp_path / "research.sqlite3")
    agent_id = store.create_task("旧的研究问题", "AGENT", "test", "deepseek-v4-pro")
    store.record_read(agent_id, CHUNK_ID)
    store.finish_task(
        agent_id, "completed", "agent_finished", f"完整回答。\nSOURCES: {CHUNK_ID}"
    )
    rag_id = store.create_task("旧的检索问题", "RAG", "test", "old-model")
    store.finish_task(rag_id, "completed", "rag_retrieval", "找到 5 个原文 Chunk。")
    assert store.migrate_legacy_agent_chats() == 1
    assert store.migrate_legacy_agent_chats() == 0
    assert store.get_task(agent_id)["conversation_id"] is not None
    assert store.get_task(rag_id)["conversation_id"] is None
    messages = store.conversation_messages(store.get_task(agent_id)["conversation_id"])
    assert [message["role"] for message in messages] == ["user", "assistant"]
    assert messages[1]["source_chunk_ids"] == [CHUNK_ID]


def test_ui_has_no_path_selection_and_keeps_readable_style(tmp_path: Path):
    service = ResearchService(config(tmp_path), rag=FakeRAG(), agent_factory=FakeAgent)
    app = build_app(service)
    components = app.config["components"]
    kinds = [item["type"] for item in components]
    labels = [item.get("props", {}).get("label") for item in components]
    assert "html" in kinds and "radio" not in kinds
    assert "研究路径" not in labels and "Agent 模型" not in labels
    assert "font-size: 18px" in APP_CSS
    chat = next(
        item["props"]
        for item in components
        if item.get("props", {}).get("elem_id") == "chat-workspace"
    )
    assert (
        "data-composer" in chat["html_template"]
        and "data-history" in chat["html_template"]
    )
    assert "历史研究任务" not in chat["html_template"]
    assert re.search(r"#library-documents\s*\{[^}]*\bmax-height\s*:\s*360px\b", APP_CSS)
    assert "已入库文献（点击展开或收起）" in labels
    assert "清空待入库列表" in [
        item.get("props", {}).get("value") for item in components
    ]
    assert "查看图片：输入 Image ID" not in labels
    assert "文献图片" not in labels
    assert "查看图片" not in [item.get("props", {}).get("value") for item in components]
    upload = next(
        item
        for item in components
        if item.get("props", {}).get("label", "").startswith("拖拽 PDF")
    )
    assert upload["props"]["file_count"] == "multiple"
    enqueue = next(
        item
        for item in app.config["dependencies"]
        if item.get("api_name") == "enqueue_and_clear"
    )
    ingest = next(
        item
        for item in app.config["dependencies"]
        if item.get("api_name") == "ingest_uploads"
    )
    assert upload["id"] in enqueue["inputs"]
    assert (upload["id"], "upload") in enqueue["targets"]
    assert upload["id"] in enqueue["outputs"]
    assert ingest["inputs"] == [enqueue["outputs"][0]]


def test_pdf_queue_keeps_separate_drops_and_deduplicates(tmp_path: Path):
    first, second, third = (tmp_path / f"{name}.pdf" for name in ("甲", "乙", "丙"))
    for path in (first, second, third):
        path.write_bytes(b"%PDF-1.4")
    queued, label = queue_pdf_uploads([], [str(first), str(second)])
    assert len(queued) == 2 and "甲.pdf" in label and "乙.pdf" in label
    queued, label = queue_pdf_uploads(queued, [str(second), str(third)])
    assert queued == [str(first), str(second), str(third)]
    assert "待入库：3 份 PDF" in label
    assert queue_pdf_uploads(queued, None)[0] == queued
