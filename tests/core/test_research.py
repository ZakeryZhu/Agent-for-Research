from __future__ import annotations

from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import time

import pytest
from langchain_core.messages import AIMessage

from thesis_research.agent import ResearchAgent, SYSTEM_PROMPT, audit_agent_result
from thesis_research.config import ResearchConfig
from thesis_research.retrieval import RetrievalAdapter
from thesis_research.service import ResearchService
from thesis_research.store import ResearchStore
from thesis_research.ui import format_response, format_work_log
from thesis_rag.embedding import EmbeddingServiceError
from thesis_rag.metadata import MetadataStore


CHUNK_ID = "doc_aaaaaaaaaaaaaaaa_chunk_0001"


def config(tmp_path: Path, *, tool_limit: int = 30) -> ResearchConfig:
    return ResearchConfig(
        data_dir=tmp_path,
        sqlite_path=tmp_path / "research.sqlite3",
        checkpoint_path=tmp_path / "graph.sqlite3",
        agent_provider="siliconflow",
        agent_model="deepseek-ai/DeepSeek-V3.2",
        agent_api_base="https://api.siliconflow.cn/v1",
        agent_api_key="test",
        tool_limit=tool_limit,
        model_context_tokens=1_000_000,
        model_max_output_tokens=20000,
        tokenizer_name="cl100k_base",
    )


def last_tool_content(messages):
    """Read the latest tool reply independently of trailing context messages."""
    return next(
        message.content for message in reversed(messages) if message.type == "tool"
    )


def human_text(messages):
    """Task snapshots and research/status supplements are data, not system rules."""
    return "\n".join(
        str(message.content) for message in messages if message.type == "human"
    )


class FakeRAG:
    row = {
        "chunk_id": CHUNK_ID,
        "document_id": "doc_aaaaaaaaaaaaaaaa",
        "document_name": "测试论文.pdf",
        "pages": [3],
        "normalized_text": "作者讨论了内因果。",
        "text": "作者讨论了内因果。",
        "source_path": r"D:\test.pdf",
        "score": 0.21,
        "score_semantics": "cosine_distance_lower_is_better",
    }

    def search(self, query: str, top_k: int = 5, document_id: str | None = None):
        return [self.row]

    def get_chunk(self, chunk_id: str):
        return self.row if chunk_id == CHUNK_ID else None

    def get_neighbors(self, chunk_id: str, before: int, after: int):
        return [self.row]

    def get_document_chunks(self, document_id: str):
        return [self.row]

    def search_mentions(
        self, term: str, top_k: int = 5, document_id: str | None = None
    ):
        return [self.row] if term == "内因果" else []


def recorded_answer(call_id, answer):
    return json.dumps(
        {
            "answer": answer,
            "reviews": {call_id: "finding"},
            "findings": [
                {
                    "document_id": FakeRAG.row["document_id"],
                    "claim": FakeRAG.row["text"],
                    "nature": "direct_author_statement",
                    "sources": [[CHUNK_ID, 0, len(FakeRAG.row["text"])]],
                }
            ],
        },
        ensure_ascii=False,
    )


class ScriptedModel:
    def __init__(self):
        self.calls = 0
        self.tool_names: list[str] = []

    def bind_tools(self, tools):
        self.tool_names = [item.name for item in tools]
        return self

    def invoke(self, messages):
        self.calls += 1
        if self.calls == 1:
            return AIMessage(
                content="",
                tool_calls=[
                    {"name": "search", "args": {"query": "内因果"}, "id": "call_search"}
                ],
                usage_metadata={
                    "input_tokens": 50,
                    "output_tokens": 20,
                    "total_tokens": 70,
                },
            )
        return AIMessage(
            content=recorded_answer(
                "call_search", f"RESEARCH_COMPLETE: 找到相关原文。\nSOURCES: {CHUNK_ID}"
            ),
            usage_metadata={
                "input_tokens": 60,
                "output_tokens": 30,
                "total_tokens": 90,
            },
        )


