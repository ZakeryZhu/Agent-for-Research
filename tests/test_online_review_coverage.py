"""Online literature breadth, delivered evidence and resumable source identity."""

import json
import sqlite3
from contextlib import contextmanager

import pytest
import tiktoken

from thesis_research import tinyfish, online_history


def paper(n, **extra):
    return {
        "source": f"〔网{n}〕",
        "title": f"Study {n}",
        "url": f"https://example.org/paper/{n}",
        "authors": ["A. Author"],
        "year": 2025,
        "venue": "Journal",
        "snippet": "Search snippet only",
        "pdf_url": "",
        **extra,
    }


def reader(papers=(), check=lambda: None):
    return tinyfish.OnlinePaperReader(
        "synthetic-key", list(papers), check, tiktoken.get_encoding("cl100k_base")
    )


class Store:
    def __init__(self, path):
        self.path = str(path)

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path)
        try:
            with connection:
                yield connection
        finally:
            connection.close()


def test_all_candidates_retained_and_fetch_is_not_reading(monkeypatch):
    monkeypatch.setattr(
        tinyfish, "search_papers", lambda *a, **kw: [paper(i) for i in range(1, 9)]
    )

    def fetch(key, papers, urls, check, **kwargs):
        return [
            p | {"abstract": "An original author abstract.", "fetch_checked": True}
            if i < 4
            else p
            for i, p in enumerate(papers)
        ], 4

    monkeypatch.setattr(tinyfish, "fetch_papers", fetch)
    r = reader()
    result = r.search("rhetoric history")
    assert len(result["candidates"]) == 8
    assert (
        r.coverage()["candidates_delivered"]
        == r.coverage()["original_abstracts_read"]
        == 0
    )
    # A fetched abstract omitted by input fitting must never get a read receipt.
    r.accept_search(
        {
            "candidates": [
                {"source": p["source"], "title": p["title"]}
                for p in result["candidates"]
            ]
        }
    )
    assert r.coverage()["candidates_delivered"] == 8
    assert r.coverage()["original_abstracts_read"] == 0
    assert r.coverage()["snippet_or_metadata_only"] == 8
    r.accept_search(result)
    assert r.coverage()["original_abstracts_read"] == 4
    assert r.coverage()["new_papers_read"] == 4
    assert r.coverage()["body_papers_read"] == 0


def test_reading_beyond_old_limits_still_checks_actual_input_and_cancel():
    papers = [
        paper(
            i,
            fetch_checked=True,
            sections=[{"title": "Conclusion", "text": "evidence statement " * 130}],
        )
        for i in range(1, 19)
    ]
    checks = []
    r = reader(papers, lambda: checks.append(True))
    r.catalogue()
    r.accept_catalogue()
    for p in papers:
        result = r.read(p["source"])
        assert "passage" in result
        assert "passage" not in r.fit(result, 10, {})
        assert r.fit(result, 2500, {}) == result
        r.accept(result)
    assert r.requests == 18 and r.tokens_read > 2500
    assert r.coverage()["body_papers_read"] == r.coverage()["conclusions_read"] == 18
    assert len(checks) >= 18
    r.check = lambda: (_ for _ in ()).throw(RuntimeError("cancelled"))
    with pytest.raises(RuntimeError, match="cancelled"):
        r.read("〔网1〕")


def test_dedup_retains_source_and_exposes_alternative_copy(monkeypatch):
    old = paper(1, doi="10.1234/same", fetch_checked=True)
    duplicate = paper(
        2,
        title="Study 1",
        url="https://publisher.org/new-location",
        doi="https://doi.org/10.1234/SAME",
    )
    monkeypatch.setattr(
        tinyfish, "search_papers", lambda *a, **kw: [duplicate, paper(3)]
    )
    monkeypatch.setattr(
        tinyfish, "fetch_papers", lambda key, papers, urls, check, **kwargs: (papers, 0)
    )
    r = reader([old])
    r.catalogue()
    r.accept_catalogue()
    found = r.search("another publicly available copy")
    assert len(r.papers) == 2
    assert found["updated_sources"][0]["source"] == "〔网1〕"
    assert "https://publisher.org/new-location" in r.papers["〔网1〕"]["alternate_urls"]
    assert r.papers["〔网1〕"]["fetch_checked"] is False
    assert r.coverage()["body_papers_read"] == 0
    assert tinyfish.same_paper(old, old | {"url": old["url"] + "?utm_source=x#section"})
    assert not tinyfish.same_paper(paper(1), paper(2, title="Study 1", year=2024))


