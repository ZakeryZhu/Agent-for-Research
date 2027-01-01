"""Exercise Zotero's actual settings and task routes with an offline search response."""

import copy
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessageChunk

from test_chat_workspace import fixture_service
from test_zotero_adapter import MemoryVault
from thesis_research import tinyfish
from zotero_research.api import create_app
from zotero_research.indexing import StagedWorker
from zotero_research.runtime import PluginWorkspace, ProfileRuntime
from zotero_research.settings import DEFAULT, Settings, Vault


@pytest.mark.parametrize(
    "search_status, fetch_status, deepen",
    [(200, 200, False), (200, 200, True), (200, 503, False), (429, 200, False)],
)
def test_agent_search_and_conclusion_respect_permission_and_budget(
    tmp_path, monkeypatch, search_status, fetch_status, deepen
):
    calls = []
    paper_url = "https://doi.org/10.1234/synthetic"
    key = "synthetic-tinyfish-secret"
    query = "联网查找叙事视角与小说翻译"
    abstract = (
        "This author-written abstract describes narrative focalization in fiction."
    )
    body_text = (
        "The authors compare first-person and third-person focalization in paired passages. "
        * 3
    )
    conclusion = (
        "Reconstructive reception changes the relation between narrative voice and its audience. "
        * 300
    )
    evidence_gap = "结论没有说明适用范围，续读核对哪些叙事样本支持这个发现。"

    def upstream(request):
        calls.append(request)
        if request.url.host == "api.fetch.tinyfish.ai":
            if fetch_status != 200:
                return httpx.Response(fetch_status, json={"error": key})
            assert json.loads(request.content) == {
                "urls": [paper_url],
                "format": "markdown",
                "links": True,
            }
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "url": paper_url,
                            "final_url": "https://example.org/article",
                            "title": "Synthetic translation study",
                            "text": (
                                f"# Synthetic translation study\n\n## Abstract\n\n{abstract}\n\nKeywords: fiction"
                                f"\n\n1 Introduction\n\n{body_text}\n\n2 Conclusion\n\n{conclusion}"
                            ),
                        }
                    ]
                },
            )
        if search_status != 200:
            return httpx.Response(search_status, json={"error": key})
        paper = {
            "title": "Synthetic translation study",
            "url": paper_url,
            "authors": ["A. Example"],
            "year": 2024,
            "venue": "Example Journal",
            "snippet": "A synthetic research result.",
            "pdf_url": "javascript:alert(1)",
        }
        return httpx.Response(
            200,
            json={
                "results": [
                    paper,
                    paper,
                    {"title": "Unsafe result", "url": "javascript:alert(2)"},
                    {
                        "title": "Outside the requested site",
                        "url": "https://notdoi.org/outside",
                    },
                ]
            },
        )

    monkeypatch.setattr(
        tinyfish,
        "httpx",
        SimpleNamespace(
            Client=lambda **kw: httpx.Client(
                transport=httpx.MockTransport(upstream), **kw
            ),
            AsyncClient=lambda **kw: httpx.AsyncClient(
                transport=httpx.MockTransport(upstream), **kw
            ),
            Response=httpx.Response,
            TimeoutException=httpx.TimeoutException,
            RequestError=httpx.RequestError,
        ),
    )
    monkeypatch.setenv("ZRA_HOME", str(tmp_path / "runtime"))
    monkeypatch.setattr(StagedWorker, "start", lambda self: None)
    runtimes = []
    seen_questions = []
    seen_tools = []
    conclusions_seen = []

    def factory(directory, namespace):
        runtime = ProfileRuntime(directory, namespace)
        service = fixture_service(directory, delay=0.01)
        original_factory = service.agent_factory

        def agent_factory(config, rag, store):
            agent = original_factory(config, rag, store)
            original_stream = agent.model.stream
            original_bind = agent.model.bind_tools

            def bind_tools(bound_tools):
                seen_tools.append({tool.name for tool in bound_tools})
                return original_bind(bound_tools)

            def call(name, args, number):
                return AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "name": name,
                            "args": json.dumps(args, ensure_ascii=False),
                            "id": f"online-{number}",
                            "index": 0,
                        }
                    ],
                    response_metadata={"finish_reason": "tool_calls"},
                    usage_metadata=agent.model.usage,
                )

            def stream(messages):
                start = max(
                    i
                    for i, m in enumerate(messages)
                    if m.type == "human"
                    and isinstance(m.content, str)
                    and m.content.startswith("本轮用户问题（含研究范围与选区）：")
                )
                active = messages[start:]
                initial = active[0].content
                seen_questions.append(initial)
                current_question = initial.split(
                    "本轮用户问题（含研究范围与选区）：\n", 1
                )[-1]
                if (
                    "本轮 online search 已启用" in initial
                    and current_question.startswith("联测搜索")
                ):
                    search_results = [
                        json.loads(m.content)
                        for m in active
                        if m.type == "tool" and m.name == "search_online_papers"
                    ]
                    pages = [
                        json.loads(m.content)
                        for m in active
                        if m.type == "tool" and m.name == "read_online_paper"
                    ]
                    opened = [
                        json.loads(m.content)
                        for m in active
                        if m.type == "tool" and m.name == "open_online_source"
                    ]
                    assert (
                        body_text.strip() not in initial
                        and "Reconstructive reception" not in initial
                        and paper_url not in initial
                    )
                    if not search_results:
                        assert calls == []
                        yield call(
                            "search_online_papers",
                            {"query": query, "domains": ["doi.org"]},
                            0,
                        )
                        return
                    if search_results[0].get("fulltext_status") == "selection_required":
                        # An unscoped first call must not issue an outbound request.
                        if len(search_results) == 1:
                            assert calls == []
                            yield call(
                                "search_online_papers",
                                {
                                    "query": query,
                                    "domains": ["doi.org"],
                                    "selection": "lookup",
                                },
                                "scoped",
                            )
                            return
                        search_results = search_results[1:]
                    if fetch_status == 200 and search_status == 200:
                        last_tool = max(
                            i for i, m in enumerate(active) if m.type == "tool"
                        )
                        notices = [
                            str(m.content)
                            for m in active[last_tool + 1 :]
                            if "在线材料进度" in str(m.content)
                        ]
                        expected_read = 1 if any(p.get("passage") for p in pages) else 0
                        if notices:
                            assert (
                                "候选 1 篇" in notices[-1]
                                and "原始摘要 1 篇" in notices[-1]
                            )
                            assert f"结论或正文 {expected_read} 篇" in notices[-1]
                        else:
                            assert (
                                pages and "passage" not in pages[-1]
                            )  # Rejected call changed no delivery counters.
                        results = search_results[0]["candidates"]
                        assert [p["title"] for p in results] == [
                            "Synthetic translation study"
                        ]
                        assert (
                            results[0]["abstract"] == abstract
                            and "passage" not in results[0]
                        )
                        if not opened:
                            yield call(
                                "open_online_source",
                                {"url": paper_url, "source": "〔网1〕"},
                                "open",
                            )
                            return
                        assert opened[0]["cached"] and "passage" not in opened[0]
                        if not pages:
                            yield call("read_online_paper", {"source": "〔网1〕"}, 1)
                            return
                        first = pages[0]
                        assert (
                            first["passage"]["heading"] == "2 Conclusion"
                            and first["passage"]["kind"] == "结论"
                        )
                        assert (
                            body_text.strip() not in first["passage"]["text"]
                            and "abstract" not in first
                        )
                        if len(pages) == 1:
                            conclusions_seen.append(first["page_cursor"])
                            if deepen:
                                yield call(
                                    "read_online_paper",
                                    {
                                        "source": "〔网1〕",
                                        "cursor": first["next_cursor"],
                                    },
                                    2,
                                )
                                return
                        if deepen and len(pages) == 2:
                            assert (
                                "证据缺口" in pages[1]["message"]
                                and "passage" not in pages[1]
                            )
                            yield call(
                                "read_online_paper",
                                {
                                    "source": "〔网1〕",
                                    "cursor": first["next_cursor"],
                                    "purpose": evidence_gap,
                                },
                                3,
                            )
                            return
                        if deepen:
                            assert pages[-1]["page_cursor"] != first["page_cursor"]
                    yield from original_stream(messages)
                    return
                yield from original_stream(messages)

            agent.model.stream = stream
            agent.model.bind_tools = bind_tools
            return agent

        service.agent_factory = agent_factory
        runtime.settings = Settings(
            directory, namespace, Vault(namespace, MemoryVault())
        )
        config = copy.deepcopy(DEFAULT)
        config["connections"][0]["api_key"] = "synthetic-chat-key"
        config["roles"]["main"]["model"] = service.config.agent_model
        config["chat_models"] = [
            {
                "id": "fixture-main",
                "name": "Fixture",
                "connection": "deepseek",
                "model": service.config.agent_model,
                "context_window": 1_000_000,
                "max_output_tokens": 32_000,
            }
        ]
        runtime.settings.save(config)
        runtime.registry.authorize([{"library_id": 1}], True)
        runtime.store = service.store
        runtime.service = lambda roles, scope, **kwargs: service
        runtime.facade.store = runtime.store
        runtime.chat = PluginWorkspace(runtime)
        runtimes.append(runtime)
        return runtime

    headers = {"Authorization": "Bearer fixture-pairing"}
    root = "/v1/paper-search"
    with TestClient(create_app("fixture-pairing", factory)) as client:
        cid = client.post(root + "/conversations", headers=headers).json()["id"]
        task_url = root + f"/conversations/{cid}/tasks"
        body = {
            "question": "联测搜索：" + query,
            "request_id": "online-paper-search-001",
            "online_search": True,
        }
        assert client.post(task_url, headers=headers, json=body).status_code == 422
        assert calls == []
        saved = client.put(
            root + "/settings/tinyfish", headers=headers, json={"api_key": key}
        )
        assert saved.status_code == 200 and saved.json()["has_key"]
        public = client.get(root + "/settings", headers=headers)
        assert key not in saved.text and key not in public.text
        assert key not in runtimes[0].settings.path.read_text("utf-8")
        assert runtimes[0].settings.snapshot()["main"]["key"] == "synthetic-chat-key"

        offline = client.post(
            task_url,
            headers=headers,
            json=body
            | {
                "online_search": False,
                "request_id": "offline-paper-search-001",
            },
        ).json()
        client.get(task_url + "/" + offline["task_id"] + "/events", headers=headers)
        assert calls == []
        assert "TinyFish" not in seen_questions[-1]
        assert {"search_online_papers", "read_online_paper"} <= seen_tools[
            -1
        ]  # Stable schemas; authorization is enforced when tools execute.

        allowed = client.post(
            task_url,
            headers=headers,
            json=body
            | {
                "question": "请基于库内材料回答。" + "详细写作要求" * 120,
                "request_id": "allowed-no-search-001",
            },
        )
        assert allowed.status_code == 200
        client.get(
            task_url + "/" + allowed.json()["task_id"] + "/events", headers=headers
        )
        assert (
            calls == []
            and {"search_online_papers", "read_online_paper"} <= seen_tools[-1]
        )
        assert (
            "### 联网检索结果"
            not in client.get(root + f"/conversations/{cid}", headers=headers).json()[
                "messages"
            ][-1]["text"]
        )

        prior = client.get(root + f"/conversations/{cid}", headers=headers).json()[
            "messages"
        ][-1]
        quote = {
            "conversation_id": cid,
            "source_message_id": prior["id"],
            "text": "第一段真实增量",
        }
        monkeypatch.setattr(runtimes[0].registry, "authorization", lambda: None)
        online = client.post(
            task_url, headers=headers, json=body | {"quote": quote}
        ).json()
        assert online["scope"]["total"] == 0
        stream = client.get(
            task_url + "/" + online["task_id"] + "/events", headers=headers
        )
        assert "正在联网查找资料" in stream.text
        messages = client.get(root + f"/conversations/{cid}", headers=headers).json()[
            "messages"
        ]
        answer = messages[-1]
        assert answer["status"] == "completed"
        assert len(calls) == (
            1 + (1 if fetch_status == 200 else 3) if search_status == 200 else 3
        )
        assert dict(calls[0].url.params) == {
            "query": query,
            "domain_type": "research_paper",
            "include_domains": "doi.org",
        }
        assert (
            calls[0].url.host == "api.search.tinyfish.ai"
            and calls[0].headers["X-API-Key"] == key
        )
        assert key not in answer["text"] and key not in stream.text
        assert "### 联网检索结果" not in answer["text"]
        detail = client.get(task_url + "/" + online["task_id"], headers=headers).json()
        if search_status == 200:
            assert (
                "Synthetic translation study" not in answer["text"]
            )  # The model did not cite this candidate.
            candidates = [r for r in detail["references"] if r.get("candidate")]
            assert (
                len(candidates) == 1
                and candidates[0]["name"] == "Synthetic translation study"
            )
            assert candidates[0]["publication_url"] == paper_url
            assert "javascript:" not in answer["html"]
            assert calls[1].headers["X-API-Key"] == key
            if fetch_status == 200:
                assert conclusions_seen
                assert "已读原始摘要、结论片段" in candidates[0]["excerpt"]
                assert candidates[0]["read_url"]
                events = json.loads(detail["diagnostics"])
                delivered = [
                    e["details"] for e in events if e["action"] == "已交付在线正文片段"
                ]
                assert [e["heading"] for e in delivered] == ["2 Conclusion"] * (
                    2 if deepen else 1
                )
                assert all(e["tokens"] <= tinyfish.PAGE_TOKENS for e in delivered)
                assert (
                    any(e["details"].get("purpose") == evidence_gap for e in events)
                    == deepen
                )
            else:
                assert "仅检索片段" in candidates[0]["excerpt"]
                assert "HTTP 503" in detail["diagnostics"]
        else:
            assert "HTTP 429" in detail["diagnostics"]


