"""Offline, copy-only recovery for superseded OCR editions. Standard library only."""

import argparse
import json
import os
import re
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING or __package__:
    from .metadata import SCHEMA, ensure_fts
else:  # Run directly with the bundled isolated Python without importing the RAG service.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from metadata import SCHEMA, ensure_fts

DOC = re.compile(rb"doc_[0-9a-f]{16}")
TABLES = ("documents", "chunks", "document_tables", "document_images", "ingestion_jobs")
FTS = ("plugin_fts", "plugin_fts_commits")


def readonly(path):
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    db.text_factory = bytes
    return closing(db)


def referenced(db, refs):
    # Includes snapshots, evidence, chat/client history and binary checkpoints.
    # Chunk, image and table IDs also start with their complete document ID.
    for (table,) in db.execute(
        "SELECT name FROM pragma_table_list WHERE schema='main' AND type='table' AND name NOT LIKE 'sqlite_%'"
    ):
        name = table.decode().replace('"', '""')
        for row in db.execute(f'SELECT * FROM "{name}"'):
            for cell in row:
                if isinstance(cell, bytes):
                    refs.update(match.decode() for match in DOC.findall(cell))


def protections(profile):
    refs = set()
    eligible = set()
    with readonly(profile / "sources.sqlite3") as db:
        for path, digest, doc, info in db.execute(
            """SELECT path,sha256,text_id,text_info FROM attachments
               WHERE active=1 AND text_id=document_id AND text_id IS NOT NULL"""
        ):
            data = json.loads(info or b"{}")
            if data.get("structured_pages") and data.get("pending_pages") == []:
                eligible.add((path, digest, doc))
        if db.execute(
            "SELECT 1 FROM enhancement_jobs WHERE status='running' LIMIT 1"
        ).fetchone():
            raise ValueError("OCR work is unfinished. Let it finish and close Zotero.")
        referenced(db, refs)
    with readonly(profile / "research.sqlite3") as db:
        if db.execute(
            "SELECT 1 FROM research_tasks WHERE status='running' LIMIT 1"
        ).fetchone():
            raise ValueError("Finish running research tasks and close Zotero first.")
        referenced(db, refs)
    for path in profile.glob("*.sqlite3"):
        if path.name not in ("sources.sqlite3", "research.sqlite3"):
            with readonly(path) as db:
                referenced(db, refs)
    with readonly(profile / "corpus/chroma/chroma.sqlite3") as db:
        for sql in (
            "SELECT embedding_id FROM embeddings",
            "SELECT string_value FROM embedding_metadata WHERE key='document_id'",
            "SELECT id FROM embeddings_queue",
        ):
            for (value,) in db.execute(sql):
                refs.update(m.decode() for m in DOC.findall(value or b""))
    return refs, eligible


def candidates(profile, path):
    refs, eligible = protections(profile)
    with readonly(path) as db:
        tables = {
            n.decode()
            for (n,) in db.execute(
                "SELECT name FROM pragma_table_list WHERE schema='main' AND type IN ('table','virtual') AND name NOT LIKE 'sqlite_%'"
            )
        }
        if tables not in (set(TABLES), set(TABLES + FTS)):
            raise ValueError("Unsupported index schema. No copy created.")
        refs.update(
            d.decode() for (d,) in db.execute("SELECT document_id FROM ingestion_jobs")
        )
        rows = db.execute(
            """SELECT rowid,source_path,source_sha256,document_id,chunk_count
               FROM documents WHERE status='ready' ORDER BY rowid"""
        ).fetchall()
    # Require a complete, newer edition of the same attachment content. Never
    # rank by size, or infer which edition is current from the path or hash.
    latest = {}
    for seq, source, digest, doc, count in rows:
        if count and (source, digest, doc) in eligible:
            latest[source, digest] = seq
    return {
        doc.decode(): count
        for seq, source, digest, doc, count in rows
        if DOC.fullmatch(doc)
        and doc.decode() not in refs
        and seq < latest.get((source, digest), 0)
    }, "plugin_fts" in tables


