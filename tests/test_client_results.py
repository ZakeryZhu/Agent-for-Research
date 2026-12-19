"""Inline results retain continuations and don't turn unread text into receipts."""

from copy import deepcopy

import pytest

from zotero_research.client_results import INLINE_BYTES, inline_json, inline_result
from zotero_research.research_tools import evidence


def item(i):
    return {"document_id": f"doc_{i}", "title": "中文标题" * 32, "authors": ["A", "B"]}


def passage(i, text):
    return {
        "document_id": f"doc_{i}",
        "chunk_id": f"passage_{i}",
        "pages": [i + 1],
        "normalized_text": text,
    }


def bounded(name, value, offset=0):
    page = inline_result(name, deepcopy(value), offset)
    assert len(inline_json(page).encode("utf8")) <= INLINE_BYTES
    return page


@pytest.mark.parametrize("a,b", [(20, 3), (3, 20), (0, 20), (20, 0)])
def test_ranked_search_can_resume_without_gaps_or_duplicates(a, b):
    candidates = [item(i) for i in range(a)]
    hits = [evidence(passage(i, "正文" * 400)) for i in range(b)]
    offset = 0
    meta, body = [], []
    while True:
        value = {
            "metadata_candidates": candidates[offset:],
            "fulltext_hits": hits[offset:],
        }
        page = bounded("library_search", value, offset)
        meta.extend(page["metadata_candidates"])
        body.extend(page["fulltext_hits"])
        if page.get("next_offset") is None:
            break
        assert offset < page["next_offset"] < max(a, b)
        offset = page["next_offset"]
    assert (meta, body) == (candidates, hits)


def test_long_lists_use_returned_offset_even_on_later_pages():
    docs = [item(i) for i in range(50)]
    got = []
    while len(got) < len(docs):
        offset = len(got)
        value = {
            "documents": docs[offset : offset + 20],
            "total": len(docs),
            "next_offset": offset + 20 if offset + 20 < len(docs) else None,
        }
        page = bounded("library_list", value, offset)
        assert page["documents"]
        got.extend(page["documents"])
        assert page["next_offset"] == (len(got) if len(got) < len(docs) else None)
    assert got == docs


def test_character_offsets_reconstruct_escaped_unicode_and_keep_page_gaps():
    raw = '换行\n"\\\t😀ΑΒ' * 3400
    row = passage(0, raw)
    value = {
        "sources": [item(0)],
        "total_chunks": 12,
        "next_offset": 10,
        "read_coverage": {
            "physical_pages": list(range(1, 3001)),
            "pending_pages": [3001, 3002],
        },
        "chunks": [evidence(row), evidence(passage(1, "end"))],
    }
    page = bounded("document_read", value, 8)
    assert page["next_offset"] == 9
    assert page["read_coverage"]["physical_pages_count"] == 3000
    assert page["read_coverage"]["pending_pages"] == [3001, 3002]
    (chunk,) = page["chunks"]
    text = chunk["text"]
    while chunk["next_offset"] is not None:
        assert chunk["next_offset"] == len(text)
        chunk = bounded("chunk_read", evidence(row, len(text), 24000), len(text))
        assert chunk["offset"] == len(text) and chunk["text"]
        text += chunk["text"]
    assert text == raw


def test_oversized_citations_flag_omissions_and_keep_document_and_doi():
    source = item(0) | {"authors": ["a"] * 4000}
    record = {
        "source": source,
        "metadata": {"authors": source["authors"], "doi": "10.1000/abc"},
    }
    page = bounded(
        "citation_get", {"records": [record] * 2, "independently_verified": False}
    )
    assert page["metadata_truncated"] and page["record_count"] == 2
    assert page["records"][0]["source"]["document_id"] == "doc_0"
    assert page["records"][0]["metadata"]["doi"] == "10.1000/abc"
    assert page["independently_verified"] is False
