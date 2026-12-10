from copy import deepcopy
import hashlib

from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject

from rag_chunking.pdf_text import recover_excerpt, suspect_cjk_encoding, verified_pages
from zotero_research.citation_excerpt import enrich_reference


GOOD = "中文文献研究提供了丰富的证据，文学艺术的发展带来了深刻的影响。如果不了解原文，就无法真正理解文学语言形式。"
BAD = GOOD.replace("术", "ᵟ").replace("来", "ᶕ").replace("真", "ⵏ")


def test_verified_character_recovery_preserves_offsets_and_rejects_disagreement():
    raw = BAD[:25] + "\r\n" + BAD[25:]
    expected = GOOD[:25] + "\r\n" + GOOD[25:]
    assert suspect_cjk_encoding(raw)
    assert recover_excerpt(raw, "页眉" + GOOD + "页脚") == expected
    assert recover_excerpt(raw, GOOD.replace("文学", "科学")) is None
    assert recover_excerpt(raw, GOOD + GOOD) is None
    assert recover_excerpt(raw, "别的文献没有同一段证据。") is None
    assert recover_excerpt("IPA phonetics ᵟ ᶕ ⵏ", GOOD) is None


def make_pdf(path):
    writer = PdfWriter()
    for label in ("30", "31"):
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
            f"BT /F1 12 Tf 50 700 Td (Evidence page {label}) Tj ET BT /F1 10 Tf 295 30 Td ({label}) Tj ET".encode()
        )
        page[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(path)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_physical_page_label_and_hash_guard(tmp_path):
    pdf = tmp_path / "sample.pdf"
    digest = make_pdf(pdf)
    pages = verified_pages(pdf, digest, [2])
    assert len(pages) == 1 and pages[0][1] == "31" and "Evidence page 31" in pages[0][0]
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
