import copy
import json
from types import SimpleNamespace

from thesis_research.citation_presentation import present, strip_generated_catalogue
from thesis_research.workspace import markdown, ChatWorkspace
from test_chat_workspace import fixture_service

A = "doc_0123456789abcdef_chunk_0001"
A2 = "doc_0123456789abcdef_chunk_0002"
B = "doc_abcdef0123456789_chunk_0001"


def render(text, refs, papers=()):
    return present(text, refs, papers, renderer=markdown.render)


def test_document_number_reused_and_each_citation_keeps_exact_page_locator():
    refs = [
        {"chunk_id": A, "document_name": "第一篇", "pages": [2]},
        {"chunk_id": A2, "document_name": "第一篇", "pages": [9]},
        {"chunk_id": B, "document_name": "未实际引用的第二篇", "pages": [3]},
    ]
    papers = [
        {
            "source": "〔网5〕",
            "title": "在线论文",
            "url": "https://example.org/paper",
            "authors": ["Smith"],
            "year": 2024,
        },
        {
            "source": "〔网6〕",
            "title": "未引用的候选",
            "url": "https://example.org/unused",
        },
    ]
    original = f"第一判断（{A}，第2页）。在线观点〔网5〕。第二判断（{A2}，第9页）。\nSOURCES: {A}, {A2}, {B}"
    saved = copy.deepcopy((original, refs, papers))
    value = render(original, refs, papers)
    assert value.chunk_numbers == {A: 1, A2: 1}
    assert len(value.citations) == 2 and value.citations[0]["pages"] == [2, 9]
    assert f'data-citation-chunk="{A}"' in value.html
    assert f'data-citation-chunk="{A2}"' in value.html
    assert value.html.count('href="#zra-cite-1"') == 2
    assert "在线观点[2]" in value.text
    assert "未实际引用" not in value.text and "未引用的候选" not in value.text
    assert "SOURCES" not in value.text and "doc_" not in value.text
    assert (original, refs, papers) == saved


def test_exact_chunk_wrappers_become_single_numeric_citation_without_changing_prose():
    cid = "doc_aaaaaaaaaaaaaaaa_chunk_0001"
    raw = (
        f"研究结论〔{cid}〕。补充[{cid}]。核实【{cid}】。"
        f"（〔{cid}〕，第2页）。〔研究局限〕与【学术术语】保留。"
    )
    refs = [{"chunk_id": cid, "document_name": "测试文献", "pages": [2]}]
    value = render(raw, refs)
    assert value.text.startswith(
        "研究结论[1]。补充[1]。核实[1]。（[1]，第2页）。〔研究局限〕与【学术术语】保留。"
    )
    assert value.html.count('href="#zra-cite-1"') == 4
    assert value.html.count(f'data-citation-chunk="{cid}"') == 4
    assert not any(marker in value.text for marker in ("〔[1]〕", "[[1]]", "【[1]】"))
    assert "〔" + cid + "〕" in raw


def test_known_doi_merges_local_and_online_but_same_title_alone_does_not():
    papers = [
        {
            "source": "〔网1〕",
            "title": "Title",
            "url": "https://example.org/1",
            "doi": "10.1234/example",
        },
        {"source": "〔网2〕", "title": "Title", "url": "https://example.org/2"},
    ]
    value = render(
        f"在线〔网1〕，库内{A}，另一篇〔网2〕。",
        [
            {
                "chunk_id": A,
                "document_name": "Title",
                "doi": "https://doi.org/10.1234/EXAMPLE",
            }
        ],
        papers,
    )
    assert len(value.citations) == 2 and value.chunk_numbers[A] == 1
    assert value.citations[0]["sources"] == ["〔网1〕"]
    assert value.citations[0]["chunk_ids"] == [A]


def test_ambiguous_and_unknown_sources_stay_unverified_without_invented_metadata():
    value = render(
        "论断chunk_0001；另一项〔网99〕。", [{"chunk_id": A}, {"chunk_id": B}]
    )
    assert value.unresolved and not value.citations
    assert value.text.count("〔来源待核对〕") == 2
    value = render(f"已核查{A}。", [{"chunk_id": A}])
    assert value.citations[0]["authors"] == "" and value.citations[0]["year"] == ""
    assert "题名未记录" in value.text


def test_local_first_doi_merge_retains_online_url_and_reading_receipt():
    refs = [{"chunk_id": A, "document_name": "Title", "doi": "10.1234/example"}]
    papers = [
        {
            "source": "〔网1〕",
            "title": "Title",
            "doi": "https://doi.org/10.1234/EXAMPLE",
            "url": "https://example.org/paper",
            "abstract_read": True,
        }
    ]
    value = render(f"本地{A}；线上〔网1〕。", refs, papers)
    assert len(value.citations) == 1 and value.chunk_numbers[A] == 1
    assert value.citations[0]["url"] == "https://example.org/paper"
    assert value.citations[0]["reading_label"] == "已读原始摘要"
    assert value.citations[0]["sources"] == ["〔网1〕"]
    assert value.citations[0]["chunk_ids"] == [A]


def test_only_exact_program_catalogue_removed_and_scholarly_qualifications_preserved():
    papers = [{"source": "〔网1〕", "title": "Paper", "url": "https://example.org/p"}]
    body = "作者据此推测；尚不足以证明因果。\n\n## 核查范围与限制\n只读了摘要。"
    footer = "\n\n### 联网检索结果\n\n- 〔网1〕 [Paper](<https://example.org/p>) · **仅搜索片段**"
    assert strip_generated_catalogue(body + footer, papers) == body
    value = render(body + footer, [], papers)
    assert value.text == body and not value.citations
    model_prose = body + "\n\n### 联网检索结果\n\n这个栏目需要讨论材料缺口。"
    assert strip_generated_catalogue(model_prose, papers) == model_prose


