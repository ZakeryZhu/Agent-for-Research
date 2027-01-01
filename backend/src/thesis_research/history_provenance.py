"""Historical citation provenance, deliberately separate from raw-body delivery.

A saved, audited conclusion can retain its citation after history compression.
It does not authorize a new quotation or count as freshly read evidence.
"""

import hashlib
import json
import re


CHUNK = re.compile(r"doc_[0-9a-f]{16}_chunk_\d{4,}")
SCHEMA = """CREATE TABLE IF NOT EXISTS task_history_citations (
 task_id TEXT NOT NULL, citing_task_id TEXT NOT NULL, source_task_id TEXT NOT NULL,
 chunk_id TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL, text_hash TEXT NOT NULL,
 PRIMARY KEY(task_id,citing_task_id,source_task_id,chunk_id,start,end)
);"""


def _ids(references):
    return {
        cid
        for row in references
        for cid in row.get("chunk_ids", [])
        if isinstance(cid, str)
    }


def historical_citations(
    store, conversation_id, task_id, rag, *, turns=None, summaries=()
):
    """Recover only audited references backed by an original tool receipt.

    References, source bodies and receipts must be from earlier tasks in this
    conversation. A summary/model mentioning an ID alone is never sufficient.
    ``rag`` performs the current task's authorization and version checks.
    """
    if not conversation_id or rag is None:
        return []
    with store.connect() as db:
        tables = {
            r[0]
            for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if not {"conversation_context_turns", "task_deliveries"} <= tables:
            return []
        if not db.execute(
            "SELECT 1 FROM research_tasks WHERE task_id=? AND conversation_id=?",
            (task_id, conversation_id),
        ).fetchone():
            return []
        earlier = [
            dict(r)
            for r in db.execute(
                """SELECT c.* FROM conversation_context_turns c
            JOIN research_tasks t ON t.task_id=c.task_id
            WHERE (c.conversation_id=? OR c.task_id IN
                (SELECT task_id FROM inherited_tasks WHERE conversation_id=?))
            AND t.rowid<(SELECT rowid FROM research_tasks WHERE task_id=?)
            ORDER BY c.ordinal,c.task_id""",
                (conversation_id, conversation_id, task_id),
            )
        ]
        if turns is not None:
            allowed = {t["task_id"] for t in turns}
            earlier = [t for t in earlier if t["task_id"] in allowed]
        deliveries, legacy_pages = {}, {}
        for turn in earlier:
            deliveries[turn["task_id"]] = {}
            for cid, start, end in db.execute(
                "SELECT chunk_id,start,end FROM task_deliveries WHERE task_id=?",
                (turn["task_id"],),
            ):
                deliveries[turn["task_id"]].setdefault(cid, []).append((start, end))
            # Before append-only history, raw pages were persisted here rather
            # than in conversation tool messages. A cached page alone still
            # needs a matching successful task_deliveries receipt below.
            if "task_page_receipts" in tables:
                legacy_pages[turn["task_id"]] = [
                    r[0]
                    for r in db.execute(
                        "SELECT response FROM task_page_receipts WHERE task_id=?",
                        (turn["task_id"],),
                    )
                ]
    covered = {s["task_id"]: s["summary"] for s in summaries}
    cited = {}
    for i, turn in enumerate(earlier):
        audited = _ids(json.loads(turn["references_json"] or "[]"))
        # Only sources actually retained in the visible historical conclusion.
        visible = (
            _ids(covered[turn["task_id"]].get("references", []))
            if turn["task_id"] in covered
            else set(CHUNK.findall(turn["answer"] or ""))
        )
        for cid in audited & visible:
            cited.setdefault(cid, []).append((i, turn["task_id"]))
    result, sources = set(), {}
    for i, turn in enumerate(earlier):
        payloads = [
            m.get("data", {}).get("content")
            for m in json.loads(turn["original_messages_json"] or "[]")
            if m.get("type") == "tool"
        ]
        payloads.extend(legacy_pages.get(turn["task_id"], []))
        for raw in payloads:
            try:
                payload = json.loads(raw)
            except (ValueError, TypeError):
                continue
            for row in payload.get("items", []) if isinstance(payload, dict) else []:
                if not isinstance(row, dict):
                    continue
                cid, body, span = (
                    row.get("chunk_id"),
                    row.get("text"),
                    row.get("text_range"),
                )
                if (
                    cid not in cited
                    or not isinstance(body, str)
                    or not body
                    or not isinstance(span, list)
                    or len(span) != 2
                ):
                    continue
                a, b = span
                if not all(type(n) is int for n in span) or not 0 <= a < b:
                    continue
                if not any(
                    x <= a < b <= y for x, y in deliveries[turn["task_id"]].get(cid, [])
                ):
                    continue
                if cid not in sources:
                    sources[cid] = rag.get_chunk(cid)
                source = sources[cid]
                if not source or source.get("normalized_text", "")[a:b] != body:
                    continue
                digest = hashlib.sha256(body.encode()).hexdigest()
                for cited_order, citing_task in cited[cid]:
                    if i <= cited_order:
                        result.add(
                            (task_id, citing_task, turn["task_id"], cid, a, b, digest)
                        )
    return sorted(result)


def verified_citations(store, task_id, rag, *, resumed_receipts=()):
    """Recheck scope/content before accepting a persisted citation association."""
    with store.connect() as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='task_history_citations'"
        ).fetchone():
            return {}
        rows = db.execute(
            """SELECT h.* FROM task_history_citations h
            JOIN research_tasks t ON t.task_id=h.task_id
            JOIN research_tasks c ON c.task_id=h.citing_task_id AND (c.conversation_id=t.conversation_id
                OR c.task_id IN (SELECT task_id FROM inherited_tasks WHERE conversation_id=t.conversation_id)) AND c.rowid<t.rowid
            JOIN research_tasks s ON s.task_id=h.source_task_id AND (s.conversation_id=t.conversation_id
                OR s.task_id IN (SELECT task_id FROM inherited_tasks WHERE conversation_id=t.conversation_id)) AND s.rowid<=c.rowid
            WHERE h.task_id=? AND EXISTS(SELECT 1 FROM task_deliveries d WHERE d.task_id=h.source_task_id
                AND d.chunk_id=h.chunk_id AND d.start<=h.start AND d.end>=h.end)""",
            (task_id,),
        ).fetchall()
    result, sources = {}, {}
    # Native clients may first cite a previously delivered passage now.
    # Preserve the original citing turn when the citation was already audited.
    for receipt in (*resumed_receipts, *rows):
        cid = receipt["chunk_id"]
        if cid not in sources:
            sources[cid] = rag.get_chunk(cid)
        row = sources[cid]
        text = row.get("normalized_text", "") if row else ""
        if (
            0 <= receipt["start"] < receipt["end"] <= len(text)
            and hashlib.sha256(
                text[receipt["start"] : receipt["end"]].encode()
            ).hexdigest()
            == receipt["text_hash"]
        ):
            result[cid] = {
                "source": row,
                "source_task_id": receipt["source_task_id"],
                "citing_task_id": receipt["citing_task_id"],
            }
    return result


