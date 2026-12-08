"""Persistent task findings and ordered settlement of tool calls."""

import hashlib
import json
import re
import uuid
from typing import Any, TypedDict

from .safety import RETRIEVAL_TOOLS


class QuoteValidationError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _quote_format(text):
    """Comparison only; retain original character offsets, punctuation and word boundaries.

    U+0082 renders as a comma in the inspected PDF (pages 1 and 3). The user
    explicitly authorized treating this encoding artifact as whitespace for
    matching. Ordinary commas and all other control characters stay unchanged.
    """
    chars, offsets = [], []
    for index, char in enumerate(text):
        char = " " if char in " \t\r\n\u00a0\u3000\u0082" else char
        if char == " " and chars and chars[-1] == " ":
            offsets[-1] = (offsets[-1][0], index + 1)
        else:
            chars.append(char)
            offsets.append((index, index + 1))

    def han(char):
        return "\u3400" <= char <= "\u9fff" or "\U00020000" <= char <= "\U0003134f"

    punctuation = "，。、；：！？（）《》“”‘’【】"
    kept = [
        i
        for i, char in enumerate(chars)
        if not (
            char == " "
            and (
                i == 0
                or i == len(chars) - 1
                or (han(chars[i - 1]) and han(chars[i + 1]))
                or chars[i - 1] in punctuation
                or chars[i + 1] in punctuation
            )
        )
    ]
    return "".join(chars[i] for i in kept), [offsets[i] for i in kept]


def _match_quote(text, ranges, quote):
    if not isinstance(quote, str) or not quote.strip():
        raise QuoteValidationError("invalid_quote", "引文须为非空字符串。")
    matches = []
    for a, b in ranges:
        start = text.find(quote, a, b)
        while start >= 0:
            matches.append([start, start + len(quote)])
            start = text.find(quote, start + 1, b)
    if len(matches) == 1:
        return matches[0], "exact"
    if len(matches) > 1:
        raise QuoteValidationError(
            "ambiguous_quote", "引文在已交付范围内出现多次，请补充连续原文以唯一定位。"
        )
    normalized, _ = _quote_format(quote)
    if not normalized:
        raise QuoteValidationError("invalid_quote", "引文规范化后没有可校验的文字。")
    for a, b in ranges:
        original, offsets = _quote_format(text[a:b])
        start = original.find(normalized)
        while start >= 0:
            matches.append(
                [a + offsets[start][0], a + offsets[start + len(normalized) - 1][1]]
            )
            start = original.find(normalized, start + 1)
    if len(matches) > 1:
        raise QuoteValidationError(
            "ambiguous_quote", "格式规范化后存在多个匹配位置，请补充连续原文。"
        )
    if not matches:
        raise QuoteValidationError(
            "quote_mismatch",
            "严格匹配及保守格式匹配均失败：引文有文字、标点差异，或超出已交付范围。",
        )
    return matches[0], "format_normalized"


class ResearchSnapshot(TypedDict):
    version: int
    findings: dict[str, Any]
    issues: dict[str, Any]
    coverage: dict[str, Any]


