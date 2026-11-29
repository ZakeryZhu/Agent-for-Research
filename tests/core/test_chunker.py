from __future__ import annotations

from rag_chunking.chunker import ParagraphFirstChunker
from rag_chunking.docling_parser import coalesce_continuations
from rag_chunking.models import ParsedElement


def element(index: int, text: str, **kwargs: object) -> ParsedElement:
    return ParsedElement(
        element_id=f"element_{index:05d}",
        element_index=index,
        element_type=str(kwargs.get("element_type", "text")),
        family=str(kwargs.get("family", "body")),
        text=text,
        page_start=kwargs.get("page_start", 1),
        page_end=kwargs.get("page_end", 1),
        pages=list(kwargs.get("pages", [1])),
        heading_path=list(kwargs.get("heading_path", ["测试章节"])),
    )


def run(items: list[ParsedElement], limit: int = 500):
    chunker = ParagraphFirstChunker(max_tokens=limit)
    chunks = chunker.chunk(
        items,
        document_id="doc_test",
        document_name="test.pdf",
        source_path="C:/test.pdf",
        source_sha256="a" * 64,
    )
    return chunker, chunks


def test_short_paragraphs_merge_without_loss() -> None:
    items = [element(0, "第一段很短。"), element(1, "第二段也很短。")]
    chunker, chunks = run(items)
    assert len(chunks) == 1
    assert chunks[0].content == "第一段很短。\n\n第二段也很短。"
    assert chunker.validate_integrity(items, chunks)["passed"] is True


def test_long_paragraph_splits_only_at_sentence_boundaries() -> None:
    sentences = [f"这是第{i}个完整句子，用于验证段落切分规则。" for i in range(1, 81)]
    text = "".join(sentences)
    item = element(0, text)
    chunker, chunks = run([item], limit=120)
    assert len(chunks) > 1
    assert all(chunk.content.endswith("。") for chunk in chunks)
    assert all(chunk.token_count <= 120 for chunk in chunks)
    assert chunker.validate_integrity([item], chunks)["passed"] is True


def test_bilingual_abbreviations_are_not_naively_split() -> None:
    text = (
        "Dr. Smith compared Fig. 1 with prior work by Wang et al. in 2024. "
        "结果为3.14，并未在小数点处分句；第二个结论成立。"
    )
    chunker, chunks = run([element(0, text)], limit=35)
    assert chunker.validate_integrity([element(0, text)], chunks)["passed"] is True
    reconstructed = "".join(
        fragment.text for chunk in chunks for fragment in chunk.source_fragments
    )
    assert reconstructed == text


def test_single_oversized_sentence_is_preserved_and_flagged() -> None:
    text = "这是一个没有可用内部边界的特殊超长句子" + "非常长" * 180 + "。"
    item = element(0, text)
    chunker, chunks = run([item], limit=100)
    assert len(chunks) == 1
    assert chunks[0].content == text
    assert chunks[0].token_count > 100
    assert "over_token_limit_unsplittable_sentence" in chunks[0].anomalies
    assert chunker.validate_integrity([item], chunks)["passed"] is True


def test_different_content_families_do_not_mix() -> None:
    items = [
        element(0, "正文。", family="body"),
        element(1, "| 表格 |", family="table", element_type="table"),
        element(2, "参考文献。", family="reference", element_type="reference"),
    ]
    _, chunks = run(items)
    assert len(chunks) == 3
    assert [chunk.element_types for chunk in chunks] == [["text"], ["table"], ["reference"]]


def test_large_table_and_pictures_are_independent_complete_units() -> None:
    table_text = "|列一|列二|\n" + "|内容|数值|\n" * 220
    items = [element(0, "表前正文。"), element(1, table_text, family="table", element_type="table"),
             element(2, "图片一", family="picture", element_type="picture"),
             element(3, "图片二", family="picture", element_type="picture")]
    chunker, chunks = run(items, limit=100)
    assert len(chunks) == 4
    assert chunks[1].normalized_text == table_text
    assert chunks[1].token_count > 100
    assert chunks[2].normalized_text == "图片一" and chunks[3].normalized_text == "图片二"
    assert chunker.validate_integrity(items, chunks)["passed"]


def test_adjacency_and_unknown_page() -> None:
    items = [
        element(0, "甲。", heading_path=["甲"]),
        element(1, "乙。", heading_path=["乙"], page_start=None, page_end=None, pages=[]),
    ]
    _, chunks = run(items)
    assert chunks[0].prev_chunk_id is None
    assert chunks[0].next_chunk_id == chunks[1].chunk_id
    assert chunks[1].prev_chunk_id == chunks[0].chunk_id
    assert chunks[1].next_chunk_id is None
    assert chunks[1].page_start is None
    assert "page_unknown" in chunks[1].anomalies


def test_cross_page_sentence_continuation_is_merged_before_chunking() -> None:
    items = [
        element(0, "这句话在本页没有结束，让人", page_start=2, page_end=2, pages=[2]),
        element(1, "难以置信。下一句完整结束。", page_start=3, page_end=3, pages=[3]),
    ]
    logical = coalesce_continuations(items)
    assert len(logical) == 1
    assert logical[0].text == "这句话在本页没有结束，让人难以置信。下一句完整结束。"
    assert logical[0].pages == [2, 3]
    assert logical[0].source_element_ids == ["element_00000", "element_00001"]
    chunker, chunks = run(logical, limit=20)
    assert chunker.validate_integrity(logical, chunks)["passed"] is True
    assert all(chunk.content.endswith("。") for chunk in chunks)


def test_same_page_distinct_paragraphs_without_period_are_not_merged() -> None:
    items = [
        element(0, "引文（作者，2026）", page_start=2, page_end=2, pages=[2]),
        element(1, "译文是：Translation text.", page_start=2, page_end=2, pages=[2]),
    ]
    logical = coalesce_continuations(items)
    assert len(logical) == 2


def test_footnote_family_takes_priority_inside_references_heading() -> None:
    from rag_chunking.docling_parser import _effective_label, _family

    assert _family("footnote", ["参考文献"]) == "footnote"
    assert _effective_label("section_header", "2015：2）") == "text"
    assert _effective_label("section_header", "2）夸张") == "section_header"

