"""External clients choose their own tools. API citation lookups use the index."""

import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
import uuid

import anyio
import httpx
import pytest
from fastapi import HTTPException
from mcp.client.session import ClientSession
from mcp.shared.memory import create_client_server_memory_streams

from test_research_tools import literature as literature
from test_client_workspace import CHUNK, client_runtime as client_runtime, finish
from test_citation_lineage import raw, reader as api_reader
from thesis_research.lineage_tools import CitationTools
from thesis_research.lineage import index_lookup, lookup_options, lookup_seed
from thesis_research.openalex import OpenAlex, IndexUnavailable
from zotero_research.api import TaskInput
from zotero_research import client_links, client_workspace, openalex_client
from zotero_research.browser_bridge import BrowserBridge
from zotero_research.client_process import ClientCancelled
from zotero_research.mcp_server import create_server
from zotero_research.research_tools import ResearchTools
from zotero_research.tool_client import ToolClient
from zotero_research.tool_contracts import TOOLS


@pytest.mark.parametrize(
    "question,direction",
    [
        ("查一下这篇文献的引文网络，", "both"),
        ("查一下引文情况", "both"),
        ("帮我看这篇论文的引文图谱", "both"),
        ("查一下引文网络，分析网络结构", "both"),
        ("这篇文献的引用情况", "both"),
        ("谁引用了这篇论文？", "citations"),
        ("哪些论文引用了这篇？", "citations"),
        ("引用了这篇论文的有哪些？", "citations"),
        ("列出施引文献", "citations"),
        ("这篇文章的被引次数是多少", "citations"),
        ("查一下引证文献，不用分析引用内容", "citations"),
        ("这篇论文引用了哪些文献？", "references"),
        ("这篇论文的参考文献有哪些？", "references"),
        ("查一下参考文献，不看全文", "references"),
        ("追踪这篇文献的参考文献和被引文献", "both"),
        ("查引文网络，不用浏览器，只看标题", "both"),
        ("查看引文关系，别打开浏览器，哪怕无法核验", "both"),
        ("只用 OpenAlex，谁引用了 W10？", "citations"),
        ("查引文网络，不需要分析立场", "both"),
        ("Who cited this paper?", "citations"),
        ("Check the citation network", "both"),
        ("List the references", "references"),
        ("Who cited it? No need to analyze the stance.", "citations"),
    ],
)
def test_metadata_only(question, direction):
    assert index_lookup(question)
    assert lookup_options(question)["direction"] == direction


@pytest.mark.parametrize(
    "question",
    [
        "查引文情况，还要分析引用内容和支持判断",
        "查引文网络，判断是否支持我的观点",
        "帮我查一下谁引用了这篇论文，并核验引用原句。",
        "谁引用了 W10？这些论文如何评价它的观点？",
        "查一下这篇文献的引文网络，判断哪些论文批评了它",
        "看一下施引文献的全文，看他们是否沿用该方法",
        "这篇论文的参考文献有哪些？请分析引用语境",
        "查引文网络，哪篇文章反驳了这个观点",
        "谁引用了这篇论文？他们为什么引用？",
        "查被引情况，并给出引用原句及页码",
        "Who cited it? Do those authors support the claim?",
        "Find papers citing this work and quote the exact passages.",
        "Who cited it? Assess their stance.",
        "查引文网络并分析这些论文怎样引用了这篇文章",
        "查一下这篇文献的引文网络，选被引量最高的前一篇施引论文，阅读它首次引用这篇文献的原句，标明页码，分析引用内容并判断这处引用能否证明作者支持原文的观点。",
    ],
)
def test_analysis(question):
    from thesis_research.lineage import requested

    assert requested(question)
    assert not index_lookup(question)


@pytest.mark.parametrize(
    "question",
    [
        "请翻译摘要",
        "分析这篇论文",
        "只在本地查询引文关系",
        "不要联网查引文网络",
        "What is the citation format?",
        "给我 APA 引用格式",
        "对比两篇论文的方法",
        "写文献综述",
    ],
)
def test_not_an_index_request(question):
    assert not index_lookup(question)


