"""One immutable source/version snapshot applied to every research read channel."""

import hashlib
import json
import re
import unicodedata
from collections.abc import Callable, Iterable

from thesis_rag.service import RAGService
from thesis_research.store import ResearchStore
from thesis_research.service import ResearchService
from thesis_research.context_manager import ContextManager


def _fold_for_search(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", text)
    return " ".join(text.split())


def _literal_terms(query):
    text = unicodedata.normalize("NFKC", query).strip()
    # Match the literal subject of a definition question, as native Zotero
    # discovery does when the user sends the same wording from the sidebar.
    subject = re.sub(
        r"(?:是什么意思|是什么|指什么|怎么定义|如何定义|怎么理解|的定义|的含义)[呢啊呀]?[？?。！!]*$",
        "",
        text,
    ).strip()
    parts = re.findall(r"[\u3400-\u9fff]+|[^\W_]+", subject or text)
    return list(dict.fromkeys(_fold_for_search(part) for part in parts))


def _search_parts(row):
    parts = [
        f["normalized_text"]
        for f in row.get("source_fragments", [])
        if f.get("normalized_text")
    ]
    return [
        _fold_for_search(part)
        for part in parts or [row.get("normalized_text") or row.get("text", "")]
    ]


class ScopedCollection:
    def __init__(self, base, ids: Iterable[str] | Callable[[], Iterable[str]]):
        self.base, self._ids = base, ids

    @property
    def ids(self):
        return tuple(sorted(self._ids() if callable(self._ids) else self._ids))

    def count(self):
        if not self.ids:
            return 0
        return len(
            self.base.get(where={"document_id": {"$in": list(self.ids)}}, include=[])[
                "ids"
            ]
        )

    def query(self, **kwargs):
        if not self.ids or not self.count():
            return {k: [[]] for k in ("ids", "distances", "documents", "metadatas")}
        where = {"document_id": {"$in": list(self.ids)}}
        if kwargs.get("where"):
            where = {"$and": [kwargs["where"], where]}
        return self.base.query(
            **(
                kwargs
                | {
                    "where": where,
                    "n_results": max(1, min(kwargs.get("n_results", 10), self.count())),
                }
            )
        )


class ScopedMetadata:
    def __init__(self, base, sources, visible=lambda r: True):
        self.base, self.sources, self.path, self.visible = (
            base,
            sources,
            base.path,
            visible,
        )

    def connect(self):
        return (
            self.base.connect()
        )  # Used only by the scoped FTS builder, with document_id=?.

    def decorate(self, row):
        if not row or row["document_id"] not in self.sources:
            return None
        sources = [s for s in self.sources[row["document_id"]] if self.visible(s)]
        if not sources:
            return None
        source = sources[0]
        meta = source["metadata"]
        title = (
            meta.get("title") or row.get("document_name") or source["attachment_key"]
        )
        search = "\n".join(
            str(meta.get(k) or "")
            for k in ("title", "authors", "year", "abstract", "tags", "collections")
        )
        result = row | {
            "document_name": title,
            "source_path": source["path"],
            "zotero_sources": sources,
            "metadata_search_text": search,
            "abstract": meta.get("abstract", ""),
        }
        if "ingestion_fingerprint" in result:
            result["ingestion_fingerprint"] += hashlib.sha256(
                search.encode()
            ).hexdigest()[:16]
        return result

    def get_chunk(self, key):
        return self.decorate(self.base.get_chunk(key))

    def get_document(self, key):
        return self.decorate(self.base.get_document(key))

    def get_table(self, key):
        return self.decorate(self.base.get_table(key))

    def get_image(self, key):
        return self.decorate(self.base.get_image(key))

    def list_documents(self):
        return [r for row in self.base.list_documents() if (r := self.decorate(row))]

    def get_document_chunks(self, key):
        return (
            [c for r in self.base.get_document_chunks(key) if (c := self.decorate(r))]
            if key in self.sources
            else []
        )

    def neighbors(self, key, before, after):
        return (
            [
                c
                for r in self.base.neighbors(key, before, after)
                if (c := self.decorate(r))
            ]
            if self.get_chunk(key)
            else []
        )

    def list_tables(self, key):
        return (
            [c for r in self.base.list_tables(key) if (c := self.decorate(r))]
            if key in self.sources
            else []
        )

    def list_images(self, key):
        return (
            [c for r in self.base.list_images(key) if (c := self.decorate(r))]
            if key in self.sources
            else []
        )


class ScopedRAG(RAGService):
    def __init__(
        self, base, snapshot, embedding=None, registry=None, quick=None, on_change=None
    ):
        self.config = base.config
        sources = {}
        for row in snapshot["sources"]:
            sources.setdefault(row["document_id"], []).append(row)
        self.metadata = ScopedMetadata(base.metadata, sources, self.visible)
        self.registry, self.quick, self.on_change = registry, quick, on_change
        self.historical = False
        self.aliases = {}
        self.failed_reads = set()
        self.collection = ScopedCollection(
            base.collection, lambda: self.channel_ids("vector")
        )
        self.embedding = embedding if embedding is not None else base.embedding
        self.snapshot = snapshot
        self.scope_note = (
            "本次任务只研究已确认的 Zotero 范围；范围和内容版本在任务开始时固定。"
            "历史聊天用于理解指代，范围外旧观点不是本次的文献证据。"
            "向量未就绪或后台队列暂停，不妨碍发现原生全文候选及按需读取有文字层的PDF。"
            "原生缓存命中片段仅用于选择要读的论文，不是已核查的正文证据，也没有可引用的PDF页码。"
            "对这些候选应调用按篇检索或阅读取得实际正文；不要仅凭向量就绪数量断言可读范围，或要求先恢复全库解析才能核查。"
            "范围索引状态（有待处理或失败的附件时，不能断言未命中的材料不存在）："
            + json.dumps(snapshot["coverage"], ensure_ascii=False)
        )
        digest = hashlib.sha256(
            json.dumps(
                [
                    (
                        k,
                        [
                            {
                                f: r[f]
                                for f in ("source_id", "sha256", "metadata", "path")
                            }
                            for r in v
                        ],
                    )
                    for k, v in sorted(sources.items())
                ],
                ensure_ascii=False,
                sort_keys=True,
            ).encode()
        ).hexdigest()
        cache = base.config.data_dir / "scoped-fts"
        cache.mkdir(exist_ok=True)
        self.lexical_path = cache / (digest + ".sqlite3")

    def visible(self, row):
        return (
            self.historical
            or self.registry is None
            or self.registry.visible(row, self.snapshot.get("selection", {}))
        )

    def channel_ids(self, stage):
        return {
            d
            for d, rs in self.metadata.sources.items()
            if any(self.visible(r) and r.get(stage + "_ready", True) for r in rs)
        }

    def channel_ready(self, document_id, stage):
        # A point read validates only its own publication. Keep the live
        # authorization/version check on every call; do not scan unrelated
        # sources or cache authorization across requests.
        return any(
            self.visible(row) and row.get(stage + "_ready", True)
            for row in self.metadata.sources.get(document_id, ())
        )

    def lexical_search(self):
        if self.registry:
            from .channels import ChannelSearch

            return ChannelSearch(self)
        from thesis_research.retrieval import LocalLexicalSearch

        return LocalLexicalSearch(self)

    def citation_catalogue(self):
        """Return only visible metadata within this task, not the whole Zotero library."""
        from .channels import catalogue_id

        for row in self.snapshot.get("attachments", []):
            if self.visible(row):
                key = catalogue_id(row)
                yield self.aliases.get(key, key), row["metadata"]

    def list_documents(self):
        if not self.registry:
            return super().list_documents()
        from .channels import catalogue_id

        docs = {}
        for r in self.snapshot.get("attachments", []):
            if not self.visible(r):
                continue
            key = self.aliases.get(catalogue_id(r), catalogue_id(r))
            info = self.metadata.get_document(key) or {}
            meta = r["metadata"]
            docs.setdefault(
                key,
                info
                | {
                    "document_id": key,
                    "document_name": meta.get("title") or r["attachment_key"],
                    "metadata_search_text": " ".join(
                        str(meta.get(k) or "")
                        for k in ("title", "authors", "year", "tags", "abstract")
                    ),
                    "status": "ready" if info else "metadata_ready",
                    "chunk_count": info.get("chunk_count", 0),
                    "evidence_status": "正文待核查",
                    "source_path": r["path"],
                },
            )
        return list(docs.values())

    def resolve_document(self, key):
        if not self.registry:
            return key
        from .channels import catalogue_id

        if key in self.aliases:
            return self.aliases[key]
        if self.channel_ready(key, "text") and not any(
            r.get("refresh_fast_text") and catalogue_id(r) == key
            for r in self.snapshot.get("attachments", [])
        ):
            return key
        r = next(
            (
                r
                for r in self.snapshot["attachments"]
                if catalogue_id(r) == key and self.visible(r)
            ),
            None,
        )
        if not r or not self.quick:
            return key
        self.registry.prioritize([r["source_id"]])
        if r["status"] == "unavailable":
            self.aliases[key] = key
            return key
        try:
            doc, digest, info = self.quick(r)
        except (ValueError, OSError) as exc:
            self.aliases[key] = key
            self.failed_reads.add(key)
            message = str(exc) if isinstance(exc, ValueError) else "当前文件无法读取。"
            self.snapshot.setdefault("read_ranges", {})[key] = {
                "pages": [],
                "total_pages": None,
                "structured": False,
                "error": message[:180],
            }
            if self.on_change:
                self.on_change(self.snapshot)
            return key
        page_list, total = info["quick_pages"], info["page_count"]
        self.aliases[key] = doc or key
        if doc:
            version = (
                r
                | info
                | {
                    "document_id": doc,
                    "sha256": digest,
                    "text_ready": True,
                    "lexical_ready": False,
                    "vector_ready": False,
                }
            )
            known = self.metadata.sources.setdefault(doc, [])
            if not any(s["source_id"] == r["source_id"] for s in known):
                known.append(version)
                self.snapshot["sources"].append(version)
            if not r.get("text_ready"):
                self.snapshot["coverage"]["text_ready"] += 1
                self.snapshot["coverage"]["text_pending"] -= 1
        self.snapshot.setdefault("read_ranges", {})[key] = {
            "pages": page_list,
            "total_pages": total,
            "structured": False,
            "partial_pages": info.get("partial_pages", []),
            "decode_failed_pages": info.get("decode_failed_pages", []),
        }
        if self.on_change:
            self.on_change(self.snapshot)
        return doc or key

    def structured_ready(self, doc):
        return (
            any(
                r.get("text_id") == doc
                and (r.get("structural_parse", True) or r.get("structured_pages"))
                and self.visible(r)
                for r in self.snapshot.get("sources", [])
            )
            if self.registry
            else True
        )

    def read_coverage(self, doc):
        for r in self.snapshot["sources"]:
            if r.get("document_id") == doc and "quick_pages" in r:
                return {
                    "physical_pages": r["quick_pages"],
                    "total_pages": r["page_count"],
                    "structural_parse": r.get("structural_parse", False),
                    "partial_pages": r.get("partial_pages", []),
                    "structured_pages": r.get("structured_pages", []),
                    "pending_pages": r.get("pending_pages", []),
                    "enhancement_issues": r.get("enhancement_issues", []),
                }
        return None

    def document_read_note(self, key):
        from .channels import catalogue_id

        result = self.snapshot.get("read_ranges", {}).get(key)
        if result is None:
            coverage = self.read_coverage(self.aliases.get(key, key))
            if not coverage:
                if key in self.channel_ids("text"):
                    return {
                        "status": "page_text",
                        "message": "该文献已有正文，本次查询或指定范围没有返回片段。",
                    }
                for row in self.snapshot.get("attachments", []):
                    if (
                        row.get("status") == "unavailable"
                        and catalogue_id(row) == key
                        and self.visible(row)
                    ):
                        return {
                            "status": "attachment_unavailable",
                            "message": "本轮授权附件的文件不可访问。请核对附件路径或下载状态。",
                        }
                return None
            result = {
                "pages": coverage["physical_pages"],
                "total_pages": coverage["total_pages"],
                "partial_pages": coverage["partial_pages"],
            }
        if result.get("error"):
            return {"status": "read_failed", "message": result["error"]}
        available = len(result["pages"])
        total = result["total_pages"]
        if available:
            partial = available < total or bool(result.get("partial_pages"))
            state = "partial_text" if partial else "page_text"
            message = f"本次取得 {available}/{total} 页的可核查文字。仅根据实际返回的片段判断关键词和证据。"
        else:
            state = "text_unavailable"
            message = f"按需读取检查了 {total} 页，本次未取得可定位的正文。可能需要 OCR 或其他解码，无法由空结果确定 PDF 没有文字层。"
        return {
            "status": state,
            "readable_page_count": available,
            "total_pages": total,
            "message": message,
        }

    def quick_hits(self, key, query, limit):
        if not self.registry or not key:
            return None
        doc = self.resolve_document(key)
        if doc in self.channel_ids("lexical"):
            return None
        from thesis_research.retrieval import query_terms

        phrases = _literal_terms(query)
        terms = query_terms(unicodedata.normalize("NFKC", query))
        rows = self.get_document_chunks(doc)
        ranked = []
        for row in rows:
            # Ignore line wraps inside a source fragment, never join text across
            # different pages or across an undecodable glyph into a literal hit.
            texts = _search_parts(row)
            exact = sum(text.count(phrase) for phrase in phrases for text in texts)
            tokens = sum(text.count(t) for t in terms for text in texts)
            if exact or tokens:
                ranked.append((exact, tokens, row))
        ranked.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return [
            row
            | {
                "text": row["normalized_text"],
                "retrieval_method": "pdf_text",
                "score": exact + tokens,
                "score_semantics": "literal_matches_then_term_occurrences",
                "literal_matches": exact,
            }
            for exact, tokens, row in ranked[:limit]
        ]

    def has_literal_evidence(self, rows, query):
        phrases = sorted(_literal_terms(query), key=len, reverse=True)
        if not phrases:
            return False
        strongest = [phrase for phrase in phrases if len(phrase) == len(phrases[0])]
        # A title or a weak two-character match alone is not a body-text hit.
        return any(
            phrase in text
            for row in rows
            for text in _search_parts(row)
            for phrase in strongest
        )

    def read_matching_candidates(self, query, limit):
        """Verify explicit catalogue/native clues against the PDF in scope."""
        from .channels import catalogue_id

        phrases = [part for part in _literal_terms(query) if len(part) >= 2]
        if not phrases or not self.registry:
            return []
        native = self.native_hints()
        candidates = {}
        for row in self.snapshot.get("attachments", []):
            if row.get("lexical_ready") or row.get("status") == "unavailable":
                continue
            key = catalogue_id(row)
            title = _fold_for_search(row["metadata"].get("title") or "")
            hint = native.get(key, {})
            snippet = (
                _fold_for_search(hint.get("excerpt", ""))
                if hint.get("phrase_hit")
                else ""
            )
            matches = [p for p in phrases if p in title or p in snippet]
            if matches and self.visible(row):
                candidates[key] = (
                    max(len(p) for p in matches),
                    row.get("text_ready", False),
                )
        results = {}
        checked = 0
        for key, (_, ready) in sorted(
            candidates.items(), key=lambda kv: (-kv[1][0], kv[0])
        ):
            if checked >= min(3, limit):
                break
            # read_ranges is frozen with the task. Follow-up queries cannot turn
            # this fallback into a whole-library PDF scan. Explicit reads still work.
            ranges = self.snapshot.get("read_ranges", {})
            if not ready and key not in ranges and len(ranges) >= 3:
                continue
            checked += 1
            for hit in self.quick_hits(key, query, limit) or []:
                if hit["literal_matches"]:
                    results[hit["chunk_id"]] = hit
            if len(results) >= limit:
                break
        self.snapshot["coverage"]["direct_pdf_search"] = {
            "candidate_documents": len(candidates),
            "checked_documents": checked,
            "verified_chunks": len(results),
        }
        return sorted(
            results.values(), key=lambda r: (-r["literal_matches"], -r["score"])
        )[:limit]

    def get_document_chunks(self, key):
        key = self.resolve_document(key)
        if key in self.failed_reads or not self.channel_ready(key, "text"):
            return []
        return super().get_document_chunks(key)

    def get_chunk(self, key):
        c = super().get_chunk(key)
        return (
            c
            if c
            and c["document_id"] not in self.failed_reads
            and self.channel_ready(c["document_id"], "text")
            else None
        )

    def search(self, query, top_k=5, document_id=None):
        ids = self.channel_ids("vector")
        if not ids or document_id and document_id not in ids:
            if self.registry is None:
                return []
            from thesis_rag.embedding import EmbeddingConfigurationError

            raise EmbeddingConfigurationError("当前范围没有就绪向量")
        return super().search(query, top_k, document_id)

    def native_candidates(self):
        from .channels import catalogue_id

        native = set(self.snapshot.get("native_source_ids", []))
        return {
            catalogue_id(r): r["metadata"].get("title") or r["attachment_key"]
            for r in self.snapshot.get("attachments", [])
            if r["source_id"] in native
            and self.visible(r)
            and not r.get("lexical_ready")
        }

    def native_hints(self):
        from .channels import catalogue_id

        matches = {m["source_id"]: m for m in self.snapshot.get("native_matches", [])}
        return {
            catalogue_id(r): matches[r["source_id"]]
            for r in self.snapshot.get("attachments", [])
            if r["source_id"] in matches
            and self.visible(r)
            and not r.get("lexical_ready")
        }


class ScopedHistory(ResearchStore):
    """Original conversations stay intact; only inputs to the models are filtered."""

    def __init__(self, store, rag):
        self.path, self.rag = store.path, rag

    def conversation_messages(self, cid):
        # Conversation history is background. Current ScopedRAG still authorizes
        # every new tool read and citation; changing scope never rewrites history.
        return super().conversation_messages(cid)

    def list_research_memories(self, namespace):
        return [
            r
            for r in super().list_research_memories(namespace)
            if all(self.rag.get_chunk(key) for key in r.get("source_chunk_ids", []))
        ]


class PluginResearchService(ResearchService):
    def __init__(self, config, rag, store):
        self.scoped_history = ScopedHistory(store, rag)
        cm = ContextManager(config, self.scoped_history, rag)
        super().__init__(config, rag=rag, store=store, context_manager=cm)

    def allowed_agent_models(self):
        return [self.config.agent_model]

    def history(self, conversation_id, task_id):
        return [
            m
            for m in self.scoped_history.conversation_messages(conversation_id)
            if m["task_id"] != task_id
        ]
