import re
from thesis_research.citation_presentation import present
from thesis_research.workspace import markdown
from test_document_citations import A, A2, B


def render(text, refs, papers=()):
    return present(text, refs, papers, renderer=markdown.render, style="author_year")


def test_author_year_parentheses_and_locators_remain_clickable():
    refs = [
        dict(
            chunk_id=A, title="第一篇", authors=["张三", "李四"], year="2020", pages=[3]
        ),
        dict(
            chunk_id=A2,
            title="第一篇",
            authors=["张三", "李四"],
            year="2020",
            pages=[9],
        ),
    ]
    raw = f"综合结论〔{A}〕。精确引语（〔{A2}〕，第9页）。\nSOURCES: {A}, {A2}"
    shown = render(raw, refs)
    assert shown.text.startswith(
        "综合结论（张三、李四，2020）。精确引语（张三、李四，2020，第9页）。"
    )
    assert not re.search(r"\[\d+\]", shown.text)
    assert len(shown.citations) == 1 and shown.citations[0]["pages"] == [3, 9]
    assert f'data-citation-chunk="{A2}"' in shown.html
    assert 'href="#zra-cite-1"' in shown.html
    assert not shown.numeric


def test_author_year_doi_merge_enriches_early_sparse_metadata_and_disambiguates():
    refs = [
        dict(
            chunk_id=A,
            title="Alpha",
            authors=[{"firstName": "John", "lastName": "Smith"}],
            year="2024",
            doi="10.1234/a",
        ),
        dict(chunk_id=B, title="Beta", authors=["J Smith"], year="2024"),
    ]
    papers = [
        dict(
            source="〔网1〕",
            title="Alpha",
            url="https://example.org/a",
            doi="10.1234/a",
        )
    ]
    result = render(f"共识〔网1〕；讨论{A}；另一解释{B}。", refs, papers)
    assert (
        "共识（Smith，2024a）；讨论（Smith，2024a）；另一解释（Smith，2024b）"
        in result.text
    )
    assert len(result.citations) == 2 and result.chunk_numbers == {A: 1, B: 2}


def test_missing_metadata_never_invents_author_or_date():
    result = render(f"主张{A}。", [dict(chunk_id=A, title="已知题名")])
    assert result.text.startswith("主张（《已知题名》）。")
    assert result.citations[0]["metadata_note"] == "尚未核实作者、出版年份"
    assert result.citations[0]["metadata_missing"] == ["authors", "year"]
    assert not result.unresolved  # Missing metadata is distinct from missing evidence.


def test_bare_multi_citation_parenthesis_not_nested_and_unknown_stays_visible():
    result = render(
        f"判断（{A}；{B}）。未知〔网99〕。",
        [
            dict(chunk_id=A, authors=["王甲"], year=2020),
            dict(chunk_id=B, authors=["王乙"], year=2021),
        ],
    )
    assert result.text.startswith(
        "判断（王甲，2020；王乙，2021）。未知〔来源待核对〕。"
    )
    assert result.unresolved


def test_author_markup_cannot_inject_html():
    result = render(
        f"主张{A}",
        [
            dict(
                chunk_id=A,
                title="Title",
                authors=[{"name": "<script>x</script>"}],
                year="2024",
            )
        ],
    )
    assert "<script>" not in result.html
    assert result.html.count('href="#zra-cite-1"') == 1


def test_model_written_author_year_and_locator_do_not_duplicate_citation():
    result = render(
        f"论点（林沐，2021，{A}）。引语（林沐，2021，{A}，第3页）。",
        [dict(chunk_id=A, title="Title", authors=["林沐"], year=2021)],
    )
    assert result.text.startswith("论点（林沐，2021）。引语（林沐，2021，第3页）。")
    assert result.html.count('href="#zra-cite-1"') == 2