def test_every_new_question_enters_agent_without_router(tmp_path: Path):
    selected = []

    class FakeAgent:
        def __init__(self, cfg, rag, store):
            selected.append(cfg.agent_model)

        def run(self, task_id, question, leads, *, conversation_history=None):
            return {
                "status": "completed",
                "end_reason": "agent_finished",
                "result": "RESEARCH_COMPLETE: 根据问题直接作答。",
                "retrieval_method": "semantic_or_no_search",
            }

    cfg = replace(
        config(tmp_path), agent_provider="deepseek", agent_model="deepseek-v4-pro"
    )
    service = ResearchService(cfg, rag=FakeRAG(), agent_factory=FakeAgent)
    first = service.ask("查找原文", agent_model="deepseek-flash")
    second = service.ask("比较理论", agent_model="deepseek-v4-pro")
    assert first["mode"] == second["mode"] == "AGENT"
    assert first["route_reason"] == second["route_reason"] == "unified_agent"
    assert selected == ["deepseek-flash", "deepseek-v4-pro"]
    assert all(event["phase"] != "路由" for event in first["events"] + second["events"])
    with pytest.raises(ValueError, match="不支持的 Agent 模型"):
        service.ask("问题", agent_model="unknown-model")


def test_legacy_rag_result_can_still_render_without_new_rag_path(tmp_path: Path):
    store = ResearchStore(tmp_path / "research.sqlite3")
    task_id = store.create_task("旧检索", "RAG", "model", "old-qwen")
    store.finish_task(task_id, "completed", "rag_retrieval", "找到原文。")
    task = store.get_task(task_id) | {"results": [FakeRAG.row]}
    assert "测试论文.pdf" in format_response(task)


def test_agent_loop_checkpoint_and_citation_audit_without_evidence_tool(tmp_path: Path):
    cfg = config(tmp_path)
    rag = FakeRAG()
    store = ResearchStore(cfg.sqlite_path)
    task_id = store.create_task(
        "内因果与陌生化有何关联？", "AGENT", "test", cfg.agent_model
    )
    model = ScriptedModel()
    agent = ResearchAgent(cfg, rag, store, model=model)
    outcome = agent.run(task_id, "内因果与陌生化有何关联？")
    assert outcome["status"] == "completed"
    assert store.get_task(task_id)["tool_calls"] == 1
    assert store.read_ids(task_id) == [CHUNK_ID]
    assert len(store.evidence(task_id)) == 1
    assert "save_evidence" not in model.tool_names
    events = store.events(task_id)
    assert [event["action"] for event in events if event["phase"] == "工具"] == [
        "search"
    ]
    assert CHUNK_ID in events[1]["details"].get("chunk_ids", []) or any(
        CHUNK_ID in e["details"].get("chunk_ids", []) for e in events
    )
    assert cfg.checkpoint_path.is_file()
    clean, refs = audit_agent_result(
        outcome["result"] + " doc_bbbbbbbbbbbbbbbb_chunk_9999", task_id, rag, store
    )
    assert len(refs) == 1 and refs[0]["pages"] == [3]
    assert "doc_bbbbbbbbbbbbbbbb_chunk_9999" not in clean
    store.add_evidence(task_id, CHUNK_ID, "与内因果相关", "direct_author_statement")
    assert (
        store.historical_leads("内因果理论", exclude_task_id="different")[0]["chunk_id"]
        == CHUNK_ID
    )


def test_agent_can_answer_from_prior_conversation_source_without_new_search(
    tmp_path: Path,
):
    class AnswerFromLeadModel:
        def __init__(self):
            self.prompts = []

        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.prompts.append("\n".join(str(message.content) for message in messages))
            return AIMessage(
                content=recorded_answer(
                    "historical_leads",
                    f"RESEARCH_COMPLETE: 换一种方式解释。\nSOURCES: {CHUNK_ID}",
                ),
                usage_metadata={
                    "input_tokens": 180,
                    "output_tokens": 25,
                    "total_tokens": 205,
                },
            )

    cfg = config(tmp_path)
    store, rag, model = ResearchStore(cfg.sqlite_path), FakeRAG(), AnswerFromLeadModel()
    task_id = store.create_task(
        "它和叙事陌生化有什么关系？", "AGENT", "test", cfg.agent_model
    )
    outcome = ResearchAgent(cfg, rag, store, model=model).run(
        task_id,
        "它和叙事陌生化有什么关系？",
        [rag.row],
        conversation_history=[
            {"role": "user", "content": "讲解一下内因果理论"},
            {"role": "assistant", "content": "内因果是阎连科提出的概念"},
        ],
    )
    assert outcome["status"] == "completed"
    assert store.get_task(task_id)["tool_calls"] == 0
    assert store.read_ids(task_id) == [CHUNK_ID]
    assert "内因果" in model.prompts[0] and CHUNK_ID in model.prompts[0]
    assert "作者讨论了内因果" in model.prompts[0]
    assert any(event["action"] == "复用会话原文" for event in store.events(task_id))
    assert (
        audit_agent_result(outcome["result"], task_id, rag, store)[1][0]["chunk_id"]
        == CHUNK_ID
    )