@pytest.mark.parametrize(
    "q,seed",
    [
        ("谁引用了 W105？", "W105"),
        ("谁引用了 DOI:10.18653/v1/N19-1423？", "10.18653/v1/N19-1423"),
        ("谁引用了 https://doi.org/10.1234/example.10", "10.1234/example.10"),
        ("追踪 arXiv:2010.11929 的引文网络", "arXiv:2010.11929"),
        ("引文追踪 PMID:12345", "PMID:12345"),
        ("追踪〔网6〕的被引情况", "〔网6〕"),
        ("《研究方法》的参考文献有哪些", "研究方法"),
        ("谁引用了我选中的文章？", ""),
    ],
)
def test_seed(q, seed):
    assert lookup_seed(q) == seed


def test_limits():
    assert lookup_options("向前追溯三层，取前两篇")["depth"] == 3
    assert lookup_options("向前追溯三层，取前两篇")["limit"] == 2
    assert lookup_options("前1篇")["limit"] == 1


def submit(rt, backend, question, cid=None):
    cid = cid or rt.store.create_conversation()
    req = TaskInput(
        question=question,
        agent_backend=backend,
        online_search=backend == "api",
        request_id=str(uuid.uuid4()),
        scope={"mode": "all"},
    )
    res = rt.chat.start(cid, req)
    task = finish(rt, res["task_id"])
    repeat = rt.chat.start(cid, req)
    assert not repeat["created"] and repeat["task_id"] == res["task_id"]
    return task, cid


OPENALEX_TOOLS = {"openalex_search", "openalex_work", "openalex_fulltext"}


@asynccontextmanager
async def direct_session(turn, monkeypatch):
    """Drive the shipped MCP server in memory, with the turn's real tool config."""
    args, env = turn.mcp["args"], turn.mcp["env"]
    client = ToolClient(
        args[args.index("--profile") + 1],
        Path(args[args.index("--home") + 1]),
        args[args.index("--task") + 1],
    )
    assert client.task_id == turn.current_task
    assert env["ZRA_DIRECT"] == "1"
    assert not {"ZRA_CITATION_TASK", "ZRA_AGY_PAPER", "ZRA_PUBLIC_PAPER"} & env.keys()
    with monkeypatch.context() as local:
        for key in ("ZRA_DIRECT", "ZRA_NATIVE_LINK", "ZRA_OPENALEX"):
            if key in env:
                local.setenv(key, env[key])
            else:
                local.delenv(key, raising=False)
        server = create_server(client)

    # Exercise the actual live task binding without starting an external process.
    process = MagicMock(afr_session=None, afr_close=None, afr_sandbox=None)
    with client_links.pipe(turn, lambda *_: process, []):
        async with create_client_server_memory_streams() as (local_io, server_io):
            async with anyio.create_task_group() as group:
                group.start_soon(
                    server.run, *server_io, server.create_initialization_options()
                )
                async with ClientSession(*local_io) as session:
                    await session.initialize()
                    yield session
                group.cancel_scope.cancel()


@pytest.fixture
def direct(client_runtime, monkeypatch):
    from thesis_research import online_history

    rt, record = client_runtime
    online_history.initialize(rt.store)
    requests, turns, errors = [], [], []
    limited = set()

    def forbidden(*args, **kwargs):
        errors.append("plugin started an API reader or browser")
        raise AssertionError(errors[-1])

    rt.browsers = BrowserBridge()
    for method in ("public", "bind", "open_tab", "request"):
        monkeypatch.setattr(rt.browsers, method, forbidden)
    monkeypatch.setattr(rt.settings, "tinyfish_key", forbidden)
    monkeypatch.setattr(OpenAlex, "resolve", forbidden)
    monkeypatch.setattr(OpenAlex, "neighbors", forbidden)
    monkeypatch.setattr(rt.settings, "openalex_enabled", lambda: True)

    def respond(req):
        assert req.method == "GET" and req.url.host == "api.openalex.org"
        assert req.url.path == "/works"
        key = req.url.params["filter"]
        requests.append(key)
        if key in limited:
            return httpx.Response(429)
        paper = raw({"cites:W10": 11, "cited_by:W10": 12}[key])
        return httpx.Response(200, json={"meta": {"count": 1}, "results": [paper]})

    original = openalex_client.run

    async def offline(name, arguments, namespace):
        assert namespace == rt.namespace
        return await original(
            name,
            arguments,
            namespace,
            transport=httpx.MockTransport(respond),
            key="test",
        )

    async def local(client, name, arguments):
        assert client.task_id == turns[-1].current_task
        return ResearchTools(rt, client.task_id).call(name, arguments)

    monkeypatch.setattr(openalex_client, "run", offline)
    monkeypatch.setattr(ToolClient, "call", local)

    async def agent(turn):
        async with direct_session(turn, monkeypatch) as session:
            names = {tool.name for tool in (await session.list_tools()).tools}
            enabled = rt.settings.openalex_enabled()
            assert len(TOOLS) == 6
            assert names == set(TOOLS) | (OPENALEX_TOOLS if enabled else set())
            legacy = await session.call_tool("trace_citations", {})
            assert legacy.is_error and legacy.content[0].text == "unknown_tool"
            return await state.answer(session, turn)

    def run(turn):
        turns.append(turn)
        turn.on_session("same-thread")
        try:
            return asyncio.run(agent(turn))
        except ClientCancelled:
            assert turn.cancelled.is_set()
            raise
        except BaseException as exc:
            errors.append(repr(exc))
            raise

    state = SimpleNamespace(
        rt=rt,
        record=record,
        turns=turns,
        requests=requests,
        limited=limited,
        answer=None,
    )
    for name in client_workspace.RUNNERS:
        monkeypatch.setitem(client_workspace.RUNNERS, name, run)
    yield state
    assert not errors
    with rt.store.connect() as db:
        for turn in turns:
            assert not db.execute(
                "select 1 from task_online_sources where task_id=?",
                (turn.current_task,),
            ).fetchone()


