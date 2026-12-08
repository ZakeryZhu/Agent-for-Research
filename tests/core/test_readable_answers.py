from thesis_research.answer_style import readable_body
from thesis_research.citation_presentation import present
from thesis_research.workspace import markdown, streaming_body, public_body

DOC = "doc_fb2d1a4245a11d89"
A = DOC + "_chunk_0002"
B = DOC + "_chunk_0004"
REFS = [
    {
        "chunk_id": c,
        "title": "DFedKG",
        "authors": ["Zhao"],
        "year": "2025",
        "pages": [i],
    }
    for i, c in enumerate([A, B], 2)
]


def test_internal_document_metadata_hidden_but_citations_and_claims_preserved():
    raw = f"依据 PDF（{DOC}，14 页全篇可读）。方法有两个限制〔{A}〕。"
    result = present(
        raw,
        REFS,
        renderer=markdown.render,
        style="author_year",
        append_bibliography=False,
    )
    assert DOC not in result.text and "全篇可读" not in result.text
    assert "方法有两个限制" in result.text and "Zhao，2025" in result.text
    assert (
        result.citations[0]["chunk_ids"] == [A]
        and 'data-citation-chunk="' + A + '"' in result.html
    )
    assert DOC not in public_body(raw, REFS) and DOC not in streaming_body(raw)
    assert DOC in raw


def test_grouped_machine_citations_have_no_duplicate_outer_brackets():
    raw = f"主要结论〔{A}; {B}〕。〔研究局限〕仍保留。"
    result = present(
        raw,
        REFS,
        renderer=markdown.render,
        style="author_year",
        append_bibliography=False,
    )
    assert result.text.startswith("主要结论（Zhao，2025）。")
    assert result.citations[0]["chunk_ids"] == [A, B]
    assert "〔研究局限〕仍保留。" in result.text


def test_display_never_deletes_substantive_disagreement_or_requested_bibliography():
    raw = "数据不一致，因此不能确定增幅。\n\n参考文献\nZhao (2025). DFedKG. DOI: 10.1007/example."
    assert readable_body(raw) == raw