def test_coverage_notice_is_delta_only_and_not_a_reading_gate():
    r = reader([paper(1, abstract="The original abstract", fetch_checked=True)])
    assert r.coverage_notice() == ""
    initial = r.coverage_notice(require_online=True)
    assert "候选 0" in initial and r.coverage_notice(require_online=True) == ""
    r.catalogue()
    assert r.coverage()["original_abstracts_read"] == 0
    r.accept_catalogue()
    assert "原始摘要 1" in r.coverage_notice(require_online=True)
    assert r.coverage_notice(require_online=True) == ""
    assert "abstract" not in r.read(
        "〔网1〕"
    )  # Already delivered; no repeated abstract text.


def test_resumption_keeps_receipts_and_search_cache_but_next_task_resets_counts(
    tmp_path, monkeypatch
):
    store = Store(tmp_path / "sources.sqlite")
    monkeypatch.setattr(
        tinyfish,
        "search_papers",
        lambda *a, **kw: [paper(1, abstract="An original abstract")],
    )
    monkeypatch.setattr(
        tinyfish, "fetch_papers", lambda key, papers, urls, check, **kwargs: (papers, 0)
    )
    r = reader()
    r.accept_search(r.search("query"))
    r.coverage_notice(require_online=True)
    online_history.save(r, store, "conversation1", "task1")
    resumed = reader()
    online_history.restore(resumed, store, "conversation1", "task1")
    assert resumed.coverage() == r.coverage()
    assert resumed.coverage_notice(require_online=True) == ""
    monkeypatch.setattr(
        tinyfish,
        "search_papers",
        lambda *a, **kw: pytest.fail("duplicate search sent upstream"),
    )
    assert resumed.search(" QUERY ")["candidates"] == []
    later = reader()
    online_history.restore(later, store, "conversation1", "task2")
    assert (
        later.coverage()["new_candidates"]
        == later.coverage()["original_abstracts_read"]
        == 0
    )
    later.papers["〔网1〕"]["title"] = "Later metadata"
    online_history.save(later, store, "conversation1", "task2")
    assert (
        online_history.persisted_papers(store, "conversation1", "task1")[0]["title"]
        == "Study 1"
    )
    assert online_history.persisted_papers(store, "other-conversation", "task1") == []
    older = reader()
    online_history.restore(older, store, "conversation1", "task1")
    assert (
        older.papers["〔网1〕"]["title"] == "Study 1"
        and older.coverage() == r.coverage()
    )


def test_transient_fetch_failure_is_retryable_not_marked_read(monkeypatch):
    r = reader([paper(1)])
    r.catalogue()
    attempts = []

    def fetch(key, papers, urls, check, **kwargs):
        attempts.append(1)
        if len(attempts) == 1:
            raise tinyfish.TinyFishSearchError("temporary connection failure")
        return [
            papers[0]
            | {
                "fetch_checked": True,
                "sections": [{"title": "Conclusion", "text": "Actual evidence."}],
            }
        ], 1

    monkeypatch.setattr(tinyfish, "fetch_papers", fetch)
    assert "passage" not in r.read("〔网1〕")
    assert not r.papers["〔网1〕"].get("fetch_checked")
    result = r.read("〔网1〕")
    assert result["passage"]["text"] == "Actual evidence."
    assert r.coverage()["body_papers_read"] == 0
    r.accept(result)
    assert r.coverage()["body_papers_read"] == 1


def test_latest_legacy_snapshot_is_preserved_before_next_task_overwrites(tmp_path):
    store = Store(tmp_path / "legacy.sqlite")
    with store.connect() as db:
        db.execute(
            "CREATE TABLE conversation_online_sources(conversation_id TEXT PRIMARY KEY, task_id TEXT, payload TEXT)"
        )
        db.execute(
            "INSERT INTO conversation_online_sources VALUES(?,?,?)",
            (
                "conversation1",
                "legacy-task",
                json.dumps({"papers": {"〔网1〕": paper(1)}}),
            ),
        )
    assert online_history.persisted_papers(store, "conversation1", "legacy-task") == [
        paper(1)
    ]
    # Rendering performs no migrations or writes.
    with store.connect() as db:
        assert not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='task_online_sources'"
        ).fetchone()
    next_turn = reader([paper(2)])
    online_history.save(next_turn, store, "conversation1", "next-task")
    assert online_history.persisted_papers(store, "conversation1", "legacy-task") == [
        paper(1)
    ]
    assert (
        online_history.persisted_papers(store, "conversation1", "older-missing-task")
        == []
    )