def test_explicit_copy_recovers_unreachable_pdf_without_using_wrong_article(
    monkeypatch,
):
    original = "https://example.org/unreachable.pdf"
    copy_url = "https://example.com/reprint"
    unrelated = "https://example.edu/author-index"
    title = "跨文化叙事中的修辞视角"
    first = {
        "source": "〔网1〕",
        "title": title,
        "url": original,
        "snippet": "首篇的搜索片段",
    }
    other = {
        "source": "〔网2〕",
        "title": "另一篇修辞学论文",
        "url": unrelated,
        "snippet": "只有检索片段",
    }
    summary = (
        "本文讨论跨文化叙事中的修辞视角，并对小说章节中的叙述者与读者关系进行比较。"
    )
    document = (
        f"## {title}\n\n摘 要 :{summary}\n\n关键词：叙事\n\n一、叙事视角\n"
        + "正文对具体篇章做了核对。" * 20
    )

    def fetch(method, endpoint, key, check, **kwargs):
        assert method == "POST" and endpoint == tinyfish.FETCH_URL
        assert kwargs["json"]["urls"] == [copy_url, original, unrelated]
        return {
            "results": [
                {"url": copy_url, "text": document},
                {"url": unrelated, "text": document},
            ],
            "errors": [{"url": original, "error": "target_unreachable"}],
        }

    query, urls = tinyfish.split_question(
        f"比较相关论文 {copy_url}，http://127.1/private"
    )
    assert "比较相关论文" in query and urls == [copy_url]
    monkeypatch.setattr(tinyfish, "_request_json", fetch)
    papers, count = tinyfish.fetch_papers("unused", [first, other], urls, lambda: None)
    assert count == 3
    assert papers[0]["abstract"] == summary and papers[0]["read_url"] == copy_url
    assert papers[0]["sections"][0]["title"] == "一、叙事视角"
    assert not papers[0].get("body_read")
    assert tinyfish.reading_label(papers[1]) == "仅检索片段"


