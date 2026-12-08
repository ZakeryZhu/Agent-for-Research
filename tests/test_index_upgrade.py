import json
from zotero_research.stages import StageRegistry
from zotero_research.pdf_pages import VERSION, compatible_page_cache


def legacy_version():
    return "/".join(
        ["zra-page-v2-pdfium-ocr-regions", "2.142.1", "3.10.0", *VERSION.split("/")[1:]]
    )


def test_optional_ocr_split_keeps_ready_publications_and_page_cache(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("ZRA_HOME", str(tmp_path))
    registry = StageRegistry(tmp_path)
    registry.authorize([{"library_id": 1}], True)
    pdf = tmp_path / "source.pdf"
    pdf.write_bytes(b"%PDF-1.7 migration fixture")
    registry.reconcile(
        [dict(library_id=1, item_key="A", attachment_key="PDF", path=str(pdf))]
    )
    row = registry.claim(False)
    info = json.dumps({"quick_pages": [1], "page_count": 2, "pending_pages": [2]})
    registry.publish(
        row,
        "ready",
        text_id="original",
        lexical_id="original",
        vector_id="original",
        document_id="original",
        sha256="digest",
        parser_version=legacy_version(),
        text_info=info,
    )
    registry.queue_enhancement(row, "digest", [2])
    registry.pause("pdf", True)
    registry.pause("vector", True)
    controls = registry.controls()
    auth = registry.authorization()
    before = registry.rows()[0]
    with registry.connect() as db:
        db.execute(
            "INSERT INTO pdf_pages VALUES(?,?,?,?,?,?,?)",
            (
                "digest",
                legacy_version(),
                1,
                "native",
                "Original text",
                "OCR text",
                "[]",
            ),
        )
        db.execute(
            "INSERT INTO pdf_pages VALUES(?,?,?,?,?,?,?)",
            ("digest", legacy_version(), 2, "regions", "old", None, None),
        )
        db.execute(
            "INSERT INTO pdf_pages VALUES(?,?,?,?,?,?,?)",
            ("digest", VERSION, 2, "regions", "new", None, None),
        )
    for _ in range(2):
        registry = StageRegistry(tmp_path)
        after = registry.rows()[0]
        assert after == before | {"parser_version": VERSION}
        assert registry.controls() == controls and registry.authorization() == auth
        assert (
            registry.enhancement_status()[row["source_id"]]["revision"]
            == row["revision"]
        )
        assert all(
            registry.snapshot({"mode": "all"})["coverage"][k] == 1
            for k in ("text_ready", "lexical_ready", "vector_ready")
        )
        with registry.connect() as db:
            pages = db.execute(
                "SELECT native,ocr FROM pdf_pages WHERE config=? ORDER BY page",
                (VERSION,),
            ).fetchall()
        assert [tuple(p) for p in pages] == [
            ("Original text", "OCR text"),
            ("new", None),
        ]


def test_only_proven_equivalent_native_versions_are_reused():
    assert compatible_page_cache(VERSION) and compatible_page_cache(legacy_version())
    for value in (
        None,
        "",
        "v2",
        legacy_version().replace("500t", "1000t"),
        legacy_version().replace("safe-normalization-v1", "safe-normalization-v2"),
        legacy_version().replace(VERSION.split("/")[1], "0.0.0"),
    ):
        assert not compatible_page_cache(value)
