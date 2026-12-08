import copy

from thesis_research.citation_presentation import present
from thesis_research.workspace import markdown

A = "doc_0123456789abcdef_chunk_0001"
B = "doc_abcdef0123456789_chunk_0001"
C = "doc_1111111111111111_chunk_0001"


def ref(cid=A, author="林青", year=2018, **extra):
    return dict(
        chunk_id=cid,
        title="研究论文",
        authors=[author],
        year=year,
        bibliography_verified_fields=["authors", "year"],
        **extra,
    )


def render(text, refs):
    return present(
        text,
        refs,
        renderer=markdown.render,
        style="author_year",
        append_bibliography=False,
    )


def test_verified_cross_record_identity_unifies_labels_and_keeps_receipts():
    refs = [
        ref(A, bibliography_identity="body:shared", pages=[2]),
        ref(B, bibliography_identity="body:shared", pages=[3]),
    ]
    old = copy.deepcopy(refs)
    result = render(f"判断〔{A}〕〔{B}〕。", refs)
    assert result.text == "判断（林青，2018）。"
    assert result.citations[0]["chunk_ids"] == [A, B]
    assert result.citations[0]["pages"] == [2, 3]
    assert refs == old


def test_missing_metadata_is_not_fabricated_into_title_year_citation():
    result = render(f"分析〔{A}〕。", [dict(chunk_id=A, title="真实题名")])
    assert result.text == "分析（《真实题名》）。"
    assert "年份不详" not in result.text and "书目信息待核" not in result.text
    assert result.citations[0]["metadata_note"] == "尚未核实作者、出版年份"
    assert result.citations[0]["title"] == "真实题名"
    assert result.citations[0]["metadata_missing"] == ["authors", "year"]
    assert 'href="#zra-cite-1"' in result.html


def test_verified_year_reconciles_narrative_and_parenthetical_citations():
    raw = f"林青（2017）讨论传播史〔{A}〕。另一论点（林青，2017，〔{A}〕）。"
    result = render(raw, [ref()])
    assert (
        result.text == "林青（2018）讨论传播史（林青，2018）。另一论点（林青，2018）。"
    )
    assert result.citations[0]["citation_adjustments"] == [
        dict(author="林青", from_year="2017", to_year="2018")
    ]


def test_ordinary_dates_and_unlinked_author_dates_stay_unchanged():
    raw = (
        f"林青（2018）讨论1912年与1949年的变化〔{A}〕。林青（2017）的其他研究尚待阅读。"
    )
    result = render(raw, [ref()])
    assert "1912年与1949年" in result.text and "林青（2017）的其他研究" in result.text
    assert not result.citations[0]["citation_adjustments"]


def test_unverified_or_conflicting_year_does_not_rewrite_narrative():
    for extra in [
        dict(bibliography_verified_fields=[]),
        dict(bibliography_conflicts={"year": ["2018", "2019"]}),
    ]:
        row = ref()
        row.update(extra)
        result = render(f"林青（2017）讨论〔{A}〕。", [row])
        assert result.text.startswith("林青（2017）")
        assert (
            result.citations[0]["citation_warnings"][0]["reason"]
            == "unverified_author_date"
        )


def test_same_author_multiple_works_do_not_guess_which_year_was_intended():
    result = render(
        f"林青（2017）提出两个方面〔{A}〕〔{B}〕。", [ref(), ref(B, year=2019)]
    )
    assert result.text.startswith("林青（2017）")
    assert all(e["citation_warnings"] for e in result.citations)


def test_two_explicit_attributions_in_one_sentence_resolve_separately():
    result = render(
        f"林青（2017）提出甲〔{A}〕；林青（2020）提出乙〔{B}〕。",
        [ref(), ref(B, year=2019)],
    )
    assert "林青（2018）提出甲" in result.text and "林青（2019）提出乙" in result.text


def test_english_surname_matches_person_while_labels_stay_stable_across_followups():
    result = render(
        f"Johnson (2020) describes this〔{A}〕。",
        [ref(author="Peter Alan Johnson", year=2021)],
    )
    assert result.text == "Johnson (2021) describes this（Peter Alan Johnson，2021）。"
    followup = render(
        f"Another finding〔{A}〕。", [ref(author="Peter Alan Johnson", year=2021)]
    )
    assert result.citations[0]["label"] == followup.citations[0]["label"]
    other = render(
        f"Organization (2020) describes this〔{A}〕。",
        [ref(author="World Health Organization", year=2021)],
    )
    assert other.text.startswith("Organization (2020)")
    assert "（World Health Organization，2021）" in other.text


def test_multiauthor_citation_is_not_reduced_to_one_author():
    row = ref()
    row["authors"] = ["林青", "王宁"]
    result = render(f"林青（2018）与王宁合著〔{A}〕。", [row])
    assert "（林青、王宁，2018）" in result.text


def test_unknown_followup_does_not_borrow_previous_paper_metadata():
    first = render(f"林青（2017）指出〔{A}〕。", [ref()])
    second = render(f"另一论文的结论〔{B}〕。", [dict(chunk_id=B, title="另一论文")])
    third = render(f"回到林青（2017）的讨论〔{A}〕。", [ref()])
    assert first.text.startswith("林青（2018）")
    assert second.text == "另一论文的结论（《另一论文》）。"
    assert third.text.startswith("回到林青（2018）")


def test_list_conflicts_cannot_restore_stale_reference_year():
    row = ref(bibliography_conflicts=["year"])
    result = render(f"林青（2017）讨论〔{A}〕。", [row])
    assert result.text == "林青（2017）讨论（林青）。"
    assert result.citations[0]["year"] == ""
    assert result.citations[0]["metadata_missing"] == ["year"]


def test_known_authors_are_not_discarded_when_only_year_is_missing():
    result = render(
        f"甲〔{A}〕，乙〔{B}〕。", [ref(year=""), ref(B, author="王海", year="")]
    )
    assert result.text == "甲（林青），乙（王海）。"
    assert all(c["metadata_missing"] == ["year"] for c in result.citations)
    assert "尚未核实出版年份" in result.html


def test_nested_unresolved_marker_unwraps_without_inventing_sources_or_touching_prose():
    text = "主张〔〔来源待核对〕〕；另一主张【〔〔在线来源待核〕〕】；第三处〔[未核实 Chunk ID]〕。术语〔〔双重结构〕〕保留。"
    result = render(text, [])
    assert (
        result.text
        == "主张〔来源待核对〕；另一主张〔来源待核对〕；第三处〔来源待核对〕。术语〔〔双重结构〕〕保留。"
    )
    assert result.unresolved and not result.citations and not result.chunk_numbers
