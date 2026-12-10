from copy import deepcopy
import hashlib

import pytest

from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject

from rag_chunking.pdf_text import recover_excerpt, suspect_cjk_encoding, verified_pages
from rag_chunking.pdf_labels import margin_label
from zotero_research.citation_excerpt import enrich_reference, partial_text_layout


GOOD = "中文文献研究提供了丰富的证据，文学艺术的发展带来了深刻的影响。如果不了解原文，就无法真正理解文学语言形式。"
BAD = GOOD.replace("术", "ᵟ").replace("来", "ᶕ").replace("真", "ⵏ")


def test_partial_excerpt_reflows_only_known_gaps_and_keeps_evidence_unchanged():
    texts = ["前段可读的正文\r\n及其续行", "跨语言的可读内容", "最后一段可核对的正文"]
    chunk = {
        "normalized_text": "\n\n".join(texts),
        "source_fragments": [
            {
                "element_id": f"part_{i}",
                "normalized_text": text,
                "pages": [87],
                "quality_flags": [{"code": "partial_pdf_text"}],
            }
            for i, text in enumerate(texts)
        ],
    }
    before = deepcopy(chunk)
    excerpt = chunk["normalized_text"][2:-3]
    ref = {
        "chunk_id": "unchanged",
        "excerpt": excerpt,
        "zotero": {"excerpt_layout": partial_text_layout(chunk)},
    }
    enrich_reference(ref, {})  # The historical PDF need not still be available.
    parts = ref["excerpt_parts"]
    assert [p["gap_before"] for p in parts] == [False, True, True]
    assert "\n\n".join(p["text"] for p in parts) == excerpt
    assert "\r\n" in parts[0]["text"]  # Soft-wrap reflow belongs to the view.
    assert ref["excerpt"] == excerpt and ref["chunk_id"] == "unchanged"
    assert chunk == before


@pytest.mark.parametrize("boundary", ["paragraph", "page", "same_element", "mismatch"])
def test_real_paragraphs_and_page_boundaries_are_not_marked_as_missing(boundary):
    first = dict(element_id="a", normalized_text="First readable paragraph.", pages=[1])
    second = dict(
        element_id="b", normalized_text="Second readable paragraph.", pages=[1]
    )
    if boundary != "paragraph":
        for fragment in (first, second):
            fragment["quality_flags"] = [{"code": "partial_pdf_text"}]
    if boundary == "page":
        second["pages"] = [2]
    if boundary == "same_element":
        second["element_id"] = "a"
    chunk = {
        "normalized_text": first["normalized_text"]
        + "\n\n"
        + second["normalized_text"],
        "source_fragments": [first, second],
    }
    if boundary == "mismatch":
        second["normalized_text"] = "A different stored version."
    assert partial_text_layout(chunk) is None


def test_verified_character_recovery_preserves_offsets_and_rejects_disagreement():
    raw = BAD[:25] + "\r\n" + BAD[25:]
    expected = GOOD[:25] + "\r\n" + GOOD[25:]
    assert suspect_cjk_encoding(raw)
    assert recover_excerpt(raw, "页眉" + GOOD + "页脚") == expected
    assert recover_excerpt(raw, GOOD.replace("文学", "科学")) is None
    assert recover_excerpt(raw, GOOD + GOOD) is None
    assert recover_excerpt(raw, "别的文献没有同一段证据。") is None
    assert recover_excerpt("IPA phonetics ᵟ ᶕ ⵏ", GOOD) is None