def test_markup_in_metadata_and_placeholder_text_cannot_create_extra_citation_links():
    value = render(
        f"ZRACITATIONTOKEN0END {A}",
        [
            {
                "chunk_id": A,
                "document_name": "<script>alert(1)</script>",
                "url": "javascript:alert(2)",
            }
        ],
    )
    assert "ZRACITATIONTOKEN0END" in value.text
    assert "<script>" not in value.html and "javascript:" not in value.html
    assert value.html.count('href="#zra-cite-1"') == 1


def test_review_history_uses_snapshot_metadata_without_reauditing_every_task(tmp_path):
    service = fixture_service(tmp_path)
    chat = ChatWorkspace(service)
    cid = service.create_conversation()
    tid = service.store.create_task(
        "写文献综述", "AGENT", "test", service.config.agent_model, cid
    )
    service.store.add_conversation_message(cid, "user", "写文献综述", task_id=tid)
    raw = f"作者的结论（〔{A}〕，第2页）。"
    mid = service.store.add_conversation_message(
        cid, "assistant", raw, task_id=tid, source_chunk_ids=[A]
    )
    service.store.finish_task(tid, "completed", "agent_finished", raw)
    chat.runtime = SimpleNamespace(
        registry=SimpleNamespace(
            task_scope=lambda _: {
                "sources": [
                    {
                        "document_id": "doc_0123456789abcdef",
                        "metadata": {
                            "title": "真实题名",
                            "authors": ["张三"],
                            "year": "2020",
                        },
                    }
                ]
            }
        )
    )
    service.get_task = lambda _: (_ for _ in ()).throw(
        AssertionError("history must not perform full source audits")
    )
    message = chat.conversation(cid)["messages"][-1]
    assert message["citations"][0]["title"] == "真实题名"
    assert "张三（2020）. 真实题名" in message["text"]
    assert 'href="#zra-cite-1"' in message["html"]
    assert service.store.conversation_messages(cid)[-1]["content"] == raw
    quoted = chat._quote(
        cid,
        {
            "conversation_id": cid,
            "source_message_id": mid,
            "text": "作者的结论（张三，2020，第2页）。",
        },
    )
    assert quoted["source_message_id"] == mid


def test_explicit_alternate_style_is_not_silently_overwritten(tmp_path):
    chat = ChatWorkspace(fixture_service(tmp_path))
    task = {"task_id": "t", "status": "completed", "question": "请用 APA 7 写文献综述"}
    assert chat._review_presentation("作者（2024）指出。", task, []) is None


def test_bibliographic_pages_are_separate_from_pdf_locators_and_doi_is_normalized():
    ref = {
        "chunk_id": A,
        "document_name": "Article",
        "authors": ["Author"],
        "year": "2024",
        "publicationTitle": "Journal",
        "volume": "12",
        "issue": "3",
        "bibliographic_pages": "101–119",
        "pages": [4, 5],
        "DOI": "https://doi.org/10.1234/Test",
    }
    value = render(f"论点{A}", [ref])
    assert "Journal, 2024, 12(3): 101–119" in value.text
    assert "https://doi.org/10.1234/test" in value.text
    assert value.citations[0]["pages"] == [4, 5]


def test_online_detail_and_reload_use_same_numbers_and_preserve_raw_message(tmp_path):
    from thesis_research.online_history import initialize

    service = fixture_service(tmp_path)
    chat = ChatWorkspace(service)
    cid = service.create_conversation()
    tid = service.store.create_task(
        "写文献综述", "AGENT", "test", service.config.agent_model, cid
    )
    raw = "线上结论〔网2〕。"
    service.store.add_conversation_message(cid, "assistant", raw, task_id=tid)
    service.store.finish_task(tid, "completed", "agent_finished", raw)
    initialize(service.store)
    payload = {
        "papers": {
            "〔网2〕": {
                "source": "〔网2〕",
                "title": "Online Paper",
                "url": "https://example.org/p",
                "authors": ["Writer"],
                "year": 2022,
                "abstract_read": True,
                "abstract": "An original abstract saved from the publication.",
            }
        }
    }
    with service.store.connect() as db:
        db.execute(
            "INSERT INTO task_online_sources(task_id,conversation_id,payload) VALUES(?,?,?)",
            (tid, cid, json.dumps(payload)),
        )
    message = chat.conversation(cid)["messages"][-1]
    detail = chat.detail(cid, tid)
    assert message["text"].startswith("线上结论（Writer，2022）。")
    assert detail["references"][0]["citation_number"] == 1
    assert detail["references"][0]["chunk_id"] is None
    assert detail["references"][0]["url"] == "https://example.org/p"
    assert (
        detail["references"][0]["excerpt"]
        == "An original abstract saved from the publication."
    )
    assert detail["references"][0]["excerpt_kind"] == "abstract"
    assert message["citations"] == detail["citations"]
    assert service.store.conversation_messages(cid)[-1]["content"] == raw


def test_missing_online_metadata_stays_unverified_without_disabling_local_citations(
    tmp_path,
):
    chat = ChatWorkspace(fixture_service(tmp_path))
    task = {
        "task_id": "legacy",
        "status": "completed",
        "question": "写文献综述",
        "conversation_id": "old",
    }
    value = chat._review_presentation(
        f"本地结论〔{A}〕。历史论述〔网1〕。",
        task,
        [dict(chunk_id=A, title="论文", authors=["张三"], year=2020)],
    )
    assert value.text.startswith("本地结论（张三，2020）。历史论述〔来源待核对〕。")
    assert value.unresolved and value.chunk_numbers == {A: 1}
    assert "〔网1〕" not in value.text