def test_current_catalogue_can_open_named_paper_despite_stale_negative_history(
    tmp_path: Path,
):
    title = "论新世纪乡村小说的碎片化叙事"
    question = f"{title} 讲解一下这篇论文 详细一些"
    old_context = "上次没有检索到该论文，文献库中不存在该标题。"

    class CatalogueRAG(FakeRAG):
        row = FakeRAG.row | {"document_name": f"{title}_刘海军.pdf"}

        def list_documents(self):
            document = {
                "document_id": self.row["document_id"],
                "document_name": self.row["document_name"],
                "chunk_count": 32,
                "status": "ready",
            }
            return [
                document,
                document | {"document_id": "doc_failed", "status": "failed"},
            ]

    class ReadNamedPaper:
        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            prompt = human_text(messages)
            assert (
                old_context in "\n".join(str(m.content) for m in messages)
                and f"{title}_刘海军.pdf" in prompt
            )
            assert "当前目录命中（已入库" in prompt and "doc_failed" not in prompt
            if not any(message.type == "tool" for message in messages):
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "get_document_chunks",
                            "id": "read_named_paper",
                            "args": {
                                "document_id": FakeRAG.row["document_id"],
                                "purpose": "核查指定论文的正文与核心论点",
                            },
                        }
                    ],
                )
            assert CHUNK_ID in last_tool_content(messages)
            return AIMessage(
                content=f"RESEARCH_COMPLETE: 已读到目标论文。\nSOURCES: {CHUNK_ID}"
            )

    cfg = config(tmp_path)
    store, rag = ResearchStore(cfg.sqlite_path), CatalogueRAG()
    cid = store.create_conversation()
    previous = store.create_task("旧问题", "AGENT", "test", cfg.agent_model, cid)
    store.add_conversation_message(cid, "user", "旧问题", task_id=previous)
    store.add_conversation_message(cid, "assistant", old_context, task_id=previous)
    store.finish_task(previous, "completed", "done", old_context)
    task = store.create_task(question, "AGENT", "test", cfg.agent_model, cid)
    outcome = ResearchAgent(cfg, rag, store, model=ReadNamedPaper()).run(task, question)
    assert outcome["status"] == "completed"
    assert store.get_task(task)["tool_calls"] == 1
    assert (
        audit_agent_result(outcome["result"], task, rag, store)[1][0]["chunk_id"]
        == CHUNK_ID
    )


def test_legacy_work_log_is_explicitly_summary_only(tmp_path: Path):
    store = ResearchStore(tmp_path / "research.sqlite3")
    task_id = store.create_task(
        "能否分析？", "RAG", "router_unavailable_default_rag", "Qwen/Qwen3.5-4B"
    )
    store.record_read(task_id, CHUNK_ID)
    store.finish_task(
        task_id, "completed", "rag_retrieval", "找到 1 个相关原文 Chunk。"
    )
    task = store.get_task(task_id) | {
        "events": store.events(task_id),
        "read_chunk_ids": store.read_ids(task_id),
    }
    log = format_work_log(task)
    assert "历史摘要" in log
    assert "router_unavailable_default_rag" in log
    assert "尚未记录逐步事件" in log


def test_tool_call_limit_is_atomic_for_parallel_tools(tmp_path: Path):
    store = ResearchStore(tmp_path / "research.sqlite3")
    task_id = store.create_task("并行检索", "AGENT", "test", "deepseek-v4-pro")
    with ThreadPoolExecutor(max_workers=8) as pool:
        reserved = list(
            pool.map(lambda _: store.reserve_tool_call(task_id, 3), range(12))
        )
    assert sum(reserved) == 3
    assert store.get_task(task_id)["tool_calls"] == 3