class ResearchRecords:
    def __init__(self, safety, rag):
        self.safety, self.rag = safety, rag
        self.store, self.task = safety.store, safety.task_id
        with self.store.connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS task_research_records(
                    task_id TEXT PRIMARY KEY, version INTEGER NOT NULL, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS task_research_revisions(
                    task_id TEXT, version INTEGER, payload TEXT, PRIMARY KEY(task_id, version));
                CREATE TABLE IF NOT EXISTS task_tool_reviews(
                    ordinal INTEGER PRIMARY KEY, task_id TEXT, call_id TEXT, tool TEXT,
                    ranges_json TEXT, outcome TEXT, UNIQUE(task_id, call_id));
                CREATE TABLE IF NOT EXISTS task_known_sources(
                    task_id TEXT, source_id TEXT, PRIMARY KEY(task_id, source_id));
                CREATE TABLE IF NOT EXISTS task_plan_allocations(
                    task_id TEXT, plan_id TEXT, document_id TEXT, count INTEGER,
                    PRIMARY KEY(task_id, plan_id, document_id));
                CREATE TABLE IF NOT EXISTS task_tool_results(
                    task_id TEXT, call_id TEXT, content TEXT, succeeded INTEGER,
                    PRIMARY KEY(task_id, call_id));
                CREATE TABLE IF NOT EXISTS task_source_reviews(
                    task_id TEXT, call_id TEXT, chunk_id TEXT, start INTEGER, end INTEGER,
                    outcome TEXT, PRIMARY KEY(task_id,call_id,chunk_id,start,end));
                CREATE TABLE IF NOT EXISTS task_review_progress(
                    task_id TEXT, call_id TEXT, PRIMARY KEY(task_id,call_id));
                CREATE TABLE IF NOT EXISTS task_progress_settled(
                    task_id TEXT, call_id TEXT, PRIMARY KEY(task_id,call_id));
                CREATE TABLE IF NOT EXISTS task_issue_attempts(
                    task_id TEXT, call_id TEXT, issue_id TEXT, strategy TEXT,
                    PRIMARY KEY(task_id,call_id));
            """)

    def snapshot(self) -> ResearchSnapshot:
        with self.store.connect() as conn:
            row = conn.execute(
                "SELECT version,payload FROM task_research_records WHERE task_id=?",
                (self.task,),
            ).fetchone()
        if row:
            payload = json.loads(row[1])
            return {
                "version": row[0],
                "findings": payload["findings"],
                "issues": payload["issues"],
                "coverage": payload["coverage"],
            }
        return {"version": 0, "findings": {}, "issues": {}, "coverage": {}}

    def know(self, ids):
        with self.store.connect() as conn:
            conn.executemany(
                "INSERT OR IGNORE INTO task_known_sources VALUES(?,?)",
                [(self.task, value) for value in ids if value],
            )

    def known(self, source_id):
        with self.store.connect() as conn:
            return bool(
                conn.execute(
                    "SELECT 1 FROM task_known_sources WHERE task_id=? AND source_id=?",
                    (self.task, source_id),
                ).fetchone()
            )

    def validate_plan(self, plan_id, ids, counts, paper_limit, per_paper, total):
        ids = list(dict.fromkeys(ids))
        if (
            not plan_id
            or not 0 <= paper_limit <= 75
            or not 0 <= per_paper <= 5
            or not 0 <= total <= 150
        ):
            raise ValueError("证据提取须使用 discover 返回的 plan_id 和有效分配额度。")
        if (
            len(ids) > 75
            or set(counts) - set(ids)
            or any(not 0 <= v <= 5 for v in counts.values())
        ):
            raise ValueError("每篇或总片段数量超限。")
        with self.store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            catalogs = conn.execute(
                "SELECT payload FROM tool_pages WHERE task_id=? AND json_extract(payload,'$.plan_id')=?",
                (self.task, plan_id),
            ).fetchall()
            docs = {
                p["document_id"]
                for row in catalogs
                for p in json.loads(row[0]).get("papers", [])
            }
            if not docs or not set(ids) <= docs:
                raise ValueError("请使用此检索计划目录中的文献。")
            allocated = dict(
                conn.execute(
                    "SELECT document_id,count FROM task_plan_allocations WHERE task_id=? AND plan_id=?",
                    (self.task, plan_id),
                ).fetchall()
            )
            for depth in range(5):
                for doc in ids[:paper_limit]:
                    if depth < counts.get(doc, per_paper) and total:
                        allocated[doc] = allocated.get(doc, 0) + 1
                        total -= 1
            if (
                len(allocated) > 75
                or sum(allocated.values()) > 150
                or any(n > 5 for n in allocated.values())
            ):
                raise ValueError(
                    "同一检索计划的累计分配超限。可用定向检索按具体缺口补证。"
                )
            conn.executemany(
                "INSERT OR REPLACE INTO task_plan_allocations VALUES(?,?,?,?)",
                [(self.task, plan_id, doc, n) for doc, n in allocated.items()],
            )

    def register(self, call_id, tool, outcome=None):
        with self.store.connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO task_tool_reviews(task_id,call_id,tool,ranges_json,outcome) VALUES(?,?,?,'[]',?)",
                (self.task, call_id, tool, outcome),
            )

    def mark(self, call_id, outcome):
        with self.store.connect() as conn:
            conn.execute(
                "UPDATE task_tool_reviews SET outcome=? WHERE task_id=? AND call_id=? AND outcome IS NULL",
                (outcome, self.task, call_id),
            )

    def tool_result(self, call_id):
        with self.store.connect() as conn:
            row = conn.execute(
                "SELECT content,succeeded FROM task_tool_results WHERE task_id=? AND call_id=?",
                (self.task, call_id),
            ).fetchone()
        return (json.loads(row[0]), bool(row[1])) if row else None

    def save_tool_result(self, call_id, content, ok):
        # Graph checkpoints already store image blocks. Avoid a second persisted copy of the image.
        if isinstance(content, str):
            with self.store.connect() as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO task_tool_results VALUES(?,?,?,?)",
                    (
                        self.task,
                        call_id,
                        json.dumps(content, ensure_ascii=False),
                        int(ok),
                    ),
                )

    def has_body(self):
        with self.store.connect() as conn:
            return bool(
                conn.execute(
                    "SELECT 1 FROM task_deliveries WHERE task_id=? LIMIT 1",
                    (self.task,),
                ).fetchone()
            )

    def metrics(self):
        snapshot = self.snapshot()
        with self.store.connect() as conn:
            docs = {
                p["document_id"]
                for row in conn.execute(
                    "SELECT payload FROM tool_pages WHERE task_id=? AND json_type(payload,'$.papers')='array'",
                    (self.task,),
                )
                for p in json.loads(row[0])["papers"]
            }
            selected = {
                row[0]
                for row in conn.execute(
                    "SELECT DISTINCT document_id FROM task_plan_allocations WHERE task_id=?",
                    (self.task,),
                )
            }
            provided, processed = set(), set()
            for row in conn.execute(
                "SELECT ranges_json,outcome FROM task_tool_reviews WHERE task_id=?",
                (self.task,),
            ):
                for cid, _, _ in json.loads(row[0]):
                    doc = cid.rsplit("_chunk_", 1)[0]
                    provided.add(doc)
                    if row[1]:
                        processed.add(doc)
        return dict(
            discovered=len(docs),
            selected=len(selected),
            provided=len(provided),
            processed=len(processed),
            findings=sum(
                f["status"] != "rejected" for f in snapshot["findings"].values()
            ),
            open_issues=[
                i["question"]
                for i in snapshot["issues"].values()
                if i["status"] in {"open", "deferred"}
            ],
        )

    def confirm(self, call_id, tool, rows):
        ranges = [
            [r["chunk_id"], a, b]
            for r in rows
            if r.get("chunk_id") and r.get("text_range")
            for a, b in self.unreviewed_ranges(
                r["chunk_id"],
                *r["text_range"],
                include_pending=True,
                exclude_call_id=call_id,
            )
        ]
        self.know(
            [
                key
                for r in rows
                for key in (
                    r.get("chunk_id"),
                    r.get("document_id"),
                    *r.get("representative_chunk_ids", []),
                )
            ]
        )
        if tool == "historical_leads":
            self.register(call_id, tool)
        with self.store.connect() as conn:
            conn.execute(
                """UPDATE task_tool_reviews SET ranges_json=?, outcome=CASE WHEN ?='[]' THEN 'no_new_body' ELSE NULL END
                         WHERE task_id=? AND call_id=? AND outcome IS NULL""",
                (json.dumps(ranges), json.dumps(ranges), self.task, call_id),
            )

    def unreviewed_ranges(
        self, chunk_id, start, end, *, include_pending=False, exclude_call_id=None
    ):
        with self.store.connect() as conn:
            reviewed = conn.execute(
                """SELECT start,end FROM task_source_reviews
                WHERE task_id=? AND chunk_id=?
                UNION ALL
                SELECT json_extract(span.value,'$[1]'),json_extract(span.value,'$[2]')
                FROM task_tool_reviews, json_each(ranges_json) AS span
                WHERE task_id=? AND json_extract(span.value,'$[0]')=?
                AND (outcome IN ('reviewed','reviewed:progress','finding','finding:progress',
                                 'supplement','supplement:progress','insufficient','irrelevant','reread')
                     OR (? AND outcome IS NULL AND call_id!=COALESCE(?,'')))
                ORDER BY 1,2""",
                (
                    self.task,
                    chunk_id,
                    self.task,
                    chunk_id,
                    include_pending,
                    exclude_call_id,
                ),
            ).fetchall()
        gaps = []
        for a, b in reviewed:
            if a >= end:
                break
            if b <= start:
                continue
            if start < a:
                gaps.append((start, a))
            start = b
        if start < end:
            gaps.append((start, end))
        return gaps

    def pending(self):
        with self.store.connect() as conn:
            rows = conn.execute(
                """SELECT call_id, ranges_json FROM task_tool_reviews
                WHERE task_id=? AND outcome IS NULL AND ranges_json!='[]' ORDER BY ordinal""",
                (self.task,),
            )
            return {row[0]: json.loads(row[1]) for row in rows}

    def validate_purpose(self, purpose, issue_id):
        # Either a saved open issue or a concrete independent purpose is enough.
        # An invalid optional issue must not override an otherwise valid purpose.
        if (
            issue_id
            and self.snapshot()["issues"].get(issue_id, {}).get("status") == "open"
        ):
            return issue_id
        clean = re.sub(r"[\W_]+", "", purpose or "")
        if len(clean) < 8 or clean in {
            "继续核实有关问题",
            "继续看看是否相关",
            "核实更多文献证据",
        }:
            if issue_id:
                raise ValueError(
                    "issue_id 不存在或已关闭；请使用已保存的开放问题编号，或移除 issue_id 并说明具体阅读目的。"
                )
            raise ValueError("请说明本次追加阅读要核对的具体观点、术语或证据缺口。")
        return None

    def note_issue_attempt(self, issue_id, call_id, strategy):
        # Initial discovery can skip purpose validation; never link a bogus or
        # closed issue even on that path.
        if (
            not issue_id
            or self.snapshot()["issues"].get(issue_id, {}).get("status") != "open"
        ):
            return
        with self.store.connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO task_issue_attempts VALUES(?,?,?,?)",
                (self.task, call_id, issue_id, strategy),
            )

    def issue_attempts(self, issue_id, after=0):
        with self.store.connect() as conn:
            return conn.execute(
                """SELECT r.ordinal,a.strategy,r.ranges_json FROM task_issue_attempts a
                JOIN task_tool_reviews r USING(task_id,call_id)
                WHERE a.task_id=? AND a.issue_id=? AND r.ordinal>?
                AND (r.outcome IS NOT NULL OR r.ranges_json!='[]') AND COALESCE(r.outcome,'provided')!='failed'
                ORDER BY r.ordinal""",
                (self.task, issue_id, after),
            ).fetchall()

    def remaining_spans(self):
        with self.store.connect() as conn:
            done = {
                (r[0], r[1], r[2], r[3])
                for r in conn.execute(
                    "SELECT call_id,chunk_id,start,end FROM task_source_reviews WHERE task_id=?",
                    (self.task,),
                )
            }
        return [
            (call, cid, a, b)
            for call, spans in self.pending().items()
            for cid, a, b in spans
            if (call, cid, a, b) not in done
        ]

    def _provided_spans(self, cid, source):
        """Visible, verified history may support findings without a fresh read.

        Keep inherited spans in their own provenance table: they must not count
        as new body delivery or reset this task's reading-progress counters.
        """
        with self.store.connect() as conn:
            spans = [
                tuple(r)
                for r in conn.execute(
                    "SELECT start,end FROM task_deliveries WHERE task_id=? AND chunk_id=?",
                    (self.task, cid),
                )
            ]
            if (
                source
                and conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='task_history_sources'"
                ).fetchone()
            ):
                text = source.get("normalized_text", source.get("text", ""))
                inherited = conn.execute(
                    """SELECT h.start,h.end,h.text_hash FROM task_history_sources h
                    WHERE h.task_id=? AND h.chunk_id=? AND EXISTS(
                        SELECT 1 FROM task_deliveries d WHERE d.task_id=h.source_task_id
                        AND d.chunk_id=h.chunk_id AND d.start<=h.start AND d.end>=h.end)""",
                    (self.task, cid),
                )
                for start, end, digest in inherited:
                    if (
                        0 <= start < end <= len(text)
                        and hashlib.sha256(text[start:end].encode()).hexdigest()
                        == digest
                    ):
                        spans.append((start, end))
        return sorted(set(spans))

    def source_ranges(self, cid, quote=None):
        row = self.rag.get_chunk(cid)
        if not row:
            raise ValueError("未知 source_chunk_id，请使用交付正文中的 Chunk ID。")
        spans = self._provided_spans(cid, row)
        merged = []
        for a, b in spans:
            if merged and a <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            elif a < b:
                merged.append([a, b])
        if not merged:
            raise ValueError(
                "当前上下文没有实际收到此 Chunk 的正文，请先读取原文；仅有摘要不能作为原文交付记录。"
            )
        if quote is not None:
            text = row.get("normalized_text", row.get("text", ""))
            match, _ = _match_quote(text, merged, quote)
            merged = [match]
        return row, [[cid, a, b] for a, b in merged]

    def submit(self, findings=(), chunk_reviews=(), issues=()):
        result: dict[str, Any] = dict(
            accepted=[], duplicates=[], rejected=[], quote_results=[]
        )
        for group, items in (
            ("findings", findings),
            ("chunk_reviews", chunk_reviews),
            ("issues", issues),
        ):
            for index, item in enumerate(items):
                location = dict(group=group, index=index)
                try:
                    before = self.snapshot()
                    fid = None
                    iid = None
                    spans = []
                    converted = {}
                    verified_quotes, quote_results = [], []
                    if group == "findings":
                        ids = item["source_chunk_ids"]
                        quotes = item.get("quotes", {})
                        if (
                            not isinstance(ids, list)
                            or not ids
                            or any(not isinstance(cid, str) for cid in ids)
                        ):
                            raise ValueError("请提供非空 source_chunk_ids。")
                        sources = []
                        doc = None
                        source_rows = {}
                        for cid in dict.fromkeys(ids):
                            row, ranges = self.source_ranges(cid)
                            doc = doc or row["document_id"]
                            sources.extend(ranges)
                            source_rows[cid] = (row, ranges)
                        if not isinstance(quotes, dict):
                            quote_results.append(
                                dict(
                                    code="invalid_quotes",
                                    status="rejected",
                                    reason="quotes 须为 Chunk ID 到直接引文的映射。",
                                )
                            )
                            quotes = {}
                        for cid, quote in quotes.items():
                            try:
                                if cid not in source_rows:
                                    raise QuoteValidationError(
                                        "quote_source_not_listed",
                                        "引文来源不属于本条已校验的 source_chunk_ids。",
                                    )
                                row, ranges = source_rows[cid]
                                text = row.get("normalized_text", row.get("text", ""))
                                match, method = _match_quote(
                                    text, [r[1:] for r in ranges], quote
                                )
                                verified_quotes.append(
                                    dict(
                                        source_chunk_id=cid,
                                        submitted_text=quote,
                                        original_text=text[match[0] : match[1]],
                                        text_range=match,
                                        match_method=method,
                                        normalization_version="quote_format_v1",
                                    )
                                )
                                quote_results.append(
                                    dict(
                                        source_chunk_id=cid,
                                        status="verified",
                                        match_method=method,
                                        text_range=match,
                                    )
                                )
                            except QuoteValidationError as exc:
                                quote_results.append(
                                    dict(
                                        source_chunk_id=cid,
                                        status="rejected",
                                        code=exc.code,
                                        reason=str(exc),
                                    )
                                )
                        if item.get("finding_id") in before["findings"]:
                            doc = before["findings"][item["finding_id"]]["document_id"]
                        fid = self.finding_id(
                            before, doc, item["claim"], item.get("finding_id")
                        )
                        converted["findings"] = [
                            item | dict(document_id=doc, sources=sources)
                        ]
                        spans = [
                            r
                            for r in self.remaining_spans()
                            if any(
                                cid == r[1] and a < r[3] and b > r[2]
                                for cid, a, b in sources
                            )
                        ]
                    elif group == "chunk_reviews":
                        cid = item["source_chunk_id"]
                        self.source_ranges(cid)
                        if item["outcome"] not in {
                            "irrelevant",
                            "insufficient",
                            "reread",
                        }:
                            raise ValueError(
                                "outcome 须为 irrelevant、insufficient 或 reread；有发现请提交 findings。"
                            )
                        spans = [r for r in self.remaining_spans() if r[1] == cid]
                    else:
                        iid = item.get("issue_id")
                        converted["issues"] = [item]
                    self.apply(
                        converted,
                        source_reviews=spans,
                        outcome=item.get("outcome", "finding"),
                        validated_sources=True,
                        verified_quotes={fid: verified_quotes} if fid else None,
                    )
                    after = self.snapshot()
                    entry = location | ({"finding_id": fid} if fid else {})
                    if group == "issues":
                        iid = iid or next(
                            (
                                key
                                for key, value in after["issues"].items()
                                if value["question"] == item.get("question", "").strip()
                            ),
                            None,
                        )
                        if iid:
                            entry["issue_id"] = iid
                    result[
                        "accepted"
                        if spans or after["version"] != before["version"]
                        else "duplicates"
                    ].append(entry)
                    for quote_result in quote_results:
                        result["quote_results"].append(
                            location
                            | {"finding_id": fid}
                            | quote_result
                            | (
                                {
                                    "correction": "概括已保存或已存在；该引文未保存。仅修正引文时使用此 finding_id 和准确连续原文；也可省略 quotes，不必重交整批。"
                                }
                                if quote_result["status"] == "rejected"
                                else {}
                            )
                        )
                except (ValueError, TypeError, KeyError, AttributeError) as exc:
                    result["rejected"].append(
                        location
                        | dict(
                            code="invalid_" + group,
                            reason=str(exc),
                            correction="只修正该条，使用已交付的 Chunk ID、合法证据性质及范围内的准确引文。",
                        )
                    )
        result["unassessed_source_count"] = len({r[1] for r in self.remaining_spans()})
        result["instruction"] = (
            "只修正失败条目；未评价来源无需逐段补登记，可以继续阅读或作答。"
        )
        return result

    @staticmethod
    def finding_id(snapshot, doc, claim, existing=None):
        normalized = re.sub(r"[\W_]+", "", claim.casefold())
        return existing or next(
            (
                key
                for key, item in snapshot["findings"].items()
                if item["document_id"] == doc
                and re.sub(r"[\W_]+", "", item["claim"].casefold()) == normalized
            ),
            uuid.uuid5(uuid.NAMESPACE_OID, doc + ":" + normalized).hex[:12],
        )

    def apply(
        self,
        update,
        *,
        source_reviews=(),
        outcome="finding",
        validated_sources=False,
        verified_quotes=None,
    ):
        pending = self.pending()
        reviews = update.get("reviews", {})
        allowed = {"finding", "supplement", "irrelevant", "insufficient", "reread"}
        if set(reviews) - set(pending) or set(reviews.values()) - allowed:
            raise ValueError("reviews 须使用待处理 call_id 和合法处理结果。")
        saved = self.snapshot()
        version = saved["version"]
        snapshot: dict[str, Any] = {
            key: value for key, value in saved.items() if key != "version"
        }
        credited = set()
        evidence_rows = []
        previous = json.dumps(snapshot, sort_keys=True)
        for finding in update.get("findings", []):
            fid = finding.get("finding_id")
            claim = finding["claim"].strip()
            doc = finding["document_id"]
            nature = finding["nature"]
            status = finding.get("status", "open")
            if (
                not claim
                or nature
                not in {"direct_author_statement", "agent_inference", "hypothesis"}
                or status not in {"open", "supported", "revised", "rejected"}
            ):
                raise ValueError("发现的说明、性质或核查状态无效。")
            if fid and fid not in snapshot["findings"]:
                raise ValueError("更新时须使用已保存的 finding_id。")
            fid = self.finding_id(snapshot, doc, claim, fid)
            old = snapshot["findings"].get(fid, {})
            if old and old["document_id"] != doc:
                raise ValueError("发现的文献归属不能变更。")
            if (
                old
                and status in {"revised", "rejected"}
                and status != old["status"]
                and not str(finding.get("revision_reason", "")).strip()
            ):
                raise ValueError("修正或否定已有发现时须说明 revision_reason。")
            support = {tuple(r) for r in old.get("sources", [])}
            for cid, start, end in finding.get("sources", []):
                row = self.rag.get_chunk(cid)
                if (
                    not row
                    or (not validated_sources and row["document_id"] != doc)
                    or not self.provided(cid, start, end)
                ):
                    raise ValueError("来源与文献不符，或该正文范围尚未确认交付。")
                if any(c == cid and a <= start and b >= end for c, a, b in support):
                    continue
                support.add((cid, start, end))
                evidence_rows.append((cid, claim, nature))
                matched = next(
                    (
                        call
                        for call, spans in pending.items()
                        if reviews.get(call) in {"finding", "supplement"}
                        and any(c == cid and a < end and b > start for c, a, b in spans)
                    ),
                    None,
                )
                if matched:
                    credited.add(matched)
            if not support:
                raise ValueError("发现至少需要一段已确认交付的来源。")
            snapshot["findings"][fid] = dict(
                claim=claim,
                document_id=doc,
                nature=nature,
                status=status,
                gap=finding.get("gap", ""),
                sources=sorted(support),
                revision_reason=finding.get(
                    "revision_reason", old.get("revision_reason", "")
                ),
            )
            quotations = list(old.get("verified_quotes", []))
            for quotation in (verified_quotes or {}).get(fid, []):
                if not any(
                    q["source_chunk_id"] == quotation["source_chunk_id"]
                    and q["text_range"] == quotation["text_range"]
                    for q in quotations
                ):
                    quotations.append(quotation)
            if quotations:
                snapshot["findings"][fid]["verified_quotes"] = quotations
            relevance = finding.get("relevance", old.get("relevance"))
            if relevance:
                snapshot["findings"][fid]["relevance"] = str(relevance)[:600]
        for issue in update.get("issues", []):
            iid = issue.get("issue_id") or uuid.uuid4().hex[:12]
            old = snapshot["issues"].get(iid)
            if issue.get("issue_id") and not old:
                raise ValueError("未知的 issue_id。")
            old = old or {}
            question = issue.get("question", old.get("question", "")).strip()
            status = issue.get("status", old.get("status", "open"))
            importance = issue.get("importance", old.get("importance"))
            kind = issue.get("kind", old.get("kind", "evidence"))
            affects = issue.get("affects", old.get("affects", "")).strip()
            limitation = issue.get("limitation", old.get("limitation", "")).strip()
            finding_id = issue.get("finding_id", old.get("finding_id"))
            linked = snapshot["findings"].get(finding_id)
            if not question or status not in {"open", "resolved", "deferred"}:
                raise ValueError("待核查问题或状态无效。")
            if kind not in {"evidence", "existence"}:
                raise ValueError("缺口类型须为 evidence 或 existence。")
            if importance is not None and (
                importance not in {"essential", "supplementary"} or not affects
            ):
                raise ValueError(
                    "请说明该问题是 essential 或 supplementary，以及它会影响哪条结论。"
                )
            if status == "deferred" and not limitation:
                raise ValueError("延期收尾时须提供 limitation，说明证据边界。")
            if kind == "existence" and status == "resolved" and not limitation:
                raise ValueError(
                    "存在性问题须说明找到的实例及其适用范围，未查到应设为 deferred。"
                )
            if (
                old.get("status") == "deferred"
                and status == "open"
                and not str(issue.get("new_direction", "")).strip()
            ):
                raise ValueError(
                    "重新开启已延期问题时须说明具体的新查法 new_direction。"
                )
            if (
                issue.get("finding_id")
                and issue["finding_id"] not in snapshot["findings"]
            ):
                raise ValueError("待核查项关联了不存在的发现。")
            if issue.get("document_id") and not self.known(issue["document_id"]):
                raise ValueError("待核查项关联了未定位的文献。")
            if status == "resolved":
                if not linked or linked["status"] == "rejected":
                    raise ValueError("解决问题须关联已有发现。")
                if old and old["status"] == "open":
                    matched = next(
                        (
                            call
                            for call, spans in pending.items()
                            if call in reviews
                            and any(
                                c == cid and a < end and b > start
                                for c, a, b in spans
                                for cid, start, end in linked["sources"]
                            )
                        ),
                        None,
                    )
                    if matched:
                        credited.add(matched)
            if not old and any(
                item["question"] == question for item in snapshot["issues"].values()
            ):
                continue
            entry = dict(
                question=question,
                status=status,
                document_id=issue.get("document_id", old.get("document_id")),
                finding_id=finding_id,
            )
            if importance is not None:
                entry.update(importance=importance, affects=affects)
            if kind != "evidence":
                entry["kind"] = kind
            if limitation:
                entry["limitation"] = limitation
            if issue.get("new_direction") or old.get("new_direction"):
                entry["new_direction"] = (
                    issue.get("new_direction") or old["new_direction"]
                )
            if old.get("evidence_checkpoint"):
                entry["evidence_checkpoint"] = old["evidence_checkpoint"]
            if linked and linked["status"] != "rejected":
                new_sources = {tuple(s) for s in linked["sources"]} - {
                    tuple(s) for s in old.get("linked_sources", [])
                }
                advances = [
                    ordinal
                    for ordinal, _, spans in self.issue_attempts(
                        iid, old.get("evidence_checkpoint", 0)
                    )
                    if any(
                        c == cid and a < end and b > start
                        for c, a, b in json.loads(spans)
                        for cid, start, end in new_sources
                    )
                ]
                if advances:
                    entry["evidence_checkpoint"] = advances[-1]
                entry["linked_sources"] = linked["sources"]
            snapshot["issues"][iid] = entry
        for review in update.get("coverage", []):
            doc = review["document_id"]
            call = review["call_id"]
            span = tuple(review["source"])
            row = self.rag.get_chunk(span[0])
            if (
                not row
                or row["document_id"] != doc
                or call not in reviews
                or not any(
                    cid == span[0] and start <= span[1] < span[2] <= end
                    for cid, start, end in pending[call]
                )
                or review["status"] not in {"relevant", "irrelevant", "insufficient"}
            ):
                raise ValueError("候选核查需要同批已确认正文和有效状态。")
            if doc not in snapshot["coverage"] and review["status"] != "insufficient":
                credited.add(call)
            snapshot["coverage"][doc] = review
        with self.store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for cid, claim, nature in evidence_rows:
                self.store.add_evidence(self.task, cid, claim, nature, conn=conn)
                conn.execute(
                    "INSERT OR IGNORE INTO task_chunk_states VALUES(?,?,'finding_support')",
                    (self.task, cid),
                )
            if json.dumps(snapshot, sort_keys=True) != previous:
                data = json.dumps(snapshot, ensure_ascii=False)
                conn.execute(
                    "INSERT OR REPLACE INTO task_research_records VALUES(?,?,?)",
                    (self.task, version + 1, data),
                )
                conn.execute(
                    "INSERT INTO task_research_revisions VALUES(?,?,?)",
                    (self.task, version + 1, data),
                )
            for call, outcome in reviews.items():
                conn.execute(
                    "UPDATE task_tool_reviews SET outcome=? WHERE task_id=? AND call_id=? AND outcome IS NULL",
                    (
                        outcome + (":progress" if call in credited else ""),
                        self.task,
                        call,
                    ),
                )
            conn.executemany(
                "INSERT OR IGNORE INTO task_review_progress VALUES(?,?)",
                [(self.task, call) for call in credited],
            )
            for call, cid, a, b in source_reviews:
                conn.execute(
                    "INSERT OR IGNORE INTO task_source_reviews VALUES(?,?,?,?,?,?)",
                    (self.task, call, cid, a, b, outcome),
                )
            progress_call = next(
                (
                    call
                    for call, cid, a, b in source_reviews
                    if any(e[0] == cid for e in evidence_rows)
                ),
                None,
            )
            if progress_call:
                conn.execute(
                    "INSERT OR IGNORE INTO task_review_progress VALUES(?,?)",
                    (self.task, progress_call),
                )
            for call in dict.fromkeys(r[0] for r in source_reviews):
                done = {
                    tuple(r)
                    for r in conn.execute(
                        """SELECT chunk_id,start,end FROM task_source_reviews
                       WHERE task_id=? AND call_id=?""",
                        (self.task, call),
                    )
                }
                if all(tuple(span) in done for span in pending[call]):
                    progress = conn.execute(
                        "SELECT 1 FROM task_review_progress WHERE task_id=? AND call_id=?",
                        (self.task, call),
                    ).fetchone()
                    conn.execute(
                        "UPDATE task_tool_reviews SET outcome=? WHERE task_id=? AND call_id=? AND outcome IS NULL",
                        (
                            "reviewed:progress" if progress else "reviewed",
                            self.task,
                            call,
                        ),
                    )
        self.settle()

    def provided(self, cid, start, end):
        if (
            not isinstance(start, int)
            or not isinstance(end, int)
            or not 0 <= start < end
        ):
            return False
        source = self.rag.get_chunk(cid)
        if not source:
            return False
        spans = self._provided_spans(cid, source)
        for a, b in spans:
            if a > start:
                break
            start = max(start, b)
            if start >= end:
                return True
        return False

    def context(self, question, snapshot: ResearchSnapshot):
        from .retrieval import query_terms

        terms = set(query_terms(question))

        def score(item):
            return len(terms & set(query_terms(item[1]["claim"])))

        ordered = sorted(snapshot["findings"].items(), key=score, reverse=True)
        docs = set()
        first, rest = [], []
        for fid, finding in ordered:
            doc = finding["document_id"]
            (rest if doc in docs else first).append(
                (
                    fid,
                    finding
                    | {
                        "claim": finding["claim"][:600],
                        "gap": finding["gap"][:200],
                        "sources": finding["sources"][:4],
                    },
                )
            )
            docs.add(doc)
        result: ResearchSnapshot = {
            "version": snapshot["version"],
            "findings": {},
            "issues": {},
            "coverage": {},
        }
        from tiktoken import get_encoding

        enc = get_encoding("cl100k_base")
        cap = min(4500, self.safety.config.input_target_tokens // 4)

        def fit(field, key, value):
            result[field][key] = value
            if len(enc.encode(json.dumps(result, ensure_ascii=False))) > cap:
                del result[field][key]

        for iid, issue in list(snapshot["issues"].items())[:12]:
            view = {
                k: v
                for k, v in issue.items()
                if k not in {"evidence_checkpoint", "linked_sources"}
            }
            view["question"] = issue["question"][:250]
            if issue["status"] == "open":
                attempts = self.issue_attempts(iid, issue.get("evidence_checkpoint", 0))
                if attempts:
                    view["attempts_since_linked_evidence"] = len(attempts)
                    view["recent_strategies"] = list(
                        dict.fromkeys(r[1] for r in attempts[-6:])
                    )
                    if len(attempts) >= 2:
                        view["review_now"] = True
            fit("issues", iid, view)
        for fid, item in first + rest:
            source = self.rag.get_chunk(item["sources"][0][0])
            fit(
                "findings",
                fid,
                item
                | (
                    {"document_name": source["document_name"], "pages": source["pages"]}
                    if source
                    else {}
                ),
            )
        for doc, review in snapshot["coverage"].items():
            fit("coverage", doc, review["status"])
        return json.dumps(result, ensure_ascii=False)

    def audit_final(self, answer, excluded):
        missing = [
            fid
            for fid, f in self.snapshot()["findings"].items()
            if f["status"] != "rejected"
            and not any(cid in answer for cid, _, _ in f["sources"])
            and not str(excluded.get(fid, "")).strip()
        ]
        if missing:
            self.store.record_event(
                self.task,
                "研究",
                "答案覆盖待核查",
                {"unaccounted_findings": len(missing)},
            )
        return missing

    def partial(self, reason, *, display_reason=None):
        snapshot = self.snapshot()
        display_reason = display_reason or (
            "工具调用连续失败" if reason == "tool_failures" else reason
        )
        lines = [f"研究提前结束（{display_reason}）。以下为已保存的部分发现。"]
        ids = []
        nature = {
            "direct_author_statement": "作者论述",
            "agent_inference": "Agent 推论",
            "hypothesis": "待验证假设",
        }
        for finding in snapshot["findings"].values():
            if finding["status"] == "rejected":
                continue
            refs = []
            for cid, start, end in finding["sources"]:
                row = self.rag.get_chunk(cid)
                if row:
                    ids.append(cid)
                    refs.append(
                        f"{row['document_name']} · PDF 页 {', '.join(map(str, row['pages']))} · {cid}"
                    )
            if refs:
                lines.append(
                    f"- {nature[finding['nature']]} · {finding['claim']}（{'；'.join(refs)}）"
                )
                if finding["gap"]:
                    lines.append(f"  待核查：{finding['gap']}")
        if not ids:
            lines = [
                f"研究提前结束（{display_reason}）。已取得材料，但尚未整理出研究结论。"
                if self.has_body()
                else f"研究提前结束（{display_reason}）。尚未整理出研究结论。"
            ]
        if reason == "tool_failures":
            for event in reversed(self.store.events(self.task)):
                if event["phase"] != "工具" or event["action"] != "调用失败":
                    continue
                details = event.get("details") or {}
                message = str(details.get("message") or "")
                explanation = "工具调用未能完成，请查看任务记录后重试。"
                # Exception strings can contain credentials, URLs or request bodies.
                # Translate recognized browser failures; never copy raw diagnostics.
                if details.get("tool") in {
                    "search_online_papers",
                    "open_online_source",
                    "read_online_paper",
                }:
                    for markers, notice in (
                        (
                            ("此网页仍在完成上一次操作",),
                            "网页仍在完成上一次操作，请等待原网页完成操作后重试。",
                        ),
                        (
                            (
                                "浏览器操作超时",
                                "网页载入超时",
                                "网页响应超时",
                                "网页操作等待超时",
                            ),
                            "浏览器操作等待超时，请检查原网页状态后重试。",
                        ),
                        (
                            ("尚未载入完成", "网页检索按钮尚未就绪"),
                            "网页尚未载入完成，请等待原网页完成加载后重试。",
                        ),
                        (
                            ("浏览器连接已断开", "浏览器研究连接已释放"),
                            "浏览器连接已断开，请重新连接原浏览器后重试。",
                        ),
                    ):
                        if any(marker in message for marker in markers):
                            explanation = notice
                            break
                lines.insert(1, "最近一次失败原因：" + explanation)
                break
        lines.extend(
            f"- 待核查：{issue['question']}"
            + (f"（{issue['limitation']}）" if issue.get("limitation") else "")
            for issue in snapshot["issues"].values()
            if issue["status"] in {"open", "deferred"}
        )
        return "\n".join(lines) + "\nSOURCES: " + ", ".join(dict.fromkeys(ids))

    def settle(self):
        with self.store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            state = json.loads(
                conn.execute(
                    "SELECT state_json FROM task_safety WHERE task_id=?", (self.task,)
                ).fetchone()[0]
            )
            rows = conn.execute(
                """SELECT ordinal,tool,outcome,ranges_json FROM task_tool_reviews WHERE task_id=? AND ordinal>?
                                   ORDER BY ordinal""",
                (self.task, state.get("settled_tool_ordinal", 0)),
            ).fetchall()
            for ordinal, tool, outcome, ranges in rows:
                # Body delivery completes execution even if optional source evaluation
                # never occurs. Do not let an unreviewed source freeze safety counting.
                if outcome is None and ranges == "[]":
                    break
                if tool not in RETRIEVAL_TOOLS | {
                    "historical_leads",
                    "record_findings",
                }:
                    state["no_progress"] += 1
                state["settled_tool_ordinal"] = ordinal
                # Credit in execution order: a new first read must not erase
                # the later duplicate calls in the same settlement batch.
                credit = conn.execute(
                    """SELECT p.call_id FROM task_review_progress p
                    LEFT JOIN task_progress_settled s USING(task_id,call_id)
                    JOIN task_tool_reviews r USING(task_id,call_id)
                    WHERE p.task_id=? AND r.ordinal=? AND s.call_id IS NULL""",
                    (self.task, ordinal),
                ).fetchone()
                if credit:
                    state["no_progress"] = 0
                    conn.execute(
                        "INSERT OR IGNORE INTO task_progress_settled VALUES(?,?)",
                        (self.task, credit[0]),
                    )
                if state["no_progress"] >= self.safety.config.no_progress_limit:
                    break
            # New body delivery and useful sourced revisions each receive a
            # one-time credit. Replays and mere review acknowledgements do not.
            credits = conn.execute(
                """SELECT p.call_id FROM task_review_progress p
                JOIN task_tool_reviews r USING(task_id,call_id)
                LEFT JOIN task_progress_settled s USING(task_id,call_id)
                WHERE p.task_id=? AND s.call_id IS NULL AND r.ordinal<=?""",
                (self.task, state.get("settled_tool_ordinal", 0)),
            ).fetchall()
            if credits:
                state["no_progress"] = 0
                conn.executemany(
                    "INSERT INTO task_progress_settled VALUES(?,?)",
                    [(self.task, row[0]) for row in credits],
                )
            conn.execute(
                "UPDATE task_safety SET state_json=? WHERE task_id=?",
                (json.dumps(state), self.task),
            )