def test_online_calls_remain_in_shared_task_budget_after_reader_limits_removed(
    tmp_path,
):
    from test_research import config
    from thesis_research.safety import TaskSafety, SafetyStop
    from thesis_research.store import ResearchStore

    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    task = store.create_task("online review", "AGENT", "test", cfg.agent_model)
    safety = TaskSafety(cfg, store, task)
    safety.before_tool(tinyfish.ONLINE_SEARCH_TOOL)
    safety.before_tool(tinyfish.ONLINE_READ_TOOL)
    assert safety.state()["retrieval_calls"] == 2
    safety.update(retrieval_calls=min(200, cfg.retrieval_call_limit))
    with pytest.raises(SafetyStop, match="retrieval_limit"):
        safety.before_tool(tinyfish.ONLINE_SEARCH_TOOL)


def test_bounded_fetch_marks_incomplete_source_without_pretending_end_is_conclusion(
    monkeypatch,
):
    monkeypatch.setattr(tinyfish, "MAX_SOURCE_CHARS", 220)
    extracted = tinyfish._read_record(
        {
            "text": "1 Introduction\n"
            + "A detailed argument. " * 30
            + "\n2 Conclusion\nActual final findings are here."
        }
    )
    assert extracted["body_truncated"]
    r = reader([paper(1, fetch_checked=True, **extracted)])
    assert "body_truncated" in r.catalogue()
    assert "passage" not in r.read("〔网1〕")
    page = r.read("〔网1〕", section=1)
    assert page["body_truncated"] is True
    assert page["passage"]["kind"] == "正文"
    assert "Actual final findings" not in page["passage"]["text"]


def test_only_online_batches_receive_current_counts_without_early_receipts(
    tmp_path, monkeypatch
):
    from langchain_core.messages import AIMessage
    from test_research import config, FakeRAG
    from thesis_research.agent import ResearchAgent
    from thesis_research.store import ResearchStore

    cfg = config(tmp_path)
    store = ResearchStore(cfg.sqlite_path)
    monkeypatch.setattr(tinyfish, "search_papers", lambda *a, **kw: [paper(1)])
    monkeypatch.setattr(
        tinyfish,
        "fetch_papers",
        lambda key, papers, urls, check, **kwargs: (
            [p | {"fetch_checked": True} for p in papers],
            len(papers),
        ),
    )
    online = reader()

    class Model:
        calls = 0

        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            self.calls += 1
            if self.calls == 1:
                return AIMessage(
                    content="",
                    tool_calls=[
                        dict(
                            name="search_online_papers",
                            id="s",
                            args={"query": "rhetoric"},
                        )
                    ],
                )
            latest = max(i for i, m in enumerate(messages) if m.type == "tool")
            notices = [
                str(m.content)
                for m in messages[latest + 1 :]
                if "在线材料进度" in str(m.content)
            ]
            assert (
                notices
                and "候选 1 篇" in notices[-1]
                and "结论或正文 0 篇" in notices[-1]
            )
            assert online.coverage()["body_papers_read"] == 0
            if self.calls == 2:
                assert online.coverage()["candidates_delivered"] == 0
                return AIMessage(
                    content="",
                    tool_calls=[
                        dict(
                            name="read_online_paper", id="r", args={"source": "〔网1〕"}
                        )
                    ],
                )
            assert "未取得可按段阅读" in messages[latest].content
            return AIMessage(
                content="RESEARCH_COMPLETE: 目前只有题录与检索片段，无法据此概括该文完整论证。"
            )

    model = Model()
    agent = ResearchAgent(cfg, FakeRAG(), store, model=model)
    task = store.create_task("联网文献综述", "AGENT", "test", cfg.agent_model)
    result = agent.run(task, "联网文献综述", online_reader=online)
    assert model.calls == 3 and result["result"] and result["status"] == "completed"
    assert online.coverage()["candidates_delivered"] == 1 and not online.task_reads