def test_budget_forces_final_without_more_tools(tmp_path: Path):
    cfg = config(tmp_path, tool_limit=1)
    store = ResearchStore(cfg.sqlite_path)
    task_id = store.create_task("内因果是什么？", "AGENT", "test", cfg.agent_model)
    model = ScriptedModel()
    outcome = ResearchAgent(cfg, FakeRAG(), store, model=model).run(
        task_id, "内因果是什么？"
    )
    assert store.get_task(task_id)["tool_calls"] == 1
    assert model.calls == 2
    assert outcome["status"] == "completed"


def test_agent_answer_shows_only_answer_and_document_pages():
    payload = {
        "status": "completed",
        "mode": "AGENT",
        "result": f"三者形成层次关系（{CHUNK_ID}）。\nSOURCES: {CHUNK_ID}",
        "references": [
            {
                "chunk_id": CHUNK_ID,
                "document_name": "测试论文.pdf",
                "pages": [3, 4],
                "text": "一大段原文",
                "source_path": r"D:\test.pdf",
            }
        ],
        "evidence": [{"relevance": "不应显示的证据说明"}],
    }
    rendered = format_response(payload)
    assert "三者形成层次关系" in rendered
    assert "测试论文.pdf，PDF 第 3、4 页" in rendered
    assert CHUNK_ID not in rendered
    assert "一大段原文" not in rendered
    assert "不应显示的证据说明" not in rendered
    assert "SOURCES:" not in rendered


def test_interrupted_graph_can_resume_from_sqlite(tmp_path: Path):
    class InterruptingModel:
        calls = 0

        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.calls += 1
            if self.calls == 1:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {"name": "search", "args": {"query": "内因果"}, "id": "call1"}
                    ],
                )
            raise RuntimeError("simulated process interruption")

    class FinishingModel:
        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            return AIMessage(
                content=recorded_answer(
                    "call1", f"RESEARCH_COMPLETE: 已核查 {CHUNK_ID}。"
                )
            )

    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    rag = FakeRAG()
    task_id = store.create_task("核查内因果", "AGENT", "test", cfg.agent_model)
    with pytest.raises(RuntimeError, match="simulated process interruption"):
        ResearchAgent(cfg, rag, store, model=InterruptingModel()).run(
            task_id, "核查内因果"
        )
    assert store.read_ids(task_id) == []  # interrupted request did not confirm delivery
    resumed = ResearchAgent(cfg, rag, store, model=FinishingModel()).run(
        task_id, "核查内因果", resume=True
    )
    assert resumed["status"] == "completed"
    assert CHUNK_ID in resumed["result"]


def test_embedding_failure_uses_marked_local_bm25(tmp_path: Path):
    metadata = MetadataStore(tmp_path / "metadata.sqlite3")
    doc = {
        "document_id": "doc_aaaaaaaaaaaaaaaa",
        "document_name": "测试论文.pdf",
        "source_path": r"D:\test.pdf",
        "source_sha256": "a" * 64,
        "chunking_version": "paragraph-first-v1",
        "normalization_version": "safe-normalization-v1",
        "embedding_model": "BAAI/bge-m3",
        "ingestion_fingerprint": "fingerprint",
    }
    chunk = {
        "chunk_id": CHUNK_ID,
        "document_id": doc["document_id"],
        "chunk_index": 0,
        "raw_text": "内因果理论强调作品内部的因果关系。",
        "normalized_text": "内因果理论强调作品内部的因果关系。",
        "token_count": 20,
        "page_start": 3,
        "page_end": 3,
        "pages": [3],
        "chunking_version": "paragraph-first-v1",
    }
    metadata.replace_document(doc, [chunk])

    class FailingRAG:
        def __init__(self):
            self.metadata = metadata

        def search(self, *args, **kwargs):
            raise EmbeddingServiceError("402 balance insufficient")

        def list_documents(self):
            return metadata.list_documents()

        def get_chunk(self, chunk_id):
            return metadata.get_chunk(chunk_id)

    result = RetrievalAdapter(FailingRAG()).search("内因果理论是什么？", 3)
    assert result[0]["chunk_id"] == CHUNK_ID
    assert result[0]["retrieval_method"] == "local_bm25"
    assert result[0]["score_semantics"] == "fts5_bm25_lower_is_better"


