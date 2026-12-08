"""Opt-in real chargeable regression against three authorized attachments in a new private index."""

import argparse
import json
import os
import sqlite3
import tempfile
import time
import uuid
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
QUESTION = "目前文献里探讨过哪些阎连科小说的修辞现象？"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--authorized-profile", type=Path, required=True)
    ap.add_argument("--resume", type=Path)
    ap.add_argument("--repeat-partial", action="store_true")
    args = ap.parse_args()
    prod = args.authorized_profile
    home = (
        args.resume.resolve()
        if args.resume
        else Path(tempfile.mkdtemp(prefix="online-stages-", dir=ROOT / "work"))
    )
    if home.parent != ROOT / "work" or not home.name.startswith("online-stages-"):
        raise ValueError("invalid isolated home")
    os.environ.update(
        ZRA_HOME=str(home),
        HF_HOME=str(ROOT / "work/parser-models"),
        HF_HUB_OFFLINE="1",
        TIKTOKEN_CACHE_DIR=str(
            ROOT / ".runtime/Lib/site-packages/llama_index/core/_static/tiktoken_cache"
        ),
    )
    from zotero_research.runtime import ProfileRuntime
    from zotero_research.paths import profile
    from zotero_research.indexing import StagedWorker
    from zotero_research.api import TaskInput

    with sqlite3.connect(
        (prod / "sources.sqlite3").as_uri() + "?mode=ro", uri=True
    ) as db:
        records = [
            json.loads(x[0])
            for x in db.execute("SELECT metadata FROM attachments WHERE active=1")
        ]
    chosen = []
    for fragment in ("从审丑走向审美", "阎连科小说世界的色彩语言", "反讽"):
        candidates = [
            r
            for r in records
            if fragment in r["title"]
            and Path(r["path"]).is_file()
            and ("阎连科" in r["title"] or "日光流年" in r["title"])
        ]
        chosen.append(min(candidates, key=lambda r: Path(r["path"]).stat().st_size))
    folder = profile(prod.name)
    from zotero_research.settings import Settings

    roles = Settings(prod, prod.name).read()
    (folder / "settings.json").write_text(
        json.dumps(roles, ensure_ascii=False), "utf-8"
    )
    with patch.object(StagedWorker, "start"):
        rt = ProfileRuntime(folder, prod.name)
    registry = rt.registry
    registry.authorize([{"library_id": r["library_id"]} for r in chosen], True)
    registry.reconcile(chosen)
    registry.pause("vector", True)
    report = {
        "isolated_profile": str(folder),
        "question": QUESTION,
        "papers": [r["title"] for r in chosen],
        "runs": [],
    }
    print(json.dumps(report, ensure_ascii=False), flush=True)

    def local():
        while job := registry.claim(False):
            rt.worker.process(job)

    # Deliberately hold one unscheduled attachment out of the local processing phase.
    if args.resume:
        report = json.loads((home / "results.json").read_text("utf-8"))
        registry.retry()
    else:
        registry.reconcile(chosen[:2])
        local()
        registry.reconcile(chosen)

    def ask(label):
        started = time.monotonic()
        cid = rt.store.create_conversation()
        result = rt.chat.start(
            cid,
            TaskInput(
                question=QUESTION, request_id=uuid.uuid4().hex, scope={"mode": "all"}
            ),
        )
        tid = result["task_id"]
        while tid in rt.chat.jobs:
            time.sleep(0.5)
        task = rt.facade.get_task(tid)
        run = {
            k: task.get(k)
            for k in (
                "status",
                "end_reason",
                "result",
                "tool_calls",
                "prompt_tokens",
                "completion_tokens",
            )
        }
        run.update(
            task_id=tid,
            coverage=result["scope"],
            seconds=round(time.monotonic() - started, 2),
            label=label,
        )
        run["references"] = [
            {k: r.get(k) for k in ("document_name", "pages", "chunk_id")}
            for r in task.get("references", [])
        ]
        report["runs"].append(run)
        (home / "results.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), "utf-8"
        )
        print(
            label,
            tid,
            run["status"],
            run["end_reason"],
            run["coverage"],
            "references",
            len(run["references"]),
            flush=True,
        )

    if args.repeat_partial:
        if not args.resume:
            raise ValueError("requires previously completed isolated index")
        with registry.connect() as db:
            before = db.execute(
                "SELECT source_id,text_id,lexical_id,vector_id,document_id,status,fast_id,fast_pages FROM attachments WHERE active=1"
            ).fetchall()
            db.execute(
                "UPDATE attachments SET status='lexical_ready',vector_id=NULL WHERE active=1"
            )
            db.execute(
                "UPDATE attachments SET status='queued',text_id=NULL,lexical_id=NULL,document_id=NULL,fast_id=NULL,fast_pages=NULL WHERE attachment_key=?",
                (chosen[2]["attachment_key"],),
            )
        try:
            ask("partial_after_pdf_fix")
        finally:
            with registry.connect() as db:
                db.executemany(
                    "UPDATE attachments SET text_id=?,lexical_id=?,vector_id=?,document_id=?,status=?,fast_id=?,fast_pages=? WHERE source_id=?",
                    [
                        (
                            x["text_id"],
                            x["lexical_id"],
                            x["vector_id"],
                            x["document_id"],
                            x["status"],
                            x["fast_id"],
                            x["fast_pages"],
                            x["source_id"],
                        )
                        for x in before
                    ],
                )
        return
    if not report["runs"]:
        ask("partial")
    local()
    registry.pause("vector", False)
    while job := registry.claim(True):
        rt.worker.process(job, True)
    summary = registry.snapshot({"mode": "all"})["coverage"]
    if summary["vector_ready"] != len(chosen):
        raise RuntimeError(f"vector stage incomplete: {summary}; {registry.status()}")
    ask("complete")
    print("results", home / "results.json", flush=True)


if __name__ == "__main__":
    main()
