import copy
import pytest
from test_bibliography_extraction import Registry, page
from thesis_research.bibliography import extract_frontmatter
from thesis_research.publication_parts import issue_articles
from thesis_research.citation_presentation import present
from thesis_research.workspace import markdown
from zotero_research.bibliography import BibliographyResolver


def test_opaque_filename_uses_repository_record_not_download_or_submission_year():
    pages = [
        page(
            "Example University\nDOCTORAL THESIS\n比较文学与跨文化传播研究\n林青\nDate of Award:\n2024\nDownload date: 17 Nov 2026"
        ),
        page("比较文学与跨文化传播研究\n博士学位论文\n作者：林青\n2023年11月", 2),
    ]
    out = extract_frontmatter(pages, "A999ZX-123456.pdf")
    assert out["fields"] == dict(
        title="比较文学与跨文化传播研究", authors=["林青"], year="2024"
    )
    assert out["evidence"]["year"][0]["kind"] == "repository_award_year"
    assert (
        extract_frontmatter(
            [page("论文引用示例：2024年，林青。\nDownload date: 2026")], "A999ZX.pdf"
        )["fields"]
        == {}
    )


def test_citation_cover_requires_title_on_actual_body_page():
    cover = page(
        "To cite this article:\nLee, Alice. “A Review of Translated Literature.” Journal of Language 12 (December 2019): 51-53."
    )
    body = page(
        "51\nA Review of Translated Literature\nALICE LEE\nExample University\nA book published in 1953.",
        2,
    )
    out = extract_frontmatter([cover, body], "Journal issue 12.pdf")
    assert out["fields"]["authors"] == ["Alice Lee"] and out["fields"]["year"] == "2019"
    assert not extract_frontmatter(
        [cover, page("An entirely different article", 2)], "issue.pdf"
    )["fields"]


def issue():
    return [
        page(
            "Journal of Languages\nContents\n001 First Study of Translation\nAlice Lee\n011 Second Study of Translation\nBob Smith\n021 Third Study of Translation\nunknown byline\n031 End Matter\nNo. 9, June 2022"
        ),
        page(
            "First Study of Translation\nAlice Lee\nExample University\nAbstract\nText\n1",
            4,
        ),
        page(
            "Second Study of Translation\nBob Smith\nExample University\nAbstract\nText\x0211",
            14,
        ),
        page("Third Study of Translation\nAN UNPARSED BYLINE\nText\n21", 24),
    ]


def test_issue_bounds_do_not_extend_into_unrecognized_next_article():
    parts = issue_articles(issue())
    assert [(p["physical_start"], p["physical_end"]) for p in parts] == [
        (4, 13),
        (14, 23),
    ]
    assert [p["authors"] for p in parts] == [["Alice Lee"], ["Bob Smith"]]
    assert (
        issue_articles(
            [page("Contents\n001 A Brief Study\nAlice Lee\n1953年提出某理论")]
        )
        == []
    )


def test_two_articles_in_same_pdf_remain_separate_citations_and_cross_boundary_unknown(
    tmp_path,
):
    reg = Registry(tmp_path / "sources.sqlite3")
    resolver = BibliographyResolver(reg)
    source = dict(
        document_id="doc_aaaaaaaaaaaaaaaa",
        sha256="a" * 64,
        parser_version="p",
        metadata=dict(title="journal-9.pdf", itemType="attachment"),
    )
    with reg.connect() as db:
        for p in issue():
            db.execute(
                "INSERT INTO pdf_pages VALUES(?,?,?,?,?,?)",
                ("a" * 64, "p", p["page"], "native", p["text"], ""),
            )
    refs = [
        dict(chunk_id="doc_aaaaaaaaaaaaaaaa_chunk_" + str(i).zfill(4), pages=ps)
        for i, ps in enumerate(([5], [16], [23, 24], [25]))
    ]
    resolved = resolver.resolve_citations([source], refs)
    assert resolved[refs[0]["chunk_id"]]["authors"] == ["Alice Lee"]
    assert resolved[refs[1]["chunk_id"]]["authors"] == ["Bob Smith"]
    assert not resolved[refs[2]["chunk_id"]].get("authors") and not resolved[
        refs[3]["chunk_id"]
    ].get("authors")
    enriched = [r | resolved[r["chunk_id"]] for r in refs[:2]]
    out = present(
        "讨论" + "".join("〔" + r["chunk_id"] + "〕" for r in refs[:2]),
        enriched,
        renderer=markdown.render,
        style="author_year",
        append_bibliography=False,
    )
    assert (
        len(out.citations) == 2
        and "Alice Lee，2022" in out.text
        and "Bob Smith，2022" in out.text
    )


