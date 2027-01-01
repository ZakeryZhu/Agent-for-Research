"""Exercise the shared client path without auth, external I/O or model usage."""

import json
import uuid

import pytest

from test_research_tools import literature as literature
from test_client_workspace import client_runtime as client_runtime, finish
from test_citation_lineage import A, B
from thesis_research.openalex import OpenAlex
from zotero_research import client_workspace
from zotero_research.api import TaskInput
from zotero_research.browser_bridge import BrowserBridge
from thesis_research.lineage_tools import CitationTools
from thesis_research.tinyfish import OnlinePaperReader
from thesis_research.lineage import index_lookup, interpretation_requested
from zotero_research.online_routing import AutoOnlinePaperReader
from zotero_research.client_citations import page_for_client
from zotero_research.client_interaction import claude_request
from zotero_research.client_permissions import TurnPermissions, verified_read
from zotero_research.client_results import INLINE_BYTES, inline_json
from zotero_research.research_tools import ResearchTools
from zotero_research.tool_contracts import CITATION_TOOLS, TOOLS

QUOTE = "We adopt the method of Example et al., 2019 and add a second arm."
ARGS = {
    "trace_citations": {"seed": "W10", "limit": 1},
    "read_citation_context": {"citing": B, "cited": A},
    "assess_citation": dict(
        evidence_id="E1",
        relation="extension",
        quote=QUOTE,
        reason="They add a second experimental arm.",
    ),
}


@pytest.mark.parametrize("name", ARGS)
def test_claude_citation_permission(name):
    assert set(CITATION_TOOLS) == {"trace_citations"}
    assert name not in TOOLS
    args = ARGS[name]
    if name != "trace_citations":
        assert not verified_read(name, args)
        return
    assert verified_read(name, args)
    assert not verified_read(name, {**args, "url": "https://unrelated.invalid/"})
    msg = {
        "request_id": "1",
        "request": {
            "subtype": "can_use_tool",
            "tool_name": "mcp__agent_for_research__" + name,
            "input": args,
        },
    }
    result = claude_request(
        msg, lambda req: pytest.fail("unexpected review"), TurnPermissions(mode="auto")
    )
    assert result["response"]["response"] == dict(behavior="allow", updatedInput=args)


def test_edge_pages_preserve_endpoints():
    sources = [f"〔网{i}〕" for i in range(1, 12)]
    data = dict(
        anchor=A,
        candidates=[dict(source=s, title="论文" * 480) for s in sources],
        edges=[dict(citing=s, cited=A) for s in sources[1:]],
    )
    offset = 0
    seen = []
    while offset is not None:
        page = page_for_client(data, offset)
        assert len(inline_json(page).encode()) <= INLINE_BYTES
        assert {r["source"] for r in page["candidates"]} == {A} | {
            e["citing"] for e in page["edges"]
        }
        seen.extend(page["edges"])
        offset = page["next_offset"]
    assert seen == data["edges"]
    with pytest.raises(ValueError, match="invalid_citation_offset"):
        page_for_client(data, len(seen))