async def lookup(session, direction):
    result = await session.call_tool("openalex_search", {"filter": direction + ":W10"})
    text = result.content[0].text
    if result.is_error:
        assert text == "OpenAlex HTTP 429"
        return text
    return json.loads(text)["results"][0]["title"]


@pytest.mark.parametrize(
    "backend", ["antigravity", "deepseek", "codex", "claude", "workbuddy"]
)
def test_direct_index_preserves_client_choice_and_request_id(direct, backend):
    question = "查一下 W10 的引文网络，"

    async def answer(session, turn):
        assert turn.prompt == question
        assert turn.permissions.mode == "forward" and not turn.permissions.metadata_only
        return "\n".join([await lookup(session, key) for key in ("cites", "cited_by")])

    direct.answer = answer
    task, cid = submit(direct.rt, backend, question)
    assert task["status"] == "completed" and task["route_reason"] == "client:" + backend
    assert len(direct.turns) == 1
    assert direct.requests == ["cites:W10", "cited_by:W10"]
    assert task["result"] == "Work number 11\nWork number 12"
    assert not direct.rt.chat.detail(cid, task["task_id"])["references"]


def test_api_requires_configured_model(client_runtime, monkeypatch):
    rt, _ = client_runtime
    monkeypatch.setattr(rt.settings, "snapshot", lambda **kw: {"main": {"key": ""}})
    with pytest.raises(HTTPException, match="主模型"):
        submit(rt, "api", "谁引用了 W10？")


async def no_openalex(session, turn):
    result = await session.call_tool("openalex_search", {"filter": "cites:W10"})
    assert result.is_error and result.content[0].text == "unknown_tool"
    return "client handled the request"


def test_disabled_hides_tool_without_blocking_client(direct, monkeypatch):
    monkeypatch.setattr(direct.rt.settings, "openalex_enabled", lambda: False)
    question = "查一下这篇文章的引文网络"
    direct.answer = no_openalex
    task, _ = submit(direct.rt, "antigravity", question)
    assert task["status"] == "completed"
    assert task["result"] == "client handled the request"
    assert direct.turns[0].prompt == question
    assert not direct.requests


def test_unavailable_no_plugin_browser_fallback(direct):
    direct.limited.add("cites:W10")

    async def answer(session, turn):
        return await lookup(session, "cites")

    direct.answer = answer
    task, _ = submit(direct.rt, "deepseek", "谁引用了 W10？")
    assert direct.requests == ["cites:W10"]
    assert task["status"] == "completed" and task["result"] == "OpenAlex HTTP 429"


def test_api_unknown_source_and_quota_do_not_mean_no_citations(monkeypatch):
    def unavailable(*args):
        raise IndexUnavailable("请求额度不足")

    monkeypatch.setattr(OpenAlex, "resolve", unavailable)
    reports = []
    tools = CitationTools(
        api_reader(),
        None,
        None,
        lambda _, event: reports.append(event),
        "引文追踪",
    )
    trace = tools.tools()[0]
    for seed, issue in (("〔网88〕", "未找到"), ("W10", "额度不足")):
        data = json.loads(trace.invoke({"seed": seed}))
        assert issue in data["issues"][0] and "未知" in data["status"]
        assert not data["candidates"] and not data["edges"]
        assert reports[-1]["count"] is None