def recover_display(store, task, text, rag):
    """Repair legacy audit markers in presentation, never rewrite saved prose.

    The archived model answer must match the saved answer exactly except for
    machine citation substitution. Only references with original receipts can
    be restored. No missing or edited answer is reconstructed by a model.
    """
    if "[未核实 Chunk ID]" not in (text or "") or not rag:
        return text, []
    with store.connect() as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='conversation_context_turns'"
        ).fetchone():
            return text, []
        saved = db.execute(
            "SELECT original_messages_json FROM conversation_context_turns WHERE task_id=? AND conversation_id=?",
            (task["task_id"], task.get("conversation_id")),
        ).fetchone()
    if not saved:
        return text, []
    normalize = lambda value: CHUNK.sub("[未核实 Chunk ID]", value).strip()
    candidate = None
    for message in reversed(json.loads(saved[0])):
        if message.get("type") not in {"ai", "AIMessageChunk"}:
            continue
        raw = message.get("data", {}).get("content")
        if not isinstance(raw, str):
            continue
        raw = re.sub(r"^RESEARCH_(?:COMPLETE|STALLED):\s*", "", raw).strip()
        if normalize(raw) == normalize(text):
            candidate = raw
            break
    if candidate is None:
        return text, []
    receipts = historical_citations(
        store, task.get("conversation_id"), task["task_id"], rag
    )
    by_id = {r[3]: r for r in receipts}
    references = []
    for cid in dict.fromkeys(CHUNK.findall(candidate)):
        # Already valid citations in the saved answer keep their original
        # handling; this function repairs only IDs destroyed by the old audit.
        if cid in text:
            continue
        source = rag.get_chunk(cid) if cid in by_id else None
        if not source:
            candidate = candidate.replace(cid, "[未核实 Chunk ID]")
            continue
        references.append(
            {
                "chunk_id": cid,
                "document_name": source["document_name"],
                "pages": source.get("pages", []),
                "source_path": source.get("source_path"),
                "text": source["normalized_text"],
                "verification": "historical_citation",
                "source_task_id": by_id[cid][2],
                "citing_task_id": by_id[cid][1],
            }
        )
    return candidate, references
