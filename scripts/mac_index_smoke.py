"""Real parser, queue, SQLite and Chroma; clearly labelled loopback embedding fixture."""

import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--home", required=True)
    p.add_argument("--fixtures", required=True)
    args = p.parse_args()
    home = Path(args.home).resolve()
    fixtures = Path(args.fixtures).resolve()
    os.environ.update(
        ZRA_HOME=str(home),
        HF_HOME=str(home / "models"),
        TIKTOKEN_CACHE_DIR=str(home / "tokenizer-cache"),
        HF_HUB_OFFLINE="1",
        ZRA_PDF_DEVICE="cpu",
    )
    from zotero_research.runtime import ProfileRuntime
    from zotero_research.paths import profile, atomic_json
    from zotero_research.scopes import ScopedRAG

    report = {
        "embedding_provider": "synthetic loopback HTTP fixture; NOT a live cloud model",
        "checks": [],
    }

    def check(name, yes, **details):
        report["checks"].append({"name": name, "passed": bool(yes), **details})
        atomic_json(home / "index-smoke.json", report)
        print(name, bool(yes), details, flush=True)
        if not yes:
            raise AssertionError(name)

    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            value = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            texts = value["input"]
            calls.append(len(texts))

            def vector(t):
                return [int(x) + 1 for x in hashlib.sha256(t.encode()).digest()[:8]]

            raw = json.dumps(
                {
                    "data": [
                        {"index": i, "embedding": vector(t)}
                        for i, t in enumerate(texts)
                    ],
                    "usage": {"total_tokens": len(texts)},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    ns = "mac-real-index"
    rt = ProfileRuntime(profile(ns), ns)
    try:
        rt.worker.control("all", True)
        cfg = rt.settings.public()
        cfg["connections"] = [
            {
                "id": "local-fixture",
                "name": "Synthetic test ONLY",
                "provider": "openai_compatible",
                "base_url": f"http://127.0.0.1:{server.server_port}/v1",
                "api_key": "synthetic-no-cloud-key",
                "session_only": True,
            }
        ]
        cfg["roles"]["embedding"] = {
            "connection": "local-fixture",
            "model": "synthetic-hash-8",
        }
        cfg["roles"]["main"] = {
            "connection": "local-fixture",
            "model": "synthetic-unused-chat",
        }
        cfg["chat_models"] = [
            {
                "id": "synthetic-unused",
                "name": "Synthetic unused chat",
                "connection": "local-fixture",
                "model": "synthetic-unused-chat",
            }
        ]
        rt.settings.save(cfg)
        rt.registry.authorize([{"library_id": 1}], True)
        records = [
            dict(
                library_id=1,
                attachment_key="MAC" + str(i),
                item_key="ITEM" + str(i),
                title=name,
                path=str(fixtures / (name + ".pdf")),
                collections=["MAC-TEST"],
            )
            for i, name in enumerate(["native-table", "scan"])
        ]
        rt.registry.reconcile(records)
        check("paused queue does not claim PDF", rt.registry.claim(False) is None)
        rt.worker.control("pdf", False)
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            snap = rt.registry.snapshot({"mode": "all"})
            if snap["coverage"].get("lexical_ready") == 2:
                break
            time.sleep(0.4)
        check(
            "real PDF queue parses both documents",
            snap["coverage"].get("lexical_ready") == 2,
            coverage=snap["coverage"],
            states=[
                {"status": r["status"], "reason": r.get("reason")}
                for r in rt.registry.rows()
            ],
        )
        check("paused vector queue sends no requests", not calls)
        scoped = ScopedRAG(rt.base_rag(), snap, registry=rt.registry)
        hits = scoped.lexical_search().search("叙事时间", 5)
        check("Chinese FTS returns real PDF content", bool(hits))
        rt.worker.control("vector", False)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            snap = rt.registry.snapshot({"mode": "all"})
            if snap["coverage"].get("vector_ready") == 2:
                break
            time.sleep(0.2)
        check(
            "real HTTP embedding adapter writes Chroma",
            snap["coverage"].get("vector_ready") == 2,
            requests=len(calls),
            texts=sum(calls),
        )
        collection = rt.base_rag().collection
        stored = collection.get(limit=1, include=["embeddings", "metadatas"])
        query = collection.query(
            query_embeddings=[list(stored["embeddings"][0])], n_results=1
        )
        check(
            "Chroma vector query returns its source",
            query["ids"][0][0] == stored["ids"][0],
        )
        chunk = rt.base_rag().get_chunk(stored["ids"][0])
        check(
            "retrieved chunk retains page and source",
            bool(chunk["pages"]) and bool(chunk["source_sha256"]),
        )
        count = collection.count()
        rt.worker.close()
        script = 'import chromadb,sys; c=chromadb.PersistentClient(path=sys.argv[1]).get_collection("zotero_literature",embedding_function=None); print(c.count())'
        r = subprocess.run(
            [sys.executable, "-c", script, str(rt.base_rag().config.chroma_path)],
            capture_output=True,
            text=True,
            check=True,
        )
        check(
            "new Python process reopens persistent Chroma",
            int(r.stdout.strip()) == count,
            vectors=count,
        )
        check(
            "plain settings contain no credential",
            "synthetic-no-cloud-key" not in rt.settings.path.read_text(),
        )
        report["passed"] = True
    finally:
        rt.worker.close()
        server.shutdown()
        server.server_close()
        atomic_json(home / "index-smoke.json", report)


if __name__ == "__main__":
    main()