def copy_index(src, dest, excluded, fts):
    with closing(sqlite3.connect(dest.as_uri(), uri=True)) as db:
        db.executescript(SCHEMA)
        db.execute("PRAGMA journal_mode=DELETE")
        db.execute("ATTACH DATABASE ? AS old", (src.as_uri() + "?mode=ro",))
        if fts:
            ensure_fts(db)
        db.execute("CREATE TEMP TABLE omit(id TEXT PRIMARY KEY)")
        db.executemany("INSERT INTO omit VALUES (?)", ((d,) for d in excluded))
        for table in TABLES + (FTS if fts else ()):
            fields = [row[1] for row in db.execute(f"PRAGMA table_info({table})")]
            if set(fields) != {
                row[1] for row in db.execute(f"PRAGMA old.table_info({table})")
            }:
                raise ValueError(f"Unsupported columns in {table}.")
            columns = ",".join(fields)
            # Keep fragment payloads and primary keys byte-for-byte. Rebuild
            # only the FTS virtual table, never copy any of its shadow tables.
            db.execute(
                f"INSERT INTO {table} ({columns}) SELECT {columns} FROM old.{table} "
                "WHERE document_id NOT IN (SELECT id FROM omit)"
            )
        before = db.execute("SELECT count(*) FROM old.documents").fetchone()[0]
        after = db.execute("SELECT count(*) FROM documents").fetchone()[0]
        if after + len(excluded) != before:
            raise ValueError("Document count mismatch.")
        if db.execute(
            """SELECT 1 FROM documents d WHERE chunk_count !=
               (SELECT count(*) FROM chunks c WHERE c.document_id=d.document_id) LIMIT 1"""
        ).fetchone():
            raise ValueError("Incomplete document in output.")
        if fts:
            db.execute("INSERT INTO plugin_fts(plugin_fts) VALUES('integrity-check')")
            if db.execute(
                """SELECT 1 FROM plugin_fts f LEFT JOIN chunks c USING(chunk_id,document_id)
                   WHERE c.chunk_id IS NULL LIMIT 1"""
            ).fetchone():
                raise ValueError("Dangling keyword search entry.")
            if db.execute(
                """SELECT 1 FROM plugin_fts_commits c LEFT JOIN documents d USING(document_id)
                   LEFT JOIN (SELECT document_id,count(*) n FROM plugin_fts GROUP BY document_id) f
                   USING(document_id) WHERE d.document_id IS NULL OR COALESCE(f.n,0)!=d.chunk_count LIMIT 1"""
            ).fetchone():
                raise ValueError("Keyword search count mismatch.")
        db.commit()
        if db.execute("PRAGMA foreign_key_check").fetchone() or db.execute(
            "PRAGMA integrity_check"
        ).fetchone() != ("ok",):
            raise ValueError("Output integrity check failed.")


def snapshot(profile):
    paths = list(profile.glob("*.sqlite3"))
    paths.extend(
        [profile / "corpus/metadata.sqlite3", profile / "corpus/chroma/chroma.sqlite3"]
    )
    files = {}
    for path in paths:
        for file in (path, Path(str(path) + "-wal"), Path(str(path) + "-journal")):
            if file.is_file():
                stat = file.stat()
                if stat.st_size:
                    files[file] = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
    return files


def recover(profile, output=None):
    profile = profile.resolve(strict=True)
    src = profile / "corpus/metadata.sqlite3"
    start = snapshot(profile)
    excluded, fts = candidates(profile, src)
    summary = {
        "index_bytes": src.stat().st_size,
        "unused_editions": len(excluded),
        "unused_chunks": sum(excluded.values()),
    }
    if snapshot(profile) != start:
        raise ValueError("Profile changed during scan. Close Zotero and retry.")
    if not output or not excluded:
        return summary
    output = output.absolute()
    if (
        output.exists()
        or output.is_symlink()
        or output.resolve().is_relative_to(profile)
    ):
        raise ValueError("Choose a new file outside the profile.")
    # A partial database must never appear at the requested destination.
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        dest = Path(tmp) / "copy.sqlite3"
        copy_index(src, dest, excluded, fts)
        if snapshot(profile) != start:
            raise ValueError("Profile changed during copy. Close Zotero and retry.")
        os.chmod(dest, 0o600)
        os.link(dest, output)  # atomic create without overwriting existing files
        summary["copy_bytes"] = output.stat().st_size
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "profile", type=Path, help="Profile directory containing sources.sqlite3"
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Create a verified copy outside the profile (default: report only)",
    )
    args = parser.parse_args()
    try:
        print(json.dumps(recover(args.profile, args.output), indent=2))
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