def test_abstract_only_page_is_not_reported_as_full_text():
    text = "## Abstract\n\nThis article reports the authors’ comparison of three rhetorical strategies.\n\nKeywords: rhetoric"
    record = tinyfish._read_record({"text": text})
    assert record["abstract"] and "sections" not in record


def test_pdf_back_matter_mentions_do_not_cut_off_the_conclusion():
    text = (
        "1 Introduction\nThis paper evaluates three ways to identify a quotation in a longer text.\n"
        "2 Methods\nFull specifications and the scoring rubric are provided in\nAppendix B.\n"
        "References to earlier experiments were included in the baseline.\n"
        "6 Conclusion\nThe evaluation shows that the third approach improves recall across two corpora.\n"
        "References\nBibliographic entry"
    )
    result = tinyfish._read_record({"text": text})
    assert [section["title"] for section in result["sections"]] == [
        "1 Introduction",
        "2 Methods",
        "6 Conclusion",
    ]
    assert "Appendix B." in result["sections"][1]["text"]
    assert "third approach improves recall" in result["sections"][-1]["text"]
    assert "Bibliographic entry" not in result["sections"][-1]["text"]


def test_explicit_pdf_without_metadata_uses_printed_title(monkeypatch):
    url = "https://example.com/journal-paper.pdf"
    text = (
        "Journal of Synthetic Research\n“文体\n分析和小说修辞”综述\n作者：张三\n摘 要："
        "本文在两个案例中比较了叙事视角对读者判断的影响，并概述了原始研究的局限。\n关键词：叙事"
    )
    monkeypatch.setattr(
        tinyfish,
        "_request_json",
        lambda *a, **kw: {"results": [{"url": url, "text": text}]},
    )
    rows, _ = tinyfish.fetch_papers("unused", [], [url], lambda: None)
    assert rows[0]["title"] == "“文体分析和小说修辞”综述"
    assert rows[0]["abstract"] and "sections" not in rows[0]