def test_full_names_and_particles_are_not_guessed_away():
    result = render(
        f"主张{A}",
        [dict(chunk_id=A, title="Title", authors=["van Els", "Sabbatini"], year=2020)],
    )
    assert "van Els & Sabbatini，2020" in result.text


def test_adjacent_chunks_of_same_work_merge_but_all_locators_survive():
    refs = [
        dict(chunk_id=cid, title="论文", authors=["张三"], year=2018, pages=[n])
        for n, cid in enumerate([A, A2], 1)
    ]
    for raw in [
        f"结论〔{A}〕〔{A2}〕。",
        f"结论（{A}）（{A2}）。",
        f"结论（{A}；{A2}）。",
    ]:
        result = render(raw, refs)
        assert result.text.startswith("结论（张三，2018）。")
        assert result.citations[0]["chunk_ids"] == [A, A2]
        assert result.citations[0]["pages"] == [1, 2]
        assert result.chunk_numbers == {A: 1, A2: 1}
        assert result.html.count('href="#zra-cite-1"') == 1


def test_page_locators_and_separate_claims_are_not_merged():
    refs = [
        dict(chunk_id=cid, title="论文", authors=["张三"], year=2018) for cid in [A, A2]
    ]
    raw = f"论点（{A}，第2页）；（{A2}，第9页）。再说{A}。\n\n{A2}"
    result = render(raw, refs)
    assert result.html.count('href="#zra-cite-1"') == 4
    assert "第2页" in result.text and "第9页" in result.text
    assert f'data-citation-chunk="{A2}"' in result.html


def test_grouped_short_chunk_numbers_keep_all_verified_pages_without_leaking_ids():
    refs = [
        dict(chunk_id=cid, title="论文", authors=["张三"], year=2018, pages=[page])
        for cid, page in [(A, 6), (A2, 7)]
    ]
    raw = "判断（第6–7页，chunk_0001、0002）。\nSOURCES: " + A + ", " + A2
    shown = present(
        raw,
        refs,
        renderer=markdown.render,
        style="author_year",
        append_bibliography=False,
    )
    assert shown.text == "判断（第6–7页，张三，2018）。"
    assert shown.citations[0]["chunk_ids"] == [A, A2]
    assert shown.citations[0]["pages"] == [6, 7]
    assert shown.chunk_numbers == {A: 1, A2: 1}
    assert "0002" in raw  # The stored response is not rewritten.


def test_grouped_shorthand_uses_anchor_document_and_never_guesses_missing_ids():
    from thesis_research.citation_presentation import _expand_grouped_locators

    other_second = B.rsplit("_", 1)[0] + "_0002"
    refs = [dict(chunk_id=cid) for cid in [A, A2, B, other_second]]
    assert _expand_grouped_locators(f"{A}、0002", refs) == f"{A}、{A2}"
    assert _expand_grouped_locators("chunk_0001、0002", refs) == "chunk_0001、0002"
    assert _expand_grouped_locators(f"{A}、0099", refs) == f"{A}、0099"
    assert (
        _expand_grouped_locators(f"{A}，2024 年；另见编号 0002。", refs)
        == f"{A}，2024 年；另见编号 0002。"
    )


def test_distinct_publications_with_same_author_year_not_merged():
    result = render(
        f"结论〔{A}〕〔{B}〕",
        [
            dict(chunk_id=cid, title=title, authors=["张三"], year=2018)
            for cid, title in [(A, "甲"), (B, "乙")]
        ],
    )
    assert len(result.citations) == 2 and result.html.count('href="#zra-cite-') == 2


def test_filename_packaging_never_enters_citation_or_bibliography():
    result = render(
        f"结论{A}",
        [
            dict(
                chunk_id=A,
                itemType="attachment",
                title="语言研究 (张三编, 张三, author) (z-library.sk, 1lib.sk, z-lib.sk)",
            )
        ],
    )
    assert "语言研究" in result.text and "（《语言研究》）" in result.text
    assert not any(s in result.text for s in ["author", "z-lib", "1lib", "张三编"])
