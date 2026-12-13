"""Task-local reading notes written by the agent; no auxiliary model requests."""

from collections import defaultdict
import hashlib
import json
import re
from typing import Any
from .retrieval import query_terms
from .records import _match_quote


class PaperEvidence:
    def __init__(self, safety, rag, encoder):
        self.safety, self.rag, self.encoder = safety, rag, encoder
        self.store, self.task_id = safety.store, safety.task_id
        with self.store.connect() as conn:
            # Keep historical batch results readable; new reads never populate it.
            conn.execute("""CREATE TABLE IF NOT EXISTS task_paper_batches (
                task_id TEXT, document_id TEXT, batch_key TEXT, result TEXT,
                PRIMARY KEY (task_id, document_id, batch_key))""")
            conn.execute("""CREATE TABLE IF NOT EXISTS task_reading_notes (
                task_id TEXT, note_id TEXT, payload TEXT NOT NULL,
                PRIMARY KEY (task_id, note_id))""")

    def _tokens(self, value):
        return len(self.encoder.encode(json.dumps(value, ensure_ascii=False)))

    @staticmethod
    def _text(row):
        return row.get("text", row.get("normalized_text", ""))

    @staticmethod
    def _excerpt(row, start, end):
        text = PaperEvidence._text(row)
        return dict(
            chunk_id=row["chunk_id"],
            document_id=row["document_id"],
            pages=row["pages"],
            text=text[start:end],
            text_range=[start, end],
            text_length=len(text),
            complete_chunk=start == 0 and end == len(text),
        )

    def read_full(self, document_id):
        rows = [
            r
            for r in self.rag.get_document_chunks(document_id)
            if self._text(r).strip()
        ]
        if not rows:
            note = (
                self.rag.document_read_note(document_id)
                if hasattr(self.rag, "document_read_note")
                else None
            )
            raise ValueError(note["message"] if note else "尚未取得可核查正文。")
        # Delivery pages these sources against the shared request budget, and
        # only records coverage AFTER they really reached the agent's request.
        return dict(
            document_read=self.rag.document_read_note(document_id)
            if hasattr(self.rag, "document_read_note")
            else None,
            evidence=[
                dict(
                    chunk_id=r["chunk_id"],
                    document_id=r["document_id"],
                    document_name=r["document_name"],
                    pages=r["pages"],
                    text=self._text(r),
                )
                for r in rows
            ],
            reading_scope=dict(
                document_id=document_id, total_chunks=len(rows), mode="direct"
            ),
            instruction="以下按顺序提供原文，不包含额外模型分析。按需续读 next_cursor；读取后可随下一步一起保存批次 reading_notes，不是继续阅读的前置条件。",
        )

    def save_notes(self, notes, records):
        result = dict(accepted=[], duplicates=[], rejected=[])
        if not isinstance(notes, list) or len(notes) > 8:
            return dict(
                accepted=[],
                duplicates=[],
                rejected=[
                    dict(group="reading_notes", reason="每次最多提交 8 份批次笔记。")
                ],
            )
        for index, note in enumerate(notes):
            try:
                summary, ids = note["summary"], note["source_chunk_ids"]
                if (
                    not isinstance(summary, str)
                    or not summary.strip()
                    or len(summary) > 1600
                ):
                    raise ValueError("summary 须为不超过 1600 字符的阅读摘要。")
                if (
                    not isinstance(ids, list)
                    or not 1 <= len(ids) <= 40
                    or any(not isinstance(cid, str) for cid in ids)
                ):
                    raise ValueError("请关联本次任务已实际提供的 1—40 个 Chunk ID。")
                sources, by_id = [], {}
                for cid in sorted(set(ids)):
                    row, spans = records.source_ranges(cid)
                    body = self._text(row)
                    by_id[cid] = (row, spans)
                    for _, start, end in spans:
                        sources.append(
                            dict(
                                chunk_id=cid,
                                document_id=row["document_id"],
                                pages=row["pages"],
                                start=start,
                                end=end,
                                text_sha256=hashlib.sha256(body.encode()).hexdigest(),
                            )
                        )
                quotes = note.get("quotes") or {}
                if not isinstance(quotes, dict) or len(quotes) > 8:
                    raise ValueError("quotes 须为最多 8 处 Chunk ID 到原文摘录的映射。")
                excerpts = []
                for cid, quote in sorted(quotes.items()):
                    if (
                        cid not in by_id
                        or not isinstance(quote, str)
                        or len(quote) > 600
                    ):
                        raise ValueError(
                            "摘录须来自笔记关联的已读范围，单处不超过 600 字符。"
                        )
                    row, spans = by_id[cid]
                    span, _ = _match_quote(
                        self._text(row), [s[1:] for s in spans], quote
                    )
                    excerpts.append(self._excerpt(row, *span))
                payload = dict(
                    summary=summary.strip(), sources=sources, excerpts=excerpts
                )
                key = (
                    "note_"
                    + hashlib.sha256(
                        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
                    ).hexdigest()[:20]
                )
                with self.store.connect() as conn:
                    changed = conn.execute(
                        "INSERT OR IGNORE INTO task_reading_notes VALUES(?,?,?)",
                        (self.task_id, key, json.dumps(payload, ensure_ascii=False)),
                    ).rowcount
                result["accepted" if changed else "duplicates"].append(
                    dict(group="reading_notes", index=index, note_id=key)
                )
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                result["rejected"].append(
                    dict(group="reading_notes", index=index, reason=str(exc))
                )
        return result

    def saved_notes(self):
        with self.store.connect() as conn:
            rows = conn.execute(
                "SELECT note_id,payload FROM task_reading_notes WHERE task_id=? ORDER BY rowid",
                (self.task_id,),
            ).fetchall()
        result, hashes = [], {}
        for key, text in rows:
            note = json.loads(text)
            valid = True
            for source in note["sources"]:
                cid = source["chunk_id"]
                if cid not in hashes:
                    row = self.rag.get_chunk(cid)
                    hashes[cid] = (
                        hashlib.sha256(self._text(row).encode()).hexdigest()
                        if row
                        else None
                    )
                if hashes[cid] != source["text_sha256"]:
                    valid = False
                    break
            if valid:
                result.append(
                    dict(
                        note_id=key,
                        summary=note["summary"],
                        sources=[
                            {k: v for k, v in s.items() if k != "text_sha256"}
                            for s in note["sources"]
                        ],
                        excerpts=note["excerpts"],
                    )
                )
        return result

    @staticmethod
    def represented(chunk_id, start, end, context):
        spans = sorted(
            (s["start"], s["end"])
            for note in context.get("reading_notes", [])
            for s in note["sources"]
            if s["chunk_id"] == chunk_id
        )
        for a, b in spans:
            if a > start:
                return False
            start = max(start, b)
            if start >= end:
                return True
        return False

    def fit_read_result(self, result, budget):
        """Fit the main-agent response; complete batch results stay in SQLite."""
        coverage = dict(result["coverage"])
        missing = coverage.pop("missing_chunk_ids")
        coverage.update(missing_count=len(missing), missing_chunk_ids=missing[:12])
        fitted: dict[str, Any] = dict(coverage=coverage, digests=[], items=[])
        if result.get("instruction"):
            fitted["instruction"] = result["instruction"]
        if self._tokens(fitted) > budget:
            return {
                "error": "evidence_context_limit",
                "message": "全文分析成果已保存，将按剩余输入预算提供。",
            }
        for field in ("digests", "items"):
            allowance = (
                min(budget, max(self._tokens(fitted), budget // 2))
                if field == "digests"
                else budget
            )
            for item in result[field]:
                fitted[field].append(item)
                if self._tokens(fitted) > allowance:
                    fitted[field].pop()
        return fitted

    def context(self, question, budget, current_rows, current_batches):
        """Build per-paper excerpts from confirmed delivery ranges, round-robin by paper."""
        if budget <= 0:
            return {}
        current = defaultdict(list)
        for row in current_rows:
            if row.get("chunk_id") and row.get("text_range"):
                current[row["chunk_id"]].append(row["text_range"])
        with self.store.connect() as conn:
            spans = conn.execute(
                "SELECT chunk_id,start,end FROM task_deliveries WHERE task_id=? ORDER BY chunk_id,start,end DESC",
                (self.task_id,),
            ).fetchall()
            batch_notes = conn.execute(
                "SELECT document_id,result FROM task_paper_batches WHERE task_id=? ORDER BY rowid",
                (self.task_id,),
            ).fetchall()
        notes = []
        reading_notes = []
        for note in self.saved_notes():
            if all(
                any(
                    a <= s["start"] and b >= s["end"] for a, b in current[s["chunk_id"]]
                )
                for s in note["sources"]
            ):
                continue
            if self._tokens(reading_notes + [note]) <= budget * 2 // 3:
                reading_notes.append(note)
        for document_id, payload in batch_notes:
            batch = json.loads(payload)
            if (document_id, batch["batch"]) in current_batches:
                continue
            note = dict(
                document_id=document_id, batch=batch["batch"], digest=batch["digest"]
            )
            if (
                self._tokens(reading_notes) + self._tokens(notes + [note])
                <= budget * 2 // 3
            ):
                notes.append(note)
        papers = defaultdict(list)
        terms = set(query_terms(question))
        previous_id = None
        previous_end = 0
        for cid, start, end in spans:
            if cid == previous_id and end <= previous_end:
                continue
            previous_id, previous_end = cid, end
            if any(a <= start and b >= end for a, b in current[cid]):
                continue
            row = self.rag.get_chunk(cid)
            if not row:
                continue
            text = self._text(row)[start:end]
            candidates = list(re.finditer(r"[^。！？；\n]+[。！？；]?", text))
            if not candidates:
                continue
            chosen = max(
                candidates, key=lambda m: sum(term in m[0].casefold() for term in terms)
            )
            a, b = (
                start + chosen.start(),
                start + min(chosen.end(), chosen.start() + 180),
            )
            if any(left <= a and right >= b for left, right in current[cid]):
                continue
            excerpt = self._excerpt(row, a, b)
            item: dict[str, Any] = {
                k: excerpt[k] for k in ("chunk_id", "pages", "text_range", "text")
            }
            item["document_name"] = row["document_name"]
            item["reading_state"] = "program_excerpt_not_model_summary"
            papers[row["document_id"]].append(
                (sum(term in item["text"].casefold() for term in terms), item)
            )
        for entries in papers.values():
            entries.sort(key=lambda pair: pair[0], reverse=True)
        selected, used = [], self._tokens(notes) + self._tokens(reading_notes) + 40
        for depth in range(min(6, max(map(len, papers.values()), default=0))):
            for entries in papers.values():
                if depth >= len(entries):
                    continue
                item = entries[depth][1]
                cost = self._tokens(item) + 2
                if used + cost <= budget:
                    selected.append(item)
                    used += cost
        return (
            {"reading_notes": reading_notes, "batch_notes": notes, "excerpts": selected}
            if reading_notes or notes or selected
            else {}
        )