def test_online_pages_are_bounded_and_duplicate_pages_are_omitted():
    import tiktoken

    article = {
        "source": "〔网1〕",
        "title": "Example",
        "fetch_checked": True,
        "sections": [
            {"title": "Introduction", "text": "irrelevant to the experiment " * 250},
            {
                "title": "Conclusion",
                "text": "regression findings and confidence intervals " * 2500,
            },
        ],
    }
    reader = tinyfish.OnlinePaperReader(
        "unused", [article], lambda: None, tiktoken.get_encoding("cl100k_base")
    )
    assert "confidence intervals" not in reader.catalogue()
    assert (
        reader.read("〔网1〕", outline=True)["sections"][-1]["heading"] == "Conclusion"
    )
    first = reader.read("〔网1〕", query="confidence intervals")
    assert (
        first["passage"]["section"] == 2
        and len(reader._tokens(first["passage"]["text"])) <= tinyfish.PAGE_TOKENS
    )
    batch = {}
    assert reader.fit(first, 40, batch)["next_cursor"] == first["page_cursor"]
    assert reader.fit(first, tinyfish.PAGE_TOKENS + 300, batch) == first
    assert "passage" not in reader.fit(first, tinyfish.PAGE_TOKENS + 300, batch)
    reader.accept(first)
    next_page = reader.read("〔网1〕", cursor=first["next_cursor"])
    assert next_page["page_cursor"] != first["page_cursor"]
    while "passage" in next_page:
        reader.accept(next_page)
        if not next_page["next_cursor"]:
            break
        next_page = reader.read("〔网1〕", cursor=next_page["next_cursor"])
    assert reader.tokens_read > 2500  # No separate 2,500-token online reading ceiling.