def test_verified_catalogue_persists_and_does_not_leak_to_other_file(tmp_path):
    reg = Registry(tmp_path / "sources.sqlite3")
    resolver = BibliographyResolver(reg)
    source = dict(
        document_id="a",
        sha256="a" * 64,
        parser_version="p",
        metadata=dict(title="比较文学与跨文化传播研究", authors=["林青"]),
    )
    before = copy.deepcopy(source)
    args = dict(
        fields=dict(title=source["metadata"]["title"], year="2021"),
        url="https://university.example/paper",
        quote="比较文学与跨文化传播研究，林青，2021。",
        kind="institutional_record",
    )
    resolver.record_verified_metadata(source, **args)
    assert BibliographyResolver(reg).resolve_many([source])["a"]["year"] == "2021"
    assert not resolver.resolve(source | {"sha256": "b" * 64}).get("year")
    assert source == before
    for altered in [
        dict(fields=dict(title="完全不同的另一篇研究文献", year="2021")),
        dict(quote="事件发生于2021年"),
        dict(
            fields=dict(
                title=source["metadata"]["title"], year="2021", authors=["不在记录里"]
            )
        ),
    ]:
        with pytest.raises(ValueError):
            resolver.record_verified_metadata(source, **(args | altered))
    resolver.record_verified_metadata(
        source,
        **(
            args
            | dict(
                fields=dict(title=source["metadata"]["title"], year="2022"),
                quote="比较文学与跨文化传播研究，2022。",
            )
        ),
    )
    meta = BibliographyResolver(reg).resolve_many([source])["a"]
    assert not meta["year"] and "year" in meta["bibliography_conflicts"]


def test_chat_reload_and_followup_use_same_issue_article_as_task_detail(tmp_path):
    from types import SimpleNamespace
    from thesis_research.store import ResearchStore
    from thesis_research.workspace import ChatWorkspace

    reg = Registry(tmp_path / "sources.sqlite3")
    source = dict(
        document_id="doc_aaaaaaaaaaaaaaaa",
        sha256="a" * 64,
        parser_version="p",
        source_id="fixture-source",
        attachment_key="fixture",
        path=str(tmp_path / "issue.pdf"),
        metadata=dict(title="journal-9.pdf", itemType="attachment"),
    )
    with reg.connect() as db:
        for p in issue():
            db.execute(
                "INSERT INTO pdf_pages VALUES(?,?,?,?,?,?)",
                ("a" * 64, "p", p["page"], "native", p["text"], ""),
            )
    scope = dict(sources=[source], coverage={})
    reg.task_scope = lambda tid: scope
    chunks = {
        f"doc_aaaaaaaaaaaaaaaa_chunk_{i:04}": dict(
            chunk_id=f"doc_aaaaaaaaaaaaaaaa_chunk_{i:04}",
            document_id=source["document_id"],
            pages=[n],
            normalized_text="Article evidence",
        )
        for i, n in enumerate((5, 16), 1)
    }
    base = SimpleNamespace(
        config=SimpleNamespace(data_dir=tmp_path),
        metadata=SimpleNamespace(
            path=tmp_path / "corpus.sqlite3", get_chunk=chunks.get
        ),
        collection=None,
        embedding=None,
    )
    store = ResearchStore(tmp_path / "research.sqlite3")
    cid = store.create_conversation()
    for n in range(2):
        tid, mid, _ = store.prepare_chat_turn(
            cid,
            "写文献综述" if n == 0 else "继续说明同一篇研究",
            "offline-fixture",
            str(n),
            None,
        )
        ids = list(chunks)
        raw = (
            "RESEARCH_COMPLETE: 甲的主张〔"
            + ids[0]
            + "〕。乙的主张〔"
            + ids[1]
            + "〕。"
        )
        store.finish_chat_turn(
            tid, mid, "completed", "agent_finished", raw, raw, ids, raw
        )
        chat = ChatWorkspace(SimpleNamespace(store=store))
        chat.runtime = SimpleNamespace(
            registry=reg, bibliography=BibliographyResolver(reg), base_rag=lambda: base
        )
        row = next(
            m for m in store.conversation_messages(cid) if m["message_id"] == mid
        )
        detailed = chat._message(row, store.get_task(tid), list(chunks.values()))
        reloaded = next(m for m in chat.conversation(cid)["messages"] if m["id"] == mid)
        assert reloaded["text"] == detailed["text"]
        assert reloaded["citations"] == detailed["citations"]
        assert [c["authors"] for c in reloaded["citations"]] == [
            "Alice Lee",
            "Bob Smith",
        ]
        assert all(
            c["year"] == "2022" and not c["metadata_missing"]
            for c in reloaded["citations"]
        )
        assert (
            store.read_ids(tid) == []
        )  # Metadata lookup is never a body-delivery receipt.
        assert store.get_task(tid)["result"] == raw
