from __future__ import annotations

from rag_chunking.chunker import ParagraphFirstChunker
from rag_chunking.models import ParsedElement
from rag_chunking.normalization import NativePdfTextIndex, SafeTextNormalizer


def normalizer(*words: str) -> SafeTextNormalizer:
    return SafeTextNormalizer(
        NativePdfTextIndex(
            page_text={1: " ".join(words)}, page_words={1: set(words)}, warnings=[]
        )
    )


def test_safe_rules_preserve_raw_and_normalize_verified_errors() -> None:
    item = ParsedElement(
        element_id="e0",
        element_index=0,
        element_type="text",
        family="body",
        text="作 家看到sunl ight，并浏览ßoodreads。",
        pages=[1],
        page_start=1,
        page_end=1,
    )
    normalized = normalizer("作家", "sunlight", "Goodreads").normalize_elements([item])[
        0
    ]
    assert normalized.raw_text == item.text
    assert normalized.normalized_text == "作家看到sunlight，并浏览Goodreads。"
    assert {change["rule"] for change in normalized.normalization_changes} == {
        "remove_cjk_internal_space",
        "join_pdf_verified_english_word",
        "replace_pdf_verified_suspicious_character",
    }


def test_normal_words_and_unverified_suspicious_text_are_not_rewritten() -> None:
    result = normalizer("academic", "writing").normalize("academic writing ßx", [1])
    assert result.normalized_text == "academic writing ßx"
    assert any(
        flag["code"] == "suspected_garbled_character" for flag in result.quality_flags
    )


def test_dense_english_fragments_are_flagged_but_preserved() -> None:
    text = "In t he Bru t a l i t y of fiction"
    result = normalizer().normalize(text, [1])
    assert result.normalized_text == text
    assert any(
        flag["code"] == "suspected_english_broken_word_run"
        and flag["status"] == "review"
        for flag in result.quality_flags
    )


def test_chunk_contains_both_text_versions_and_traceability() -> None:
    item = ParsedElement(
        element_id="e0",
        element_index=0,
        element_type="text",
        family="body",
        text="作 家看到sunl ight。",
        pages=[1],
        page_start=1,
        page_end=1,
    )
    normalized = normalizer("作家", "sunlight").normalize_elements([item])
    chunker = ParagraphFirstChunker(max_tokens=500)
    chunks = chunker.chunk(
        normalized,
        document_id="doc",
        document_name="x.pdf",
        source_path="C:/x.pdf",
        source_sha256="a" * 64,
    )
    assert chunks[0].raw_text == "作 家看到sunl ight。"
    assert chunks[0].normalized_text == "作家看到sunlight。"
    assert chunks[0].source_fragments[0].raw_span == [0, len(item.text)]
    assert chunker.validate_integrity(normalized, chunks)["passed"] is True
