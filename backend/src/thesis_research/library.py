from __future__ import annotations
import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from langchain_core.messages import HumanMessage, SystemMessage
from .chat_model import ChatOpenAI
from .retrieval import LocalLexicalSearch, RetrievalAdapter
from .safety import FinalizeRequired, SafetyStop
from .rerank import RerankError, SiliconFlowReranker
from .model_protocol import chat_options, config_options


class LibraryRetrieval:
    """Paper discovery and evidence allocation; never writes corpus or vector records."""

    def __init__(self, rag, safety, model=None):
        self.rag, self.safety = rag, safety
        self.lexical = (
            rag.lexical_search()
            if hasattr(rag, "lexical_search")
            else LocalLexicalSearch(rag)
        )
        self.hybrid = RetrievalAdapter(rag)
        self.hybrid.lexical = self.lexical
        cfg = safety.config
        dedicated = (
            cfg.expansion_model is not None or cfg.expansion_api_base is not None
        )
        key = cfg.expansion_api_key if dedicated else cfg.context_manager_api_key
        self.model = model or (
            ChatOpenAI(
                model=cfg.expansion_model or cfg.context_manager_model,
                api_key=key,
                base_url=cfg.expansion_api_base or cfg.context_manager_api_base,
                max_retries=0,
                timeout=60,
                **chat_options(
                    cfg.expansion_provider or cfg.context_manager_provider,
                    **(config_options(cfg, expansion=True) if dedicated else {}),
                ),
            )
            if key
            else None
        )

    def llm(self, instruction, body, kind, limit=1500):
        if self.model is None:
            raise RuntimeError("configured_expansion_model_unavailable")
        msg = self.safety.invoke(
            self.model,
            [
                SystemMessage(content=instruction),
                HumanMessage(content=json.dumps(body, ensure_ascii=False)),
            ],
            kind=kind,
            output_limit=limit,
        )
        from .context_manager import _parse_json
        from .streaming import text_blocks

        return _parse_json(text_blocks(msg.content))

    def semantic(self, q, n):
        if not self.rag.collection.count():
            return []
        vector = self.rag._require_embedding().get_query_embedding(q)
        result = self.rag.collection.query(
            query_embeddings=[vector],
            n_results=min(n, self.rag.collection.count()),
            include=["distances"],
        )
        rows = []
        for rank, (cid, score) in enumerate(
            zip(result["ids"][0], result["distances"][0]), 1
        ):
            row = self.rag.get_chunk(cid)
            if row and score <= self.rag.config.max_cosine_distance:
                rows.append(
                    row
                    | {"text": row["normalized_text"], "score": score, "raw_rank": rank}
                )
        return rows

    def metadata(self, q, n):
        return self.lexical.metadata_search(q, n)

    def retrieve(
        self,
        question,
        mode="discover",
        queries=None,
        candidate_count=20,
        document_ids=None,
        per_paper=None,
        snippet_papers=10,
        per_paper_top_k=2,
        total_snippets=20,
        plan_id=None,
    ):
        for value, cap in [
            (candidate_count, 150),
            (snippet_papers, 75),
            (per_paper_top_k, 5),
            (total_snippets, 150),
        ]:
            if not 0 <= value <= cap:
                raise ValueError(f"数量必须在0到{cap}之间")
        if mode == "evidence":
            ids = list(dict.fromkeys(document_ids or []))
            if len(ids) > 75:
                raise ValueError("最多75篇证据论文")
            counts = per_paper or {}
            if (
                set(counts) - set(ids)
                or any(
                    not isinstance(v, int) or not 0 <= v <= 5 for v in counts.values()
                )
                or sum(counts.values()) > total_snippets
            ):
                raise ValueError("每篇或总片段数量超限")
            hits = {}
            began = time.monotonic()
            executed = []
            for d in ids[:snippet_papers]:
                self.safety.check()
                if time.monotonic() - began >= self.safety.config.library_seconds:
                    break
                count = counts.get(d, per_paper_top_k)
                if not count:
                    continue
                tick = time.monotonic()
                hits[d] = self.hybrid.search(question, count, d)
                executed.append(
                    {
                        "query": question,
                        "document_id": d,
                        "seconds": time.monotonic() - tick,
                    }
                )
            self.safety.store.record_event(
                self.safety.task_id,
                "检索",
                "按论文提取证据",
                {
                    "queries": executed,
                    "actual_query_count": len(executed),
                    "requested_documents": ids,
                },
            )
            selected = []
            for depth in range(5):
                for d in hits:
                    if depth < len(hits[d]) and len(selected) < total_snippets:
                        selected.append(hits[d][depth])
            read_states = {}
            if hasattr(getattr(self, "rag", None), "document_read_note"):
                for doc, rows in hits.items():
                    if not rows and (note := self.rag.document_read_note(doc)):
                        read_states[doc] = note["status"]
            return {
                "mode": mode,
                "plan_id": plan_id,
                "evidence": selected,
                "coverage": {
                    "requested_papers": len(ids),
                    "evidence_papers": len({r["document_id"] for r in selected}),
                    "empty_document_read_states": read_states,
                    "allocated_snippets": len(selected),
                    "unallocated_papers": [d for d in ids if d not in hits],
                    "query_budget_exhausted": len(hits) < min(len(ids), snippet_papers),
                },
                "queries": [question],
            }
        if mode != "discover":
            raise ValueError("mode必须是discover或evidence")
        started = time.monotonic()
        expanded = []
        expansion_status = "ok"
        try:
            expanded = self.llm(
                '你是文献检索表达生成器。生成最多5个互补检索词，覆盖同义术语、中外文、研究对象或作品线索。不要声称已发现文献。仅返回JSON {"queries":[字符串]}。',
                {"question": question, "agent_queries": queries or []},
                "query_expansion",
                700,
            ).get("queries", [])
            if not isinstance(expanded, list) or any(
                not isinstance(x, str) for x in expanded
            ):
                raise ValueError("invalid_queries")
        except FinalizeRequired as exc:
            self.safety.update(finalize_reason=str(exc))
            return {
                "mode": mode,
                "plan_id": plan_id or uuid.uuid4().hex,
                "papers": [],
                "finalize_reason": str(exc),
            }
        except SafetyStop:
            raise
        except Exception as exc:
            expansion_status = type(exc).__name__
            self.safety.store.record_event(
                self.safety.task_id,
                "检索",
                "扩词失败",
                {"error_type": type(exc).__name__, "message": str(exc)[:300]},
            )
        qs = list(dict.fromkeys([question] + list(queries or []) + expanded))[
            : min(6, self.safety.config.library_query_limit)
        ]
        qs = [q[:500] for q in qs if q.strip()]
        channel_docs = {k: {} for k in ["bm25", "chroma", "metadata"]}
        representatives = {}
        trace = []
        for q in qs:
            self.safety.check()
            if time.monotonic() - started >= self.safety.config.library_seconds:
                break
            with ThreadPoolExecutor(max_workers=3) as pool:
                futures = {
                    k: pool.submit(fn, q, max(100, min(1200, candidate_count * 8)))
                    for k, fn in [
                        ("bm25", self.lexical.search),
                        ("chroma", self.semantic),
                        ("metadata", self.metadata),
                    ]
                }
                for channel, f in futures.items():
                    t = time.monotonic()
                    try:
                        rows = f.result()
                        error = None
                    except Exception as exc:
                        rows = []
                        error = type(exc).__name__
                    order = []
                    raw = []
                    for rank, row in enumerate(rows, 1):
                        d = row["document_id"]
                        raw.append(
                            {
                                "document_id": d,
                                "chunk_id": row.get("chunk_id"),
                                "rank": row.get("raw_rank", rank),
                                "score": row["score"],
                            }
                        )
                        if d not in order:
                            order.append(d)
                        representatives.setdefault(
                            d,
                            {
                                "document_id": d,
                                "document_name": row["document_name"],
                                "hits": {},
                            },
                        )
                        if row.get("chunk_id"):
                            representatives[d]["hits"].setdefault(row["chunk_id"], row)
                    for rank, d in enumerate(order, 1):
                        channel_docs[channel][d] = min(
                            channel_docs[channel].get(d, 10**9), rank
                        )
                    trace.append(
                        {
                            "query": q,
                            "channel": channel,
                            "seconds": round(time.monotonic() - t, 3),
                            "error": error,
                            "paper_order": order,
                            "raw_hits": raw,
                        }
                    )
        scores = {}
        rankings = {}
        for channel, docs in channel_docs.items():
            ordered = sorted(docs, key=lambda d: (docs[d], d))
            rankings[channel] = ordered
            for rank, d in enumerate(ordered, 1):
                scores[d] = scores.get(d, 0) + 1 / (60 + rank)
        ordered = sorted(scores, key=lambda d: (-scores[d], d))
        papers = []
        native = (
            self.rag.native_candidates()
            if hasattr(getattr(self, "rag", None), "native_candidates")
            else {}
        )
        hints = (
            self.rag.native_hints()
            if hasattr(getattr(self, "rag", None), "native_hints")
            else {}
        )
        # A literal native-cache phrase match must be considered before title-only
        # candidates consume the cap. Native IDs are never assigned a relevance rank.
        phrase_hits = sorted(
            d
            for d, h in hints.items()
            if d in native and h.get("phrase_hit") and h.get("excerpt")
        )
        selected = list(dict.fromkeys(phrase_hits + ordered + sorted(native)))[
            :candidate_count
        ]
        for d in selected:
            r = representatives.get(d, {"document_name": native.get(d, d), "hits": {}})
            hits = list(r["hits"].values())[:2]
            ranked = d in scores
            paper = {
                "document_id": d,
                "title": r["document_name"],
                "rrf_rank": ordered.index(d) + 1 if ranked else None,
                "rrf_score": scores.get(d),
                "channel_ranks": {
                    ch: seq.index(d) + 1 for ch, seq in rankings.items() if d in seq
                },
                "representative_chunk_ids": [x["chunk_id"] for x in hits],
                "matching_excerpts": [
                    x.get("text", x.get("normalized_text", ""))[:350] for x in hits
                ],
                "evidence_status": "unverified",
            }
            if d in native:
                paper["native_hit"] = True
                paper["evidence_status"] = "Zotero 全文候选，正文及页码待核查"
                hint = hints.get(d, {})
                paper["native_match_terms"] = hint.get("terms", [])[:16]
                if hint.get("excerpt"):
                    paper["discovery_excerpt"] = hint["excerpt"][:350]
            papers.append(paper)
        rerank_enabled = self.safety.config.rerank_enabled
        rerank_status = "ok" if rerank_enabled else "disabled"
        reranked = 0
        rerank_error = None
        rerank_trace_id = None
        try:
            if papers and rerank_enabled:
                papers = SiliconFlowReranker(self.safety).rank(
                    question, papers, started + self.safety.config.library_seconds
                )
                reranked = len(papers)
        except FinalizeRequired as exc:
            rerank_status = "failed_fallback_rrf"
            rerank_error = str(exc)
            self.safety.update(finalize_reason=str(exc))
        except SafetyStop:
            raise
        except RerankError as exc:
            rerank_status = "failed_fallback_rrf"
            rerank_error = exc.code
            rerank_trace_id = exc.trace_id
        self.safety.store.record_event(
            self.safety.task_id,
            "检索",
            "三路候选发现",
            {
                "queries": qs,
                "expansion_status": expansion_status,
                "trace": trace,
                "channel_rankings": rankings,
                "rrf_order": ordered,
                "rerank_status": rerank_status,
                "rerank_order": [p["document_id"] for p in papers],
                "rerank_error_type": rerank_error,
                "rerank_trace_id": rerank_trace_id,
                "rerank_scores": [
                    {
                        "document_id": p["document_id"],
                        "rrf_rank": p["rrf_rank"],
                        "rerank_rank": p.get("rerank_rank"),
                        "rerank_score": p.get("rerank_score"),
                    }
                    for p in papers
                ],
                "actual_channel_queries": len(trace),
                "elapsed_seconds": time.monotonic() - started,
            },
        )
        for p in papers:
            p["matching_excerpts"] = [x[:120] for x in p["matching_excerpts"][:1]]
        return {
            "mode": mode,
            "plan_id": plan_id or uuid.uuid4().hex,
            "papers": papers,
            "queries": qs,
            "expansion_status": expansion_status,
            "rerank_status": rerank_status,
            "rerank_error_type": rerank_error,
            "rerank_trace_id": rerank_trace_id,
            "coverage": {
                "discovered_papers": len(ordered),
                "returned_candidates": len(papers),
                "reranked_papers": reranked,
                "evidence_papers": 0,
                "unverified_papers": len(papers),
                "omitted_candidates": len(set(ordered) | set(native)) - len(papers),
                "native_candidates": len(native),
                "native_not_submitted": len(
                    set(native) - {p["document_id"] for p in papers}
                ),
                **getattr(getattr(self, "rag", None), "snapshot", {}).get(
                    "coverage", {}
                ),
                "query_budget_exhausted": len(trace) < len(qs) * 3,
            },
            "next_action": "按document_id调用evidence模式核查；候选不代表已读，未核查不代表不相关，不得宣称穷尽全库。",
        }