def make_pdf(path, folios=None):
    writer = PdfWriter()
    for label, x, y in folios or [("30", 295, 30), ("31", 295, 30)]:
        page = writer.add_blank_page(600, 800)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {
                NameObject("/Font"): DictionaryObject(
                    {NameObject("/F1"): writer._add_object(font)}
                )
            }
        )
        stream = DecodedStreamObject()
        stream.set_data(
            f"BT /F1 12 Tf 50 500 Td (Evidence paragraph) Tj ET BT /F1 10 Tf {x} {y} Td ({label}) Tj ET".encode()
        )
        page[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(path)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_physical_page_label_and_hash_guard(tmp_path):
    pdf = tmp_path / "sample.pdf"
    digest = make_pdf(pdf)
    pages = verified_pages(pdf, digest, [2])
    assert (
        len(pages) == 1 and pages[0][1] == "31" and "Evidence paragraph" in pages[0][0]
    )
    assert verified_pages(pdf, "0" * 64, [2]) == ()
    assert verified_pages(pdf, digest, [3]) == ()
    assert verified_pages(pdf, digest, [0]) == ()


def test_reference_recovery_preserves_identity_and_source_snapshot(monkeypatch):
    source = dict(source_id="paper", path="paper.pdf", sha256="a" * 64)
    scope = {"sources": [source]}
    original = deepcopy(scope)
    ref = dict(
        chunk_id="same-chunk",
        pages=[46],
        excerpt="31\n" + BAD,
        zotero={
            "origins": [dict(source_id="paper", available=True, version_changed=False)]
        },
    )
    monkeypatch.setattr(
        "zotero_research.citation_excerpt.verified_pages",
        lambda *args: (("31\n" + GOOD, "31"),),
    )
    enrich_reference(ref, scope)
    assert ref["excerpt"] == GOOD and ref["printed_pages"] == ["31"]
    assert ref["pages"] == [46] and ref["chunk_id"] == "same-chunk"
    assert ref["excerpt_status"] == "recovered_from_pdf" and scope == original
    ref["excerpt"] = BAD
    ref["zotero"]["origins"][0]["version_changed"] = True
    enrich_reference(ref, scope)
    assert ref["excerpt"] == BAD


@pytest.mark.parametrize(
    "label,x,y,expected",
    [
        ("31", 295, 30, "31"),
        ("- 71 -", 500, 30, "71"),
        ("68- -", 45, 30, "68"),
        ("iv", 295, 775, "iv"),
        ("XII", 500, 775, "XII"),
        ("Page 108", 45, 775, "108"),
        ("11 of 22", 500, 775, "11"),
        ("", 295, 30, None),
        ("2026", 295, 400, None),
        ("Copyright 2026", 200, 30, None),
        ("Volume 12 Issue 3", 200, 775, None),
        ("1 2", 200, 30, None),
    ],
)
def test_margin_positions_styles_and_unnumbered_pages(tmp_path, label, x, y, expected):
    pdf = tmp_path / "folio.pdf"
    digest = make_pdf(pdf, [(label, x, y)])
    assert verified_pages(pdf, digest, [1])[0][1] == expected


@pytest.mark.parametrize(
    "label", ["IM", "IIII", "civil", "12-14", "2026/12", "Figure 3"]
)
def test_non_folios_are_not_page_labels(label):
    assert margin_label(label) is None


def test_partial_labels_preserve_physical_page_alignment_and_absence(tmp_path):
    pdf = tmp_path / "mixed.pdf"
    digest = make_pdf(
        pdf,
        [
            ("iii", 295, 30),
            ("iv", 295, 30),
            ("", 295, 30),
            ("- 71 -", 500, 30),
            ("- 72 -", 500, 30),
        ],
    )
    ref = dict(
        pages=[2, 3, 4],
        excerpt="Evidence paragraph",
        zotero={"origins": [dict(source_id="paper", available=True)]},
    )
    scope = {"sources": [dict(source_id="paper", path=str(pdf), sha256=digest)]}
    enrich_reference(ref, scope)
    assert ref["printed_pages"] == ["iv", None, "71"]
    assert ref["pages"] == [2, 3, 4]


def test_repeated_publisher_glyphs_and_words_cannot_masquerade_as_folios(tmp_path):
    pdf = tmp_path / "publisher.pdf"
    digest = make_pdf(pdf, [("123", 45, 30)] * 3)
    assert [p[1] for p in verified_pages(pdf, digest, [1, 2, 3])] == [None] * 3
    digest = make_pdf(pdf, [("Mathematics 2023", 45, 775)] * 3)
    assert [p[1] for p in verified_pages(pdf, digest, [1, 2, 3])] == [None] * 3


def test_numbered_running_headers_use_nearby_printed_evidence(tmp_path):
    pdf = tmp_path / "headers.pdf"
    digest = make_pdf(pdf, [(f"JOURNAL {number}", 400, 775) for number in (16, 17, 18)])
    assert [p[1] for p in verified_pages(pdf, digest, [1, 2, 3])] == ["16", "17", "18"]


def test_two_printed_pages_on_one_file_page_are_not_collapsed(tmp_path):
    pdf = tmp_path / "spreads.pdf"
    digest = make_pdf(
        pdf,
        [("138                 139", 100, 775), ("140                 141", 100, 775)],
    )
    assert [p[1] for p in verified_pages(pdf, digest, [1, 2])] == [None, None]
