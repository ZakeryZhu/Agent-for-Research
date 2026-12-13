import json
import time
from dataclasses import replace
import pytest
from langchain_core.messages import AIMessage, ToolMessage
from thesis_research.safety import TaskSafety, SafetyStop
from thesis_research.delivery import Delivery
from thesis_research.library import LibraryRetrieval
from thesis_research.retrieval import query_terms
from test_research import config, FakeRAG
from thesis_research.store import ResearchStore
from thesis_research.agent import ResearchAgent


def setup(tmp_path):
    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    task = store.create_task("测试", "AGENT", "test", cfg.agent_model)
    return cfg, store, task, TaskSafety(cfg, store, task)


def test_two_character_terms():
    for term in ["通感", "反讽", "隐喻", "象征", "修辞", "互文"]:
        assert term in query_terms(term)


def test_retrieval_limits_survive_restart(tmp_path):
    cfg, store, task, s = setup(tmp_path)
    for i in range(100):
        s.before_tool("search")
    assert len([e for e in store.events(task) if e["action"] == "检索100次提醒"]) == 1
    s = TaskSafety(cfg, ResearchStore(cfg.sqlite_path), task)
    for i in range(100):
        s.before_tool("search")
    with pytest.raises(SafetyStop, match="retrieval_limit"):
        s.before_tool("search")
    assert s.state()["retrieval_calls"] == 200


def test_consecutive_failed_batches(tmp_path):
    _, _, _, s = setup(tmp_path)
    s.end_batch([False])
    s.end_batch([False, True])
    assert s.state()["failed_rounds"] == 0
    s.end_batch([False])
    s.end_batch([False])
    with pytest.raises(SafetyStop, match="tool_failures"):
        s.end_batch([False, False])


@pytest.mark.parametrize("kind", ["model", "time"])
def test_task_limits(tmp_path, kind):
    cfg, store, task, s = setup(tmp_path)
    if kind == "model":
        s.update(model_calls=100)
    if kind == "time":
        s.update(started=time.time() - cfg.time_limit_seconds - 1)

    class Never:
        def invoke(self, m):
            raise AssertionError("request must not be sent")

    with pytest.raises(SafetyStop):
        s.invoke(Never(), [])


def test_paging_has_no_lost_characters_or_premature_reads(tmp_path):
    cfg, store, task, s = setup(tmp_path)
    d = Delivery(s)
    text = "通感反讽与色彩词。" * 1600
    row = FakeRAG.row | {"text": text}
    content = d.new([row])
    assert not store.read_ids(task)
    assembled = ""
    pages = 0
    while True:
        payload = json.loads(content)
        pages += 1
        assert len(d.enc.encode(content)) <= cfg.tool_text_budget
        assembled += "".join(x["text"] for x in payload["items"])
        d.delivered([ToolMessage(content=content, tool_call_id=str(pages))])
        if not payload["next_cursor"]:
            break
        assert not store.read_ids(task)
        content = d.page(payload["next_cursor"])
    assert assembled == text and store.read_ids(task) == [row["chunk_id"]]


def test_too_many_tools_never_execute(tmp_path):
    cfg, store, task, s = setup(tmp_path)

    class Model:
        def bind_tools(self, t):
            return self

        def invoke(self, m):
            return AIMessage(
                content="",
                tool_calls=[
                    {"name": "search", "args": {"query": "通感"}, "id": str(i)}
                    for i in range(11)
                ],
            )

    result = ResearchAgent(cfg, FakeRAG(), store, model=Model()).run(task, "通感")
    assert (
        result["end_reason"] == "tool_failures"
        and store.get_task(task)["tool_calls"] == 0
    )
    events = [
        e["details"] for e in store.events(task) if e["action"] == "单轮工具批次超限"
    ]
    assert events == [{"requested": 11, "limit": 10, "executed": 0}] * 3


