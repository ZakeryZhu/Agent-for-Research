from test_bibliography_extraction import Registry
from zotero_research.bibliography import BibliographyResolver


def source(doc, digest, title, **metadata):
    return dict(
        document_id=doc,
        sha256=digest,
        parser_version="p",
        metadata=dict(title=title, **metadata),
    )


def test_duplicate_repository_cover_and_followup_reuse(tmp_path):
    registry = Registry(tmp_path / "sources.sqlite3")
    resolver = BibliographyResolver(registry)
    first = (
        "Comparative Literary Study\n比较文学研究\n"
        + "论述文本用于研究方法与实践的比较。" * 100
    )
    second = "分析结果及研究数据的真实正文。" * 100
    with registry.connect() as db:
        for digest, pages in [
            ("a", [first, second]),
            ("b", ["Repository cover", first, second]),
        ]:
            for i, text in enumerate(pages, 1):
                db.execute(
                    "INSERT INTO pdf_pages VALUES(?,?,?,?,?,?)",
                    (digest, "p", i, "native", text, ""),
                )
    a = source("doc-a", "a", "比较文学研究")
    b = source(
        "doc-b", "b", "Comparative Literary Study", authors=["林沐"], year="2022"
    )
    result = resolver.resolve_many([a, b])
    assert (
        result["doc-a"]["bibliography_identity"]
        == result["doc-b"]["bibliography_identity"]
    )
    assert result["doc-a"]["authors"] == ["林沐"] and result["doc-a"]["year"] == "2022"
    follow = BibliographyResolver(registry).resolve_many([a])
    assert follow["doc-a"]["authors"] == ["林沐"] and follow["doc-a"]["year"] == "2022"
    assert not a["metadata"].get("year")  # Immutable original task snapshot.


def test_title_alone_does_not_merge_distinct_works(tmp_path):
    resolver = BibliographyResolver(Registry(tmp_path / "sources.sqlite3"))
    result = resolver.resolve_many(
        [
            source("a", "sha-a", "相同题名", authors=["甲"], year="2020"),
            source("b", "sha-b", "相同题名"),
        ]
    )
    assert result["a"]["bibliography_identity"] != result["b"]["bibliography_identity"]
    assert not result["b"].get("authors") and not result["b"].get("year")


def test_confirmed_identity_conflicting_dates_are_not_selected_by_order(tmp_path):
    resolver = BibliographyResolver(Registry(tmp_path / "sources.sqlite3"))
    result = resolver.resolve_many(
        [
            source("a", "same-file", "论文", authors=["甲"], year="2020"),
            source("b", "same-file", "论文", authors=["甲"], year="2021"),
        ]
    )
    assert all(
        not m["year"] and m["bibliography_conflicts"] == ["year"]
        for m in result.values()
    )