@pytest.mark.parametrize("action", ["cancel", "revoke"])
def test_active_client_tool_access_is_revoked(direct, action):
    rt = direct.rt
    denied = []

    async def answer(session, turn):
        args = {"chunk_id": CHUNK}
        assert not (await session.call_tool("chunk_read", args)).is_error
        if action == "cancel":
            assert rt.chat.stop(cid, turn.current_task)["requested"]
        else:
            rt.registry.reconcile([direct.record | {"attachment_key": "ADDED001"}])
        result = await session.call_tool("chunk_read", args)
        assert result.is_error
        denied.append(result.content[0].text)
        return "no access"

    direct.answer = answer
    cid = rt.store.create_conversation()
    task, _ = submit(rt, "antigravity", "查这篇论文的引文网络", cid)
    if action == "cancel":
        assert task["end_reason"] == "cancelled"
        assert denied == ["client_task_not_active"]
    else:
        assert task["status"] == "completed" and task["result"] == "no access"
        assert len(denied) == 1 and "not_authorized" in denied[0]
    assert not direct.requests


def test_opt_out_removes_openalex_from_next_turn(direct, monkeypatch):
    rt = direct.rt
    question = "查这篇论文的引文网络"

    async def answer(session, turn):
        monkeypatch.setattr(rt.settings, "openalex_enabled", lambda: False)
        return "first turn"

    direct.answer = answer
    first, cid = submit(rt, "antigravity", question)
    assert first["status"] == "completed"
    direct.answer = no_openalex
    second, _ = submit(rt, "antigravity", question, cid)
    assert second["status"] == "completed"
    before, after = direct.turns
    assert before.live_slot and after.live_slot and before.live_slot != after.live_slot
    assert before.mcp["env"]["ZRA_OPENALEX"] == "1"
    assert "ZRA_OPENALEX" not in after.mcp["env"]
    assert not direct.requests


def test_partial_index_report(direct):
    direct.limited.add("cited_by:W10")

    async def answer(session, turn):
        return "\n".join([await lookup(session, key) for key in ("cites", "cited_by")])

    direct.answer = answer
    task, _ = submit(direct.rt, "deepseek", "查看 W10 的引文网络")
    assert direct.requests == ["cites:W10", "cited_by:W10"]
    assert task["status"] == "completed"
    assert task["result"] == "Work number 11\nOpenAlex HTTP 429"


def test_stale_excerpt_in_same_conversation(direct, monkeypatch):
    from thesis_research import online_history

    rt = direct.rt
    cid = rt.store.create_conversation()
    old = rt.store.create_task("old query", "AGENT", "api", "model", cid)
    rt.store.finish_task(old, "completed", "agent_finished", "old answer")
    history = api_reader()
    source = "〔网1〕"
    history.papers[source] = dict(source=source, title="Work number 11", body_read=True)
    history.pages[source] = [{"text": "old delivered body"}]
    history.delivered.add((source, 0))
    online_history.save(history, rt.store, cid, old)
    excerpts = online_history.presentation_excerpts
    saved = excerpts(rt.store, cid, old, {source})[source]
    assert saved["excerpt"] == "old delivered body"

    def no_previous_sources(store, chat, task, sources):
        assert not sources
        return excerpts(store, chat, task, sources)

    monkeypatch.setattr(online_history, "presentation_excerpts", no_previous_sources)
    for question, direction, title in [
        ("追踪 W10 的引文网络", "cites", "Work number 11"),
        ("谁引用了 W10？", "cites", "Work number 11"),
        ("列出 W10 的参考文献", "cited_by", "Work number 12"),
    ]:

        async def answer(session, turn, key=direction):
            return await lookup(session, key)

        direct.answer = answer
        task, _ = submit(direct.rt, "deepseek", question, cid)
        assert task["status"] == "completed" and task["result"] == title
        assert "old delivered body" not in direct.turns[-1].prompt
        assert task["route_reason"] == "client:deepseek"
        detail = direct.rt.chat.detail(cid, task["task_id"])
        assert not detail["references"] and not detail["citations"]
        assert not rt.store.read_ids(task["task_id"])
        assert "old delivered body" not in json.dumps(detail, ensure_ascii=False)
    sessions = [turn.session for turn in direct.turns]
    assert sessions == [None, "same-thread", "same-thread"]