def test_named_conclusion_and_unlabelled_outline_are_distinguished():
    import tiktoken

    paragraph = "本节展开论证，以一组研究样本为依据解释不同场合的修辞策略。" * 10
    text = f"摘要：{paragraph}\n关键词：修辞\n引言\n{paragraph}\n结论与展望\n{paragraph}\n参考文献\n引用信息"
    article = {
        "source": "〔网1〕",
        "title": "带结论",
        "fetch_checked": True,
        **tinyfish._read_record({"text": text}),
    }
    other = {
        "source": "〔网2〕",
        "title": "无标题",
        "fetch_checked": True,
        **tinyfish._read_record({"text": text.replace("结论与展望", "二、讨论")}),
    }
    reader = tinyfish.OnlinePaperReader(
        "", [article, other], lambda: None, tiktoken.get_encoding("cl100k_base")
    )
    reader.catalogue()
    assert reader.read("〔网1〕")["passage"]["heading"] == "结论与展望"
    result = reader.read("〔网2〕")
    assert "passage" not in result and result["sections"][-1]["heading"] == "二、讨论"
    reader.accept(result)
    assert "正文" not in tinyfish.reading_label(other)
    result = reader.read("〔网2〕", section=result["sections"][-1]["section"])
    assert result["passage"]["kind"] == "正文"


def test_repeated_searches_reuse_candidates_without_separate_three_search_cap(
    monkeypatch,
):
    import tiktoken

    requests = []

    def search(key, query, check, domains, **kwargs):
        requests.append((query, domains))
        return [
            {"source": "ignored", "title": "Title", "url": "https://example.org/one"}
        ]

    monkeypatch.setattr(tinyfish, "search_papers", search)
    monkeypatch.setattr(
        tinyfish, "fetch_papers", lambda key, papers, urls, check, **kwargs: (papers, 1)
    )
    reader = tinyfish.OnlinePaperReader(
        "", [], lambda: None, tiktoken.get_encoding("cl100k_base")
    )
    original = reader.search("some search", ["example.org"])
    reader.accept_search(original)
    assert reader.search("  Some search ", ["EXAMPLE.org"])["candidates"] == []
    for i in range(1, 6):
        assert reader.search("different " + str(i), ["example.org"])["candidates"] == []
    assert "次数已用完" not in reader.search("one more", ["example.org"])["status"]
    assert len(requests) == 7 and len(reader.papers) == 1
