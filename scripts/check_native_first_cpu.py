"""Opt-in offline CPU smoke using only synthetic checked-in PDF fixtures."""

import json
import os
from pathlib import Path
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/src"))


def run(output, artifacts):
    import psutil
    from docling.datamodel.settings import settings
    from zotero_research.enhancement import local_page
    from zotero_research.document_processing import native_pages, assemble
    from zotero_research.pdf_pages import quick_plan
    from zotero_research.stages import StageRegistry
    from rag_chunking.docling_parser import file_sha256

    os.environ["ZRA_PDF_DEVICE"] = "cpu"
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["ZRA_HOME"] = str(output / "isolated-home")
    settings.artifacts_path = artifacts
    output.mkdir(parents=True, exist_ok=True)
    (output / "isolated-home").mkdir(exist_ok=True)
    registry = StageRegistry(output / "isolated-home")
    report = {
        "cpu_only": True,
        "native_import_loaded_torch": "torch" in sys.modules,
        "documents": [],
    }
    assert not report["native_import_loaded_torch"]
    stop = threading.Event()
    memory = []

    def sample():
        process = psutil.Process()
        while not stop.wait(0.2):
            memory.append(process.memory_info().rss)

    monitor = threading.Thread(target=sample, daemon=True)
    monitor.start()
    try:
        for name in ("native-table", "scan"):
            path = ROOT / "tests/mac_fixtures" / f"{name}.pdf"
            digest = file_sha256(path)
            plan = quick_plan(registry, path, digest)
            native, pending = native_pages(path, plan)
            initial, _, info, _, _ = assemble(path, digest, native, pending)
            if name == "native-table":
                assert initial and pending == [1]
            if name == "scan":
                assert not initial and pending
            selected = pending or [1]
            enhanced = {}
            started = time.monotonic()
            for page in selected:
                dest = output / name / str(page)
                local_page(
                    path, page, dest, force_ocr=not native[str(page)]["native_usable"]
                )
                result = json.loads((dest / "result.json").read_text("utf-8"))
                assert result["elements"]
                enhanced[str(page)] = result
            chunks, _, final, tables, images = assemble(
                path, digest, native, pending, enhanced
            )
            assert chunks and final["pending_pages"] == []
            report["documents"].append(
                {
                    "fixture": name,
                    "native_chunks": len(initial),
                    "chunks": len(chunks),
                    "pending_pages_before": pending,
                    "tables": len(tables),
                    "images": len(images),
                    "physical_pages": sorted({p for c in chunks for p in c["pages"]}),
                    "seconds": round(time.monotonic() - started, 2),
                }
            )
    finally:
        stop.set()
        monitor.join()
    report["peak_rss_mb"] = round(max(memory, default=0) / 1048576, 1)
    (output / "report.json").write_text(json.dumps(report, indent=2), "utf-8")
    print(json.dumps(report, indent=2), flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    run(Path(sys.argv[1]), Path(sys.argv[2]))