@pytest.mark.parametrize(
    "message,expected",
    [
        ("Failed to fetch", 2),
        ("login_required", 1),
        ("permission_required", 1),
        ("wrong_title", 1),
        ("needs_user", 1),
    ],
)
def test_one_transient_pdf_retry_only(monkeypatch, message, expected):
    from zotero_research.online_routing import AutoOnlinePaperReader
    from zotero_research.browser_reader import BrowserPaperReader

    routes = SimpleNamespace(
        sites=[], requested=set(), requested_urls=set(), sessions=[1], tabs=[]
    )
    reader = AutoOnlinePaperReader(None, routes, lambda: None, None)
    reader.openalex_enabled = True
    url = "https://arxiv.org/pdf/2010.11929"
    reader.papers["〔网1〕"] = dict(url=url, pdf_url=url, openalex_id="W10")
    monkeypatch.setattr(
        reader, "_source_browser", lambda _: SimpleNamespace(describe=lambda: {})
    )
    calls = []

    def fail(self, link, *args):
        calls.append(link)
        raise ValueError(message)

    monkeypatch.setattr(BrowserPaperReader, "open_source", fail)
    with pytest.raises(ValueError, match=message):
        reader._browser_fetch(url, "〔网1〕", 0, 1)
    assert calls == [url] * expected
    with pytest.raises(ValueError, match=message):
        reader._browser_fetch(url, "〔网1〕", 0, 1)
    assert len(calls) == expected + 1


@pytest.mark.parametrize(
    "status,n",
    [(401, 1), (403, 1), (404, 1), (429, 1), (502, 2), (503, 2), (504, 2), (400, 1)],
)
def test_only_transient_openalex_error_gets_retried(monkeypatch, status, n):
    from contextlib import contextmanager

    seen = []

    @contextmanager
    def stream(method, url, **kw):
        assert url.startswith("https://api.openalex.org/works/")
        seen.append(url)
        yield httpx.Response(
            status if len(seen) == 1 else 200,
            request=httpx.Request(method, url),
            json=raw(),
        )

    monkeypatch.setattr(httpx, "stream", stream)
    index = OpenAlex(lambda: None)
    if n == 2:
        assert index.resolve("W10")["openalex_id"] == "W10"
    else:
        with pytest.raises(IndexUnavailable):
            index.resolve("W10")
    assert len(seen) == n and index.remaining == 12 - n


def test_exact_openalex_pdf_without_filename_suffix():
    from zotero_research.fulltext_links import source_pdf_url

    url = "https://journal.example/article/download/123/45"
    paper = dict(openalex_id="W10", pdf_url=url)
    assert source_pdf_url(paper, url)
    assert not source_pdf_url(paper, url + "6")
    assert not source_pdf_url({"pdf_url": url}, url)
    assert not source_pdf_url({"openalex_id": "W10"}, url)
    assert source_pdf_url({}, "https://journal.example/paper.pdf")


@pytest.mark.parametrize("key", [None, "test-key"])
def test_api_prefers_connected_browser_for_openalex_pdf(monkeypatch, key):
    from zotero_research.online_routing import AutoOnlinePaperReader
    from zotero_research.browser_reader import BrowserPaperReader

    url = "https://journal.example/article/download/123/45"
    routes = SimpleNamespace(
        sites=[],
        requested=set(),
        requested_urls=set(),
        sessions=[1],
        tabs=[],
        matches=lambda _: [],
    )
    reader = AutoOnlinePaperReader(key, routes, lambda: None, None)
    reader.openalex_enabled = True
    source = "〔网1〕"
    reader.papers[source] = dict(url=url, openalex_id="W10", source=source, pdf_url=url)
    reader.exposed.add(source)
    calls = []

    def loaded(*a):
        calls.append(a)
        return {}

    monkeypatch.setattr(reader, "_browser_fetch", loaded)
    monkeypatch.setattr(
        BrowserPaperReader, "_load", lambda self, ref: (ref, ["page one"])
    )
    assert reader._load(source) == (source, ["page one"])
    assert calls == [(url, source, 0, 1)]