def test_all_candidate_caps_and_default_fair_allocation(tmp_path):
    cfg, store, task, s = setup(tmp_path)
    lib = object.__new__(LibraryRetrieval)
    lib.safety = s

    class Hybrid:
        def search(self, q, n, d):
            return [
                FakeRAG.row | {"chunk_id": d + str(i), "document_id": d}
                for i in range(n)
            ]

    lib.hybrid = Hybrid()
    out = lib.retrieve(
        "通感",
        mode="evidence",
        document_ids=["a", "b", "c"],
        snippet_papers=3,
        per_paper_top_k=5,
        total_snippets=4,
    )
    assert [x["document_id"] for x in out["evidence"]] == ["a", "b", "c", "a"]
    for kw in [
        {"candidate_count": 151},
        {"snippet_papers": 76},
        {"per_paper_top_k": 6},
        {"total_snippets": 151},
    ]:
        with pytest.raises(ValueError):
            lib.retrieve("q", **kw)
    with pytest.raises(ValueError):
        lib.retrieve("q", mode="evidence", document_ids=["a"], per_paper={"a": 6})


@pytest.mark.parametrize("enabled", [True, False])
def test_document_fusion_deduplicates_and_rerank_failure_falls_back(tmp_path, enabled):
    cfg, _, _, s = setup(tmp_path)
    s.config = replace(cfg, rerank_enabled=enabled)
    lib = object.__new__(LibraryRetrieval)
    lib.safety = s
    a = FakeRAG.row | {"document_id": "a", "document_name": "a.pdf"}
    b = FakeRAG.row | {"document_id": "b", "document_name": "b.pdf", "chunk_id": "b1"}

    class Lex:
        def search(self, q, n):
            return [a | {"chunk_id": f"a{i}"} for i in range(60)] + [b]

    lib.lexical = Lex()
    lib.semantic = lambda q, n: [b, a]
    lib.metadata = lambda q, n: [b]

    def llm(instruction, body, kind, limit=1500):
        if kind == "query_expansion":
            return {"queries": ["q", "q"]}
        raise RuntimeError("reranker unavailable")

    lib.llm = llm
    result = lib.retrieve("q", candidate_count=10)
    assert len(result["papers"]) == 2
    assert result["papers"][0]["document_id"] == "b"
    assert result["rerank_status"] == ("failed_fallback_rrf" if enabled else "disabled")
    assert result["rerank_error_type"] == ("missing_credential" if enabled else None)
    assert result["papers"][1]["channel_ranks"]["bm25"] == 1
    assert result["papers"][0]["channel_ranks"]["bm25"] == 2


def test_duplicate_completed_page_does_not_resend_body(tmp_path):
    _, store, task, s = setup(tmp_path)
    d = Delivery(s)
    content = d.new([FakeRAG.row])
    p = json.loads(content)
    d.delivered([ToolMessage(content=content, tool_call_id="one")])
    repeat = json.loads(d.page(p["cursor"]))
    assert (
        repeat["already_delivered"]
        and repeat["page_complete"]
        and repeat["items"] == []
    )
    assert (
        json.loads(d.page(p["cursor"], True))["items"][0]["text"] == FakeRAG.row["text"]
    )


def test_three_failed_batches_stop_graph(tmp_path):
    cfg, store, task, s = setup(tmp_path)

    class Model:
        n = 0

        def bind_tools(self, t):
            return self

        def invoke(self, m):
            self.n += 1
            return AIMessage(
                content="",
                tool_calls=[{"name": "missing_tool", "args": {}, "id": str(self.n)}],
                usage_metadata={
                    "input_tokens": 10,
                    "output_tokens": 10,
                    "total_tokens": 20,
                },
            )

    model = Model()
    out = ResearchAgent(cfg, FakeRAG(), store, model=model).run(task, "q")
    assert out["end_reason"] == "tool_failures" and model.n == 3
    assert TaskSafety(cfg, store, task).state()["failed_rounds"] == 3