def test_projection_covers_initial_catalogue_and_failed_request_can_retry():
    r = reader([paper(1, abstract="The original author abstract", fetch_checked=True)])
    r.catalogue()
    notice = r.coverage_notice(require_online=True, remember=False)
    assert "候选 1 篇" in notice and "原始摘要 1 篇" in notice
    assert r.last_coverage_notice is None and not r.task_reads
    assert r.coverage_notice(require_online=True, remember=False) == notice
    r.accept_catalogue()
    r.coverage_notice(require_online=True)
    assert r.coverage_notice(require_online=True, remember=False) == ""


def test_publisher_metadata_and_numbered_references_are_not_article_body():
    text = (
        "# Study\n\n## Abstract\n\nThe abstract explains the study and its findings.\n\n"
        "## References (2)\n1. A. Author. A useful book. Google Scholar\n"
        "2. Another Author. Another book. Google Scholar\n"
        "## Author information\n1. Department of Communication, Ohio, USA\n"
        "## Rights and permissions\nCopyright information"
    )
    result = tinyfish._read_record({"text": text})
    assert result["abstract"] == "The abstract explains the study and its findings."
    assert not result.get("sections")


@pytest.mark.parametrize(
    "text",
    [
        "An argument about rhetorical evidence explains how examples support this interpretation. "
        "The second sentence compares alternative explanations and identifies their assumptions. "
        * 4,
        "作者通过材料对比解释不同理论的适用范围，并对多个案例的具体论证展开分析。"
        "本段进一步核对研究结论的依据，说明这些材料如何支持所讨论的问题。" * 8,
    ],
)
def test_unsectioned_original_prose_remains_selectable_but_is_not_a_conclusion(text):
    extracted = tinyfish._read_record({"text": "# Study\n\n" + text + "\n\n" + text})
    assert extracted["body_structure"] == "unsectioned_prose"
    r = reader([paper(1, fetch_checked=True, **extracted)])
    r.catalogue()
    overview = r.read("〔网1〕")
    assert "passage" not in overview and overview["sections"][0]["section"] == 1
    page = r.read("〔网1〕", section=1)
    assert page["passage"]["kind"] == "正文" and text[:50] in page["passage"]["text"]


def test_legacy_metadata_cache_is_cleaned_without_rewriting_historical_snapshot(
    tmp_path,
):
    store = Store(tmp_path / "cache.sqlite")
    old = paper(
        1,
        fetch_checked=True,
        ending_read=True,
        sections=[
            {
                "title": "1. University of Warwick, UK",
                "text": "1. University of Warwick, UK Author ## Copyright information Copyright 1994",
            },
            {
                "title": "1. A. Author",
                "text": "1. A. Author. Some book. Google Scholar",
            },
            {
                "title": "2. Another reference",
                "text": "2. Another reference. Google Scholar Download references Authors",
            },
        ],
    )
    r = reader([old])
    online_history.save(r, store, "conversation", "old-task")
    later = reader()
    online_history.restore(later, store, "conversation", "new-task")
    assert not later.papers["〔网1〕"]["sections"] and not later.papers["〔网1〕"].get(
        "ending_read"
    )
    assert "passage" not in later.read("〔网1〕")
    assert (
        online_history.persisted_papers(store, "conversation", "old-task")[0][
            "ending_read"
        ]
        is True
    )


def test_cache_cleanup_keeps_real_conclusion_and_invalidates_old_page_positions():
    good = "The author compares two alternatives and concludes the first explains the observation."
    p = paper(
        1,
        fetch_checked=True,
        sections=[
            {"title": "Author information", "text": "Author information Some author"},
            {"title": "Methods", "text": "Actual methods"},
            {
                "title": "Conclusion",
                "text": good
                + " ## Author information Department of English, University X View author publications",
            },
        ],
    )
    r = reader([p])
    r.catalogue()
    r.delivered = {("〔网1〕", 1)}
    page = r.read("〔网1〕", section=2)
    assert page["passage"]["text"] == good and page["passage"]["kind"] == "结论"