def test_document_sequential_read_defaults_to_five_and_caps_at_twenty(tmp_path: Path):
    class LongDocumentRAG(FakeRAG):
        def get_document_chunks(self, document_id: str):
            return [
                self.row
                | {
                    "chunk_id": f"doc_aaaaaaaaaaaaaaaa_chunk_{index:04d}",
                    "normalized_text": f"第{index}段原文",
                    "text": f"第{index}段原文",
                }
                for index in range(30)
            ]

    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    task_id = store.create_task(
        "阅读整篇文献", "AGENT", "unified_agent", cfg.agent_model
    )
    agent = ResearchAgent(cfg, LongDocumentRAG(), store, model=object())
    tool = next(
        item
        for item in agent._tools(task_id, time.monotonic())
        if item.name == "get_document_chunks"
    )
    first = json.loads(tool.invoke({"document_id": "doc_aaaaaaaaaaaaaaaa"}))
    expanded = json.loads(
        tool.invoke({"document_id": "doc_aaaaaaaaaaaaaaaa", "limit": 999})
    )
    assert len(first) == 5 and len(expanded) == 20
    assert (
        store.get_task(task_id)["tool_calls"] == 0
    )  # raw tool helpers do not own counters
    assert len(store.read_ids(task_id)) == 0
    assert "最多二十个" in tool.description


def test_image_tool_passes_real_image_block_only_to_flash(tmp_path: Path):
    import base64

    image = tmp_path / "figure.png"
    image.write_bytes(
        base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/lH8AAAAASUVORK5CYII="
        )
    )

    class ImageRAG(FakeRAG):
        def get_image(self, image_id):
            return {
                "image_id": image_id,
                "document_name": "test.pdf",
                "source_path": "C:/test.pdf",
                "caption": "测试图",
                "pages": [2],
                "bboxes": [],
                "chunk_id": CHUNK_ID,
                "file_path": str(image),
            }

    for model_name, visual in [("deepseek-flash", True), ("deepseek-v4-pro", False)]:
        cfg = replace(
            config(tmp_path), agent_provider="deepseek", agent_model=model_name
        )
        store = ResearchStore(cfg.sqlite_path)
        task = store.create_task("查看图片", "AGENT", "test", model_name)
        agent = ResearchAgent(cfg, ImageRAG(), store, model=object())
        tool = next(
            item
            for item in agent._tools(task, time.monotonic())
            if item.name == "get_image"
        )
        content = tool.invoke({"image_id": "doc_test_image_0001"})
        assert isinstance(content, list) == visual
        if visual:
            assert content[1]["type"] == "image_url" and content[1]["image_url"][
                "url"
            ].startswith("data:image/png;base64,")
        else:
            assert "model_does_not_support_images" in content


def test_main_agent_prompt_without_fixed_output_limit(monkeypatch, tmp_path: Path):
    captured = {}

    class FakeChatOpenAI:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr("thesis_research.agent.ChatOpenAI", FakeChatOpenAI)
    cfg = config(tmp_path)
    ResearchAgent(cfg, FakeRAG(), ResearchStore(cfg.sqlite_path))
    assert "max_completion_tokens" not in captured and "max_tokens" not in captured
    assert "约 300 汉字" not in SYSTEM_PROMPT
    assert "理论比较、学术分析和文献总结应充分展开" in SYSTEM_PROMPT
    assert "获得直接、可靠且足以回答问题的文献依据后，应及时结束检索" in SYSTEM_PROMPT
    assert "继续检索应以解决尚未回答的问题或弥补实质性证据缺口为目的" in SYSTEM_PROMPT
    assert "不得将未经文献核查的模型知识冒充已有文献依据" in SYSTEM_PROMPT
    assert (
        cfg.tool_limit == 30
        and cfg.time_limit_seconds == 1800
        and cfg.token_limit is None
    )
