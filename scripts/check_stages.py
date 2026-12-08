"""Offline end-to-end Docling/OCR smoke in an isolated installation; no model key needed."""

import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("HF_HOME", str(ROOT / "work/parser-models"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault(
    "TIKTOKEN_CACHE_DIR",
    str(ROOT / ".runtime/Lib/site-packages/llama_index/core/_static/tiktoken_cache"),
)

from zotero_research.paths import profile
from zotero_research.runtime import ProfileRuntime
from zotero_research.indexing import StagedWorker
from zotero_research.scopes import ScopedRAG
from zotero_research.channels import catalogue_id


def scan_fixture(path):
    pic = Image.new("RGB", (1200, 900), "white")
    draw = ImageDraw.Draw(pic)
    font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 32)
    for i, txt in enumerate(
        [
            "AN ISOLATED SCANNED PAGE",
            "Rhetoric in narrative fiction",
            "Synesthesia links color and sound.",
            "Here is another line of printed text.",
        ]
    ):
        draw.text((80, 100 + 100 * i), txt, font=font, fill="black")
    pic.save(path, "PDF", resolution=120)


def probe():
    home = Path(tempfile.mkdtemp(prefix="stages-", dir=ROOT / "work"))
    os.environ["ZRA_HOME"] = str(home)
    from zotero_research.pdf_pages import resources

    assert resources()
    with patch.object(StagedWorker, "start"):
        rt = ProfileRuntime(profile("test-literature"), "test-literature")
    r = rt.registry
    r.authorize([{"library_id": 1}], True)
    scan = home / "scan.pdf"
    scan_fixture(scan)
    mix = home / "mixed.pdf"
    w = PdfWriter()
    w.add_page(PdfReader(ROOT / "work/synthetic.pdf").pages[0])
    w.add_page(PdfReader(scan).pages[0])
    w.add_blank_page(400, 500)
    w.write(mix)
    # Scanned visual text with an unusable, invisible native text layer.
    from pypdf.generic import (
        NameObject,
        DictionaryObject,
        DecodedStreamObject,
        ArrayObject,
    )

    damaged = home / "damaged.pdf"
    w = PdfWriter()
    page = w.add_page(PdfReader(scan).pages[0])
    cmap = DecodedStreamObject()
    cmap.set_data(
        b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /Bad def /CMapType 2 def 1 begincodespacerange <00> <FF> endcodespacerange 1 beginbfchar <41> <FFFD> endbfchar endcmap CMapName currentdict /CMap defineresource pop end end"
    )
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
            NameObject("/ToUnicode"): w._add_object(cmap),
        }
    )
    page["/Resources"][NameObject("/Font")] = DictionaryObject(
        {NameObject("/Bad"): w._add_object(font)}
    )
    stream = DecodedStreamObject()
    stream.set_data(b"BT /Bad 12 Tf 3 Tr 70 90 Td (AAAAAAAAAAA) Tj ET")
    page[NameObject("/Contents")] = ArrayObject(
        [page.raw_get("/Contents"), w._add_object(stream)]
    )
    w.write(damaged)
    files = [ROOT / "work/synthetic.pdf", scan, mix, damaged]
    records = [
        {
            "library_id": 1,
            "item_key": "ITEM" + str(i),
            "attachment_key": "ATTACH" + str(i),
            "path": str(f),
            "title": f.stem,
            "collections": ["isolated"],
        }
        for i, f in enumerate(files)
    ]
    r.reconcile(records)
    scope = r.snapshot(
        {"mode": "attachments", "source_ids": [r.rows()[0]["source_id"]]}
    )
    rag = ScopedRAG(
        rt.base_rag(),
        scope,
        registry=r,
        quick=rt.worker.quick,
        on_change=lambda s: r.save_scope("quick-test", s),
    )
    fast_id = rag.resolve_document(catalogue_id(scope["attachments"][0]))
    first = rag.get_document_chunks(fast_id)[0]
    print("Quick read:", first["chunk_id"], first["pages"], flush=True)
    r.pause("vector", True)
    while job := r.claim(False):
        rt.worker.process(job)
        print(
            [(q["attachment_key"], q["status"], q["reason"]) for q in r.rows()],
            flush=True,
        )
    assert all(q["lexical_id"] for q in r.rows()), r.status()
    assert r.claim(True) is None
    scope = r.snapshot({"mode": "all"})
    rag = ScopedRAG(rt.base_rag(), scope, registry=r, quick=rt.worker.quick)
    assert rag.lexical_search().search("narrative", 5)
    assert rt.source("quick-test", first["chunk_id"])["origins"][0]["excerpt"]
    report = {"coverage": scope["coverage"], "quick_chunk": first["chunk_id"]}
    with r.connect() as db:
        report["pages"] = [
            list(x)
            for x in db.execute(
                "SELECT page,kind,ocr IS NOT NULL,length(ocr) FROM pdf_pages ORDER BY digest,page"
            )
        ]
        report["events"] = [
            dict(e)
            for e in db.execute(
                "SELECT stage,seconds,outcome,details FROM stage_events"
            )
        ]
        assert (
            db.execute(
                "SELECT count(*) FROM pdf_pages WHERE ocr IS NOT NULL AND length(ocr)>0"
            ).fetchone()[0]
            >= 3
        )
        assert (
            db.execute(
                "SELECT count(*) FROM pdf_pages WHERE kind='damaged' AND length(ocr)>0"
            ).fetchone()[0]
            == 1
        )
        assert db.execute("SELECT count(*) FROM index_usage").fetchone()[0] == 0
    # Multiple collection notifications and an attachment move reuse immutable text and OCR.
    import shutil

    moved = home / "relocated.pdf"
    shutil.copy2(files[0], moved)
    records[0] = records[0] | {
        "path": str(moved),
        "title": "Relocated title",
        "collections": ["new"],
    }
    r.reconcile(records)
    r.reconcile(records)
    with patch(
        "zotero_research.indexing.run_pipeline",
        side_effect=AssertionError("duplicate parse"),
    ):
        while job := r.claim(False):
            rt.worker.process(job)
    assert all(q["lexical_id"] for q in r.rows())
    with r.connect() as db:
        details = [
            json.loads(x[0])
            for x in db.execute(
                "select details from stage_events where stage='text' and outcome='complete'"
            )
        ]
    assert sum(bool(x.get("reused_text")) for x in details) == 1
    report["move_and_duplicate_notifications"] = {
        "extra_docling_runs": 0,
        "content_reuses": 1,
    }
    r.pause("vector", False)
    while job := r.claim(True):
        rt.worker.process(job, True)
    assert all(q["status"] == "waiting_config" for q in r.rows())
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    (ROOT / "work/stages-smoke.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), "utf-8"
    )
    return home


if __name__ == "__main__":
    print("isolated data:", probe())
