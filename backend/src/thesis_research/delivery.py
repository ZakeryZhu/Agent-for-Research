"""Durable token-bounded tool pages, preserving character offsets and full source IDs."""

import json
import uuid
import tiktoken


class Delivery:
    def __init__(self, safety):
        self.safety = safety
        self.store = safety.store
        self.task = safety.task_id
        self.enc = tiktoken.get_encoding("cl100k_base")

    def validate_cursor(self, cursor):
        key, index, offset = cursor.split(":")
        if int(index) < 0 or int(offset) < 0:
            raise ValueError("invalid_cursor")
        with self.store.connect() as conn:
            if not conn.execute(
                "SELECT 1 FROM tool_pages WHERE task_id=? AND page_id=?",
                (self.task, key),
            ).fetchone():
                raise ValueError("unknown_page")

    def new(self, payload, *, defer=False):
        page_id = uuid.uuid4().hex
        with self.store.connect() as c:
            c.execute(
                "INSERT INTO tool_pages VALUES(?,?,?)",
                (page_id, self.task, json.dumps(payload, ensure_ascii=False)),
            )
            rows = (
                payload
                if isinstance(payload, list)
                else payload.get("evidence", [])
                if isinstance(payload, dict)
                else []
            )
            for row in rows:
                if isinstance(row, dict) and row.get("chunk_id"):
                    c.execute(
                        "INSERT OR IGNORE INTO task_chunk_states VALUES(?,?,?)",
                        (self.task, row["chunk_id"], "database_read"),
                    )
                    if isinstance(payload, dict) and "evidence" in payload:
                        c.execute(
                            "INSERT OR IGNORE INTO task_chunk_states VALUES(?,?,?)",
                            (self.task, row["chunk_id"], "retrieval_hit"),
                        )
            if isinstance(payload, dict):
                for paper in payload.get("papers", []):
                    for cid in paper.get("representative_chunk_ids", []):
                        c.execute(
                            "INSERT OR IGNORE INTO task_chunk_states VALUES(?,?,?)",
                            (self.task, cid, "retrieval_hit"),
                        )
        cursor = page_id + ":0:0"
        return json.dumps({"queued_cursor": cursor}) if defer else self.page(cursor)

    def page(
        self, cursor, reread=False, *, budget=None, whole=False, seen=None, records=None
    ):
        with self.store.connect() as c:
            receipt = c.execute(
                "SELECT response FROM task_page_receipts WHERE task_id=? AND cursor=?",
                (self.task, cursor),
            ).fetchone()
        if receipt and not reread:
            old = json.loads(receipt[0])
            return json.dumps(
                {
                    "items": [],
                    "already_delivered": True,
                    "provided_ids": [
                        x.get("chunk_id", x.get("document_id")) for x in old["items"]
                    ],
                    "next_cursor": old["next_cursor"],
                    "page_complete": old["next_cursor"] is None,
                    "instruction": "该页正文已提供过；请使用已读证据回答。若确需重新精读，设置reread=true。不要重复轮询结束游标。",
                },
                ensure_ascii=False,
            )
        key, idx, offset = cursor.split(":")
        idx, offset = int(idx), int(offset)
        if idx < 0 or offset < 0:
            raise ValueError("invalid_cursor")
        with self.store.connect() as c:
            row = c.execute(
                "SELECT payload FROM tool_pages WHERE page_id=? AND task_id=?",
                (key, self.task),
            ).fetchone()
        if not row:
            raise ValueError("unknown_page")
        payload = json.loads(row[0])
        meta = {}
        if isinstance(payload, list):
            items = payload
        elif isinstance(payload, dict) and any(
            field in payload for field in ("papers", "evidence", "table_rows")
        ):
            field = next(
                field
                for field in ("papers", "evidence", "table_rows")
                if field in payload
            )
            items = payload[field]
            meta = {k: v for k, v in payload.items() if k != field}
        else:
            items = [payload]
        output = []
        budget = self.safety.config.tool_text_budget if budget is None else budget
        seen = set() if seen is None else seen
        omitted_duplicates = []

        def size(x):
            return self.safety.estimator.count(json.dumps(x, ensure_ascii=False))

        while idx < len(items):
            source = items[idx]
            if not isinstance(source, dict):
                source = {"value": source}
            text = source.get("text", source.get("normalized_text"))
            item = {
                k: v
                for k, v in source.items()
                if k
                not in {
                    "normalized_text",
                    "raw_text",
                    "source_fragments",
                    "bboxes",
                    "embedding_text",
                    "text",
                }
            }
            if (
                whole
                and source.get("chunk_id")
                and text is not None
                and "cells" not in source
            ):
                item = {
                    k: source[k]
                    for k in (
                        "chunk_id",
                        "document_id",
                        "pages",
                        "table_id",
                        "image_id",
                    )
                    if k in source
                }
            if source.get("chunk_id"):
                with self.store.connect() as c:
                    prior = c.execute(
                        "SELECT start,end FROM task_deliveries WHERE task_id=? AND chunk_id=? ORDER BY start",
                        (self.task, source["chunk_id"]),
                    ).fetchall()
                covered = 0
                for a, b in prior:
                    if a > covered:
                        break
                    covered = max(covered, b)
                if not whole:
                    item["previously_provided_characters"] = covered
                key_span = (
                    (source["chunk_id"], offset, len(text))
                    if text is not None
                    else None
                )
                if (
                    whole
                    and key_span
                    and text is not None
                    and (key_span in seen or (not reread and covered >= len(text)))
                ):
                    omitted_duplicates.append(source["chunk_id"])
                    idx += 1
                    offset = 0
                    continue
                if whole and key_span and not reread and offset < covered:
                    offset = covered
                if text is not None and covered >= len(text):
                    item["reuse_notice"] = (
                        "本任务已经完整提供过此Chunk，请优先复用；本次按请求再次展示以便精读。"
                    )
            if text is None:
                if size(meta) + size(output + [item]) + 350 > budget:
                    if not output and not whole:
                        raise ValueError("metadata_item_exceeds_page_budget")
                    break
                output.append(item)
                idx += 1
                offset = 0
                continue
            trial = item | {
                "text": text[offset:],
                "text_range": [offset, len(text)],
                "text_length": len(text),
                "complete_chunk": offset == 0,
            }
            if whole and size(meta) + size(output + [trial]) + 350 > budget:
                if output or size(trial) <= max(
                    512, min(2000, self.safety.config.input_target_tokens // 4)
                ):
                    break
            low, high = 0, len(text) - offset
            while low < high:
                mid = (low + high + 1) // 2
                trial = item | {
                    "text": text[offset : offset + mid],
                    "text_range": [offset, offset + mid],
                    "text_length": len(text),
                }
                if size(meta) + size(output + [trial]) + 350 <= budget:
                    low = mid
                else:
                    high = mid - 1
            if low == 0 and text:
                if not output and not whole:
                    raise ValueError("source_metadata_exceeds_page_budget")
                break
            end = offset + low
            output.append(
                item
                | {
                    "text": text[offset:end],
                    "text_range": [offset, end],
                    "text_length": len(text),
                    "complete_chunk": offset == 0 and end == len(text),
                }
            )
            if source.get("chunk_id"):
                seen.add((source["chunk_id"], offset, end))
            if end < len(text):
                offset = end
                break
            idx += 1
            offset = 0
        next_cursor = f"{key}:{idx}:{offset}" if idx < len(items) else None
        keep_meta = output or not whole or (not items and size(meta) + 350 <= budget)
        return json.dumps(
            {
                "items": output,
                "meta": meta if keep_meta else {},
                "cursor": cursor,
                "next_cursor": next_cursor,
                "remaining_items": len(items) - idx,
                "deferred_reason": "shared_input_budget" if next_cursor else None,
                "omitted_duplicates": omitted_duplicates,
                "page_complete": next_cursor is None,
                "continuation_tool": "read_tool_page" if next_cursor else None,
            },
            ensure_ascii=False,
        )

    def ledger(self, rag, budget=1400):
        entries = []
        ids = self.store.read_ids(self.task)
        for cid in reversed(ids):
            row = rag.get_chunk(cid)
            if not row:
                continue
            entry = {
                "chunk_id": cid,
                "document": row["document_name"],
                "pages": row["pages"],
                "excerpt": row.get("normalized_text", row.get("text", ""))[:65],
            }
            if (
                len(self.enc.encode(json.dumps(entries + [entry], ensure_ascii=False)))
                > budget
            ):
                break
            entries.append(entry)
        return json.dumps(
            {
                "already_provided": entries,
                "other_provided_count": len(ids) - len(entries),
                "instruction": "这些正文已经提供过。优先复用，只有论证缺口才再读；每篇先用少量相关段落确认研究现象，无需为盘点而通读全文。",
            },
            ensure_ascii=False,
        )

    def delivered(self, messages, *, records=None, tool_names=None):
        for message in messages:
            if message.type != "tool" or not isinstance(message.content, str):
                continue
            try:
                payload = json.loads(message.content)
                rows = payload.get("items", [])
            except (ValueError, AttributeError):
                continue
            if payload.get("cursor") and rows:
                with self.store.connect() as c:
                    c.execute(
                        "INSERT OR IGNORE INTO task_page_receipts VALUES(?,?,?)",
                        (self.task, payload["cursor"], message.content),
                    )
            genuinely_new = any(
                r.get("chunk_id")
                and r.get("text_range")
                and r.get("text")
                and records is not None
                and not records.provided(r["chunk_id"], *r["text_range"])
                for r in rows
            )
            if genuinely_new and records is not None:
                with self.store.connect() as c:
                    c.execute(
                        "INSERT OR IGNORE INTO task_review_progress VALUES(?,?)",
                        (self.task, message.tool_call_id),
                    )
            for row in rows:
                cid = row.get("chunk_id")
                span = row.get("text_range")
                if not cid or span is None or span[0] >= span[1]:
                    continue
                with self.store.connect() as c:
                    c.execute(
                        "INSERT OR IGNORE INTO task_deliveries VALUES(?,?,?,?,?)",
                        (self.task, cid, *span, int(row.get("complete_chunk", False))),
                    )
                    c.execute(
                        "INSERT OR IGNORE INTO task_chunk_states VALUES(?,?,?)",
                        (self.task, cid, "model_provided"),
                    )
                    if message.name in {
                        "paper_read",
                        "get_document_chunks",
                    } and payload.get("coverage"):
                        c.execute(
                            "INSERT OR IGNORE INTO task_chunk_states VALUES(?,?,?)",
                            (self.task, cid, "citable_excerpt"),
                        )
                    spans = c.execute(
                        "SELECT start,end FROM task_deliveries WHERE task_id=? AND chunk_id=? ORDER BY start",
                        (self.task, cid),
                    ).fetchall()
                end = 0
                for a, b in spans:
                    if a > end:
                        break
                    end = max(end, b)
                if end >= row["text_length"]:
                    self.store.record_read(self.task, cid)
            if records is not None:
                records.confirm(
                    message.tool_call_id,
                    (tool_names or {}).get(message.tool_call_id, message.name),
                    rows,
                )

    def assembled(self, messages):
        with self.store.connect() as conn:
            for message in messages:
                if not isinstance(message.content, str):
                    continue
                try:
                    rows = json.loads(message.content).get("items", [])
                except (ValueError, AttributeError):
                    continue
                for row in rows:
                    if row.get("chunk_id") and row.get("text_range"):
                        conn.execute(
                            "INSERT OR IGNORE INTO task_chunk_states VALUES(?,?,'model_assembled')",
                            (self.task, row["chunk_id"]),
                        )