def test_fetch_diagnostics_distinguish_missing_text_and_identity_mismatch(monkeypatch):
    papers = [paper(1), paper(2), paper(3)]
    monkeypatch.setattr(
        tinyfish,
        "_request_json",
        lambda *a, **kw: {
            "results": [
                {"url": papers[0]["url"], "status_code": 403},
                {"url": papers[1]["url"], "text": "A different paper title and page"},
                {
                    "url": papers[2]["url"],
                    "title": "Study 3",
                    "text": "Study 3\n## Abstract\nAn original abstract is available here.",
                },
            ]
        },
    )
    fetched, _ = tinyfish.fetch_papers("synthetic", papers, [], lambda: None)
    assert [p["fetch_diagnostics"][0]["reason"] for p in fetched] == [
        "no_text_returned",
        "paper_identity_not_confirmed",
        "original_abstract_only",
    ]
    assert fetched[0]["fetch_diagnostics"][0]["http_status"] == 403


@pytest.mark.parametrize(
    "heading", ["Abstract reasoning in rhetoric", "References to earlier experiments"]
)
def test_article_titles_that_mention_metadata_words_are_preserved(heading):
    p = paper(
        1,
        sections=[
            {
                "title": heading,
                "text": "The study analyzes this relationship with two examples.",
            }
        ],
    )
    tinyfish.sanitize_cached_paper(p)
    assert p["sections"][0]["title"] == heading
    nested = paper(
        2,
        sections=[
            {
                "title": "Discussion",
                "text": "An initial argument. ## "
                + heading
                + " These are substantive findings.",
            }
        ],
    )
    tinyfish.sanitize_cached_paper(nested)
    assert "substantive findings" in nested["sections"][0]["text"]


def test_legacy_flattened_pdf_bibliography_keeps_body_and_removes_later_false_pages():
    body = (
        "12. yüzyılda yaşamış bir İngiliz filozofu olan Salisburyli John üzerine araştırma. "
        "John’un eğitim düşünceleri sonraki araştırmacılar üzerinde etki yaratmıştır. "
    ) * 8
    references = (
        "92 ETÜSBED- Sayı 16- DOI: 10.29157/etusbed.1264783 Kaynaklar "
        "Benedict XVI. (2011). Great Christian Thinkers: From the Early Church Through the Middle Ages. "
        "Washington: Catholic University Press. "
        "Uslu, A. (2021). Siyasal Düşüncelerin Toplumsal Tarihi-1. İstanbul: Yordam Kitap. "
        "Zinn, G. A. (2006). John of Salisbury. New York: Routledge, 380. "
        "Hakem Değerlendirmesi: Dış bağımsız. Conflict of Interest: None. "
    )
    p = paper(
        1,
        fetch_checked=True,
        ending_read=True,
        sections=[
            {
                "title": "12. yüzyılda yaşamış bir İngiliz filozofu",
                "text": body + references * 5,
            }
        ],
    )
    r = reader([p])
    r.catalogue()
    # Model old saved cursor/page state so cleanup must invalidate offsets.
    r.pages = {
        "〔网1〕": [
            {
                "section": 1,
                "heading": p["sections"][0]["title"],
                "text": "old false tail",
            }
        ]
    }
    r.issued = {"old-tail": ("〔网1〕", 0)}
    r.delivered = {("〔网1〕", 0)}
    result = r.read("〔网1〕", section=1)
    assert body.strip() in result["passage"]["text"]
    assert not any(
        word in result["passage"]["text"]
        for word in ["Kaynaklar", "Benedict", "Conflict of Interest"]
    )
    assert result["next_cursor"] is None and "old-tail" not in r.issued
    assert not p.get("ending_read")


@pytest.mark.parametrize(
    "text",
    [
        "Discussion References to earlier experiments are compared in Smith (2000). The analysis continues with Jones (2001).",
        "Discussion Kaynaklar sözcüğü burada araştırmanın malzemelerini anlatır. Smith (2000). Jones (2001).",
        "讨论 参考文献这个概念也是本文研究的对象，不能因此切断正文。随后还有作者的具体分析。",
        "Discussion ## References to earlier experiments These are real academic arguments. Smith (2000). Jones (2001).",
    ],
)
def test_flattened_bibliography_word_in_academic_prose_is_not_a_boundary(text):
    p = paper(1, sections=[{"title": "Discussion", "text": text}])
    tinyfish.sanitize_cached_paper(p)
    assert p["sections"][0]["text"] == text
