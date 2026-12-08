"""Generate synthetic PDF and test-only harness for a separate Zotero profile."""

import json, zipfile
from pathlib import Path
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject

root = Path(__file__).resolve().parents[1]
work = root / "work"
work.mkdir(exist_ok=True)
w = PdfWriter()
for n in range(3):
    page = w.add_blank_page(595, 842)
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
                {NameObject("/F1"): w._add_object(font)}
            )
        }
    )
    stream = DecodedStreamObject()
    stream.set_data(
        (
            f"BT /F1 18 Tf 50 780 Td (Synthetic Rhetoric Study - page {n + 1}) Tj /F1 12 Tf 0 -40 Td (This test document explains metaphor and narrative structure.) Tj 0 -24 Td (It contains no private research, citations or personal information.) Tj 0 -24 Td (Each page is a synthetic fixture for local parser validation.) Tj ET"
        ).encode("ascii")
    )
    page[NameObject("/Contents")] = w._add_object(stream)
w.write(work / "synthetic.pdf")
manifest = {
    "manifest_version": 2,
    "name": "ZRA isolated API test harness",
    "version": "0.0.1",
    "applications": {
        "zotero": {
            "id": "zra-test@local.invalid",
            "update_url": "https://updates.zra.invalid/test.json",
            "strict_min_version": "10.0",
            "strict_max_version": "10.0.*",
        }
    },
}
with zipfile.ZipFile(work / "zra-test.xpi", "w", zipfile.ZIP_DEFLATED) as z:
    z.writestr("manifest.json", json.dumps(manifest))
    z.write(root / "scripts/zotero_smoke.js", "bootstrap.js")
print("Prepared synthetic.pdf and test-only harness; no production library accessed.")
