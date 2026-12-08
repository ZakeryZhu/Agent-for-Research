"""Real Docling/OCR subprocess crash and restart against a disposable profile."""

import json, os, sqlite3, subprocess, sys, threading, time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/src"))
HOME = Path(sys.argv[2]).resolve()
os.environ.update(
    ZRA_HOME=str(HOME),
    HF_HOME=str(HOME / "models"),
    HF_HUB_OFFLINE="1",
    TOKENIZERS_PARALLELISM="false",
    OMP_NUM_THREADS="2",
)


def child(mode):
    from zotero_research.runtime import ProfileRuntime
    from zotero_research.paths import profile
    from zotero_research.indexing import StagedWorker
    from rag_chunking.accelerator import parser_device

    with patch.object(StagedWorker, "start"):
        rt = ProfileRuntime(profile("ocr-crash"), "ocr-crash")
    r = rt.registry
    before = r.lifecycle_status()
    r.lifecycle(mode, "active")

    def beat():
        while True:
            time.sleep(5)
            r.lifecycle(mode, "active")

    threading.Thread(target=beat, daemon=True).start()
    with r.connect() as db:
        cached = db.execute(
            "SELECT count(*) FROM pdf_pages WHERE ocr IS NOT NULL"
        ).fetchone()[0]
    if mode == "first":
        r.pause("vector", True)
        r.authorize([{"library_id": 1}], True)
        paths = [
            str(HOME / "scan-many.pdf"),
            str(ROOT / "tests/mac_fixtures/native-table.pdf"),
            "",
            r"C:\\Windows\\old.pdf",
            str(HOME / "not-present.pdf"),
            str(HOME / "broken.pdf"),
        ]
        r.reconcile(
            [
                dict(
                    library_id=1,
                    item_key="I" + str(i),
                    attachment_key="A" + str(i),
                    title="fixture " + str(i),
                    path=p,
                )
                for i, p in enumerate(paths)
            ]
        )
    for _ in range(10):
        row = r.claim(False)
        if row is None:
            break
        rt.worker.process(row)
    report = {
        "mode": mode,
        "device": parser_device(),
        "before_lifecycle": before,
        "cached_pages_before": cached,
        "states": [
            {
                "attachment": x["attachment_key"],
                "status": x["status"],
                "reason": x["reason"],
            }
            for x in r.rows()
        ],
        "coverage": r.snapshot({"mode": "all"})["coverage"],
        "controls": r.controls(),
    }
    (HOME / (mode + ".json")).write_text(
        json.dumps(report, ensure_ascii=False, indent=2)
    )
    rt.worker.close()


def parent():
    from pypdf import PdfReader, PdfWriter

    HOME.mkdir(parents=True, exist_ok=True)
    if not (HOME / "models").exists():
        subprocess.run(
            [
                "/usr/bin/ditto",
                "--clone",
                str(
                    Path.home()
                    / "Library/Application Support/ZoteroResearchAgent/models"
                ),
                str(HOME / "models"),
            ],
            check=True,
        )
    writer = PdfWriter()
    reader = PdfReader(ROOT / "tests/mac_fixtures/scan.pdf")
    for _ in range(12):
        for page in reader.pages:
            writer.add_page(page)
    writer.write(HOME / "scan-many.pdf")
    (HOME / "broken.pdf").write_text("Not a PDF")
    database = HOME / "profiles/ocr-crash/sources.sqlite3"

    def counts():
        try:
            with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as db:
                return db.execute(
                    "SELECT count(*) FROM pdf_pages WHERE ocr IS NOT NULL"
                ).fetchone()[0]
        except sqlite3.Error:
            return 0

    with (HOME / "first.log").open("w") as log:
        p = subprocess.Popen(
            [sys.executable, __file__, "first", str(HOME)], stdout=log, stderr=log
        )
        deadline = time.monotonic() + 240
        try:
            while counts() < 1 and p.poll() is None and time.monotonic() < deadline:
                time.sleep(0.1)
            saved = counts()
            assert 0 < saved < 12, ("No intermediate OCR checkpoint", saved, p.poll())
            p.kill()
            p.wait(10)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(10)
    with sqlite3.connect(database) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    print("SIGKILL after real OCR checkpoints:", saved, flush=True)
    with (HOME / "resume.log").open("w") as log:
        resumed = subprocess.run(
            [sys.executable, __file__, "resume", str(HOME)],
            stdout=log,
            stderr=log,
            timeout=240,
        )
    assert resumed.returncode == 0, "See resume.log"
    result = json.loads((HOME / "resume.json").read_text())
    assert result["before_lifecycle"]["auto_paused"]
    assert result["cached_pages_before"] >= saved
    assert result["coverage"]["lexical_ready"] == 2, result
    assert sum(x["status"] == "unavailable" for x in result["states"]) == 4, result
    assert result["controls"]["vector_paused"]
    result.update(
        passed=True,
        sigkill_exit=p.returncode,
        ocr_pages_saved_at_kill=saved,
        integrity="ok",
        embedding="none; OCR recovery only",
    )
    (HOME / "recovery-report.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2)
    )
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "parent":
        parent()
    else:
        child(sys.argv[1])