@pytest.mark.parametrize(
    "kind", ["codex", "claude", "antigravity", "deepseek", "workbuddy"]
)
def test_active_client_citation_scope(client_runtime, monkeypatch, kind):
    rt, _ = client_runtime
    rt.browsers = BrowserBridge()

    def blocked(*a, **kw):
        raise AssertionError("direct client reached the API transport")

    for method in ("public", "bind", "open_tab", "request"):
        monkeypatch.setattr(rt.browsers, method, blocked)
    monkeypatch.setattr(rt.settings, "tinyfish_key", blocked)
    monkeypatch.setattr(AutoOnlinePaperReader, "__init__", blocked)
    monkeypatch.setattr(OnlinePaperReader, "_load", blocked)
    monkeypatch.setattr(OpenAlex, "resolve", blocked)
    monkeypatch.setattr(OpenAlex, "neighbors", blocked)
    with pytest.raises(ValueError, match="citation_task_required"):
        ResearchTools(rt).call("trace_citations", {})
    observed = []
    errors = []
    enabled = True

    def exercise(turn):
        tid = turn.mcp["args"][turn.mcp["args"].index("--task") + 1]
        assert tid == turn.current_task
        env = turn.mcp["env"]
        assert env["ZRA_DIRECT"] == "1"
        assert "ZRA_CITATION_TASK" not in env
        assert "ZRA_PUBLIC_PAPER" not in env
        assert "ZRA_AGY_PAPER" not in env
        observed.append(env.get("ZRA_OPENALEX"))
        tools = ResearchTools(rt, tid)
        with pytest.raises(ValueError, match="citation_task_required"):
            tools.call("trace_citations", {})
        for name in (
            "read_citation_context",
            "assess_citation",
            "open_online_source",
            "read_online_paper",
        ):
            with pytest.raises(ValueError, match="unknown_tool"):
                tools.call(name, ARGS.get(name, {}))
        if kind == "codex" and not enabled:
            # OpenAlex was just revoked. The new native scope gets visible history only.
            assert turn.session is None
            lines = turn.prompt.splitlines()
            assert lines[-1] == question
            assert [json.loads(v) for v in lines[:-1]] == [
                {"question": text, "answer": "client answer"}
                for text in ("只在本地查找", q)
            ]
        else:
            assert turn.prompt == question
        return "client answer"

    def runner(turn):
        try:
            return exercise(turn)
        except BaseException as exc:
            errors.append(repr(exc))
            raise

    monkeypatch.setattr(rt.settings, "openalex_enabled", lambda: enabled)
    monkeypatch.setitem(client_workspace.RUNNERS, kind, runner)
    cid = rt.store.create_conversation()
    q = "请用 OpenAlex 追踪谁引用了 W10，并分析引用内容及是否支持原文"
    for question, enabled in [(q, True), ("只在本地查找", True), (q, False)]:
        tid = rt.chat.start(
            cid,
            TaskInput(
                question=question,
                agent_backend=kind,
                request_id=str(uuid.uuid4()),
                scope={"mode": "all"},
            ),
        )["task_id"]
        task = finish(rt, tid)
        assert task["status"] == "completed", (errors, task.get("error"))
        assert observed[-1] == ("1" if enabled else None)
        assert task["result"] == "client answer"
        with pytest.raises(ValueError, match="client_task_not_active"):
            ResearchTools(rt, tid).call("trace_citations", {})


@pytest.mark.parametrize(
    "question",
    [
        "查一下这篇文献的引文网络，选择引用量前十的其中一篇概述全文内容",
        "查一下这篇论文的引文，选前十中两篇对比研究方法",
        "谁引用了它？精读其中一篇",
        "查引文，概述其中一篇",
        "查一下引文网络，总结排名第一的论文的研究方法",
        "查被引文献，读完其中一篇，不用分析引用立场",
        "Who cited this work? Read and summarize a paper from the top ten.",
    ],
)
def test_summary_does_not_invoke_context_verification(question):
    assert not index_lookup(question)
    assert not interpretation_requested(question)
    reader = OnlinePaperReader(None, [], lambda: None, None)
    tools = CitationTools(reader, None, None, lambda *args: None, question)
    assert [tool.name for tool in tools.tools()] == ["trace_citations"]
    assert "read_online_paper" in tools.instructions
    assert "read_citation_context" not in tools.instructions
    assert tools.finish("summary") == "summary"


@pytest.mark.parametrize(
    "question",
    [
        "谁引用了它？找出首次引用的原句和页码。",
        "查询引文网络并判断作者是否支持原文",
        "查一下引文，引用原话定位",
        "Who cited this article? Quote the passage and assess their stance.",
    ],
)
def test_only_api_interpretation_exposes_citation_evidence(question):
    assert not index_lookup(question)
    assert interpretation_requested(question)
    tools = CitationTools(
        OnlinePaperReader(None, [], lambda: None, None),
        None,
        None,
        lambda *args: None,
        question,
    )
    assert [tool.name for tool in tools.tools()] == list(ARGS)
    assert "read_citation_context" in tools.instructions
    assert "read_citation_context" not in CITATION_TOOLS


@pytest.mark.parametrize(
    "question",
    [
        "查引文",
        "查一下这篇文献的引文",
        "谁引用了它？只列出题名",
        "查引文网络，只看被引量前十",
        "查引文情况，不用分析引用内容",
    ],
)
def test_openalex_shortcut_for_simple_queries(question):
    assert index_lookup(question)
