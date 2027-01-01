"""Per-profile services and immutable per-task configuration snapshots."""

import json
import threading
import time
from dataclasses import replace

from fastapi import HTTPException
from thesis_rag.config import RAGConfig
from thesis_rag.service import RAGService
from thesis_rag.embedding import SiliconFlowEmbedding
from thesis_research.config import ResearchConfig
from thesis_research.store import ResearchStore
from thesis_research.workspace import ChatWorkspace, ChatTurn
from thesis_research.streaming import active_turn

from .settings import Settings
from .stages import StageRegistry, VectorPaused
from .indexing import StagedWorker
from .channels import catalogue_id
from .scopes import ScopedRAG, PluginResearchService


def research_config(directory, roles):
    main, rerank, expansion = (roles[x] for x in ("main", "rerank", "expansion"))
    return ResearchConfig(
        data_dir=directory,
        sqlite_path=directory / "research.sqlite3",
        checkpoint_path=directory / "langgraph.sqlite3",
        agent_provider=main["provider"],
        agent_model=main["model"],
        agent_api_base=main["base_url"],
        agent_api_key=main["key"],
        agent_api_protocol=main.get("api_protocol"),
        agent_output_token_parameter=main.get("output_token_parameter"),
        agent_reasoning_effort=main.get("reasoning_effort"),
        agent_reasoning_options=main.get("reasoning_options"),
        agent_cache_options=main.get("cache_options"),
        context_manager_enabled=False,
        model_context_tokens=main.get("context_window") or 0,
        review_skill_enabled=main.get("review_skill_enabled", True),
        model_max_output_tokens=main.get("max_output_tokens") or 0,
        tokenizer_name=main.get("tokenizer_encoding") or "",
        rerank_model=rerank["model"],
        rerank_api_base=rerank["base_url"],
        rerank_api_key=rerank["key"],
        rerank_enabled=rerank.get("enabled", True),
        expansion_provider=expansion["provider"],
        expansion_model=expansion["model"],
        expansion_api_base=expansion["base_url"],
        expansion_api_key=expansion["key"],
        expansion_api_protocol=expansion.get("api_protocol"),
        expansion_output_token_parameter=expansion.get("output_token_parameter"),
        expansion_reasoning_effort=expansion.get("reasoning_effort"),
        expansion_reasoning_options=expansion.get("reasoning_options"),
    )


class BoundEmbedding(SiliconFlowEmbedding):
    _settings_store: Settings
    _registry_store: StageRegistry
    _purpose: str
    _identity: dict[str, str]

    def __init__(self, role, settings, registry, purpose="research"):
        super().__init__(
            api_key=role["key"],
            api_base=role["base_url"],
            model_name=role["model"],
            embed_batch_size=32,
        )
        # Private objects are kept outside Pydantic public configuration serialization.
        object.__setattr__(self, "_settings_store", settings)
        object.__setattr__(self, "_registry_store", registry)
        object.__setattr__(self, "_purpose", purpose)
        object.__setattr__(
            self,
            "_identity",
            {
                "provider": role["provider"],
                "base_url": role["base_url"].rstrip("/"),
                "model": role["model"],
            },
        )

    def _before_http(self):
        if self._purpose == "index":
            with self._registry_store.lock:
                if self._registry_store.stage_paused(True):
                    raise VectorPaused()
                self._registry_store.vector_requests += 1

    def _after_http(self, started, status, usage, count):
        if self._purpose == "index":
            with self._registry_store.lock:
                self._registry_store.vector_requests -= 1
        with self._registry_store.connect() as db:
            db.execute(
                "INSERT INTO index_usage(created,kind,usage,status) VALUES(?,?,?,?)",
                (
                    time.time(),
                    self._purpose + "_embedding",
                    json.dumps(
                        {
                            "usage": usage or "unknown",
                            "texts": count,
                            "seconds": time.monotonic() - started,
                        }
                    ),
                    status,
                ),
            )

    def _request(self, texts):
        vectors = super()._request(texts)
        self._settings_store.bind_dimension(self._identity, len(vectors[0]))
        return vectors


class ProfileRuntime:
    def __init__(self, directory, namespace):
        self.directory, self.namespace = directory, namespace
        self.settings = Settings(directory, namespace)
        self.registry = StageRegistry(directory)
        from .bibliography import BibliographyResolver

        self.bibliography = BibliographyResolver(self.registry)
        self.store = ResearchStore(directory / "research.sqlite3")
        self._rag = None
        self.rag_lock = threading.RLock()
        self.worker = StagedWorker(
            self.registry,
            self.base_rag,
            lambda: self.embedder(self.settings.snapshot(), "index"),
            self.settings,
        )
        self.facade = HistoryFacade(self)
        self.chat = PluginWorkspace(self)
        self.worker.start()

    def base_rag(self):
        with self.rag_lock:
            if self._rag is None:
                role = self.settings.index_identity()
                data = self.directory / "corpus"
                self._rag = RAGService(
                    RAGConfig(
                        data_dir=data,
                        chroma_path=data / "chroma",
                        sqlite_path=data / "metadata.sqlite3",
                        processed_dir=data / "processed",
                        collection_name="zotero_literature",
                        embedding_model=role["model"],
                        api_base=role["base_url"],
                        api_key=None,
                    )
                )
                return self._rag

            # Detaching affects new requests, not the open collection. A final
            # in-flight batch can still bind its dimension after the switch is off.
            role = self.settings.identity(self.settings.read())
            if not role["model"]:
                return self._rag
            if (self._rag.config.embedding_model, self._rag.config.api_base) != (
                role["model"],
                role["base_url"],
            ):
                if self._rag.collection.count():
                    raise ValueError("Embedding 配置与已存向量不一致")
                self._rag.config = replace(
                    self._rag.config,
                    embedding_model=role["model"],
                    api_base=role["base_url"],
                )
                # Chroma rejects an attempt to reconfigure hnsw:space in modify().
                self._rag.collection.modify(metadata={"embedding_model": role["model"]})
            return self._rag

    def embedder(self, roles, purpose="research"):
        return (
            BoundEmbedding(roles["embedding"], self.settings, self.registry, purpose)
            if roles["embedding"]["key"]
            else None
        )

    def service(self, roles, scope, *, historical=False):
        changed = (
            (lambda s: self.registry.extend_scope(s["task_id"], s))
            if scope.get("task_id")
            else None
        )
        base = self.base_rag()
        if historical:
            from .history_archive import archived_rag

            base = archived_rag(base, self.directory, scope)
        rag = ScopedRAG(
            base,
            scope,
            embedding=self.embedder(roles),
            registry=self.registry,
            quick=self.worker.quick,
            on_change=changed,
        )
        rag.historical = historical
        selected = scope.get("selection", {}).get("mode") == "attachments"
        if selected:
            fast = {
                r["document_id"]: {
                    "pages": r["quick_pages"],
                    "total": r["page_count"],
                    "structured_pages": r.get("structured_pages", []),
                    "pending_pages": r.get("pending_pages", []),
                }
                for r in scope["sources"]
                if "quick_pages" in r
            }
            if fast:
                rag.scope_note += (
                    " 已取得正文的物理页范围（结构化结果仅覆盖已处理页面，不能从未处理页推断无表图）："
                    + json.dumps(fast, ensure_ascii=False)
                )
            rag.scope_note += " 当前选定的附件：" + json.dumps(
                [
                    {
                        "document_id": catalogue_id(r),
                        "title": r["metadata"].get("title"),
                        "stage": r["status"],
                    }
                    for r in scope["attachments"]
                ][:150],
                ensure_ascii=False,
            )
        if scope.get("read_ranges"):
            rag.scope_note += (
                " 已提供物理页面："
                + json.dumps(scope["read_ranges"], ensure_ascii=False)
                + "。仅这些页可以引用。"
            )
        # Do not silently use a credential left on the ingestion service.
        if not roles["embedding"]["key"]:
            rag.embedding = None
        return PluginResearchService(
            research_config(self.directory, roles), rag, self.store
        )

    def source(self, task_id, chunk_id):
        scope = self.registry.task_scope(task_id)
        if not scope:
            raise HTTPException(404, "来源任务不存在")
        from .history_archive import archived_rag

        row = archived_rag(self.base_rag(), self.directory, scope).get_chunk(chunk_id)
        sources = [
            r
            for r in scope["sources"]
            if row and r["document_id"] == row["document_id"]
        ]
        if not sources or row is None:
            raise HTTPException(404, "此来源不在任务范围内")
        current = {r["source_id"]: r for r in self.registry.rows()}
        from .citation_excerpt import partial_text_layout

        return {
            "chunk_id": chunk_id,
            "pages": row["pages"],
            "excerpt_layout": partial_text_layout(row),
            "physical_pages_one_based": True,
            "origins": [
                {
                    k: s[k]
                    for k in (
                        "source_id",
                        "library_id",
                        "item_key",
                        "attachment_key",
                        "document_id",
                        "sha256",
                    )
                }
                | {
                    "version_changed": (
                        current.get(s["source_id"], {}).get("sha256") != s["sha256"]
                        if current.get(s["source_id"], {}).get("sha256")
                        else not self.registry.current(s)
                    ),
                    "available": bool(current.get(s["source_id"], {}).get("active"))
                    and current.get(s["source_id"], {}).get("status") != "unavailable",
                    "title": s["metadata"].get("title"),
                    "excerpt": row["normalized_text"][:600],
                }
                for s in sources
            ],
        }


class HistoryFacade:
    def __init__(self, runtime):
        self.runtime, self.store = runtime, runtime.store

    def get_task(self, task_id):
        task = self.store.get_task(task_id)
        if task and task.get("route_reason") == "openalex:index":
            return task | dict(
                safety={},
                read_chunk_ids=[],
                references=[],
                evidence=[],
                messages=[],
                events=self.store.events(task_id),
            )
        if task and (task.get("route_reason") or "").startswith("client:"):
            from .client_workspace import task_detail

            return task_detail(self.runtime, task)
        scope = self.runtime.registry.task_scope(task_id) or {
            "sources": [],
            "coverage": {},
        }
        service = self.runtime.service(
            self.runtime.settings.snapshot(), scope, historical=True
        )
        return service.get_task(task_id)


class PluginWorkspace(ChatWorkspace):
    def __init__(self, runtime):
        from .client_requests import ClientRequests

        self.runtime = runtime
        super().__init__(runtime.facade)
        self.start_lock = threading.Lock()
        self.client_requests = ClientRequests()

    def _message(self, row, task=None, refs=()):
        shown = super()._message(row, task, refs)
        if task and isinstance(shown.get("model_retry"), dict):
            saved = self.runtime.registry.task_scope(task["task_id"]) or {}
            selection = saved.get("selection") or {}
            if not selection or (task.get("route_reason") or "").startswith("client:"):
                shown.pop("model_retry")
            else:
                retry = shown["model_retry"]
                assert isinstance(retry, dict)
                retry.update(
                    selection={
                        k: selection[k]
                        for k in ("mode", "collections", "source_ids")
                        if k in selection
                    },
                    online=bool(saved.get("retry_online")),
                    skill=saved.get("retry_skill"),
                )
        return shown

    def _events(self, conversation, task_id):
        from .token_usage import conversation_usage

        previous = None
        last_verification = None
        last_usage = None
        next_usage = 0.0
        for event in super()._events(conversation, task_id):
            with self.lock:
                gate = getattr(self.jobs.get(task_id), "browser_verification", None)
            verification = gate.current() if gate else None
            if verification != last_verification:
                last_verification = verification
                yield (
                    "data: "
                    + json.dumps(
                        dict(
                            type="browser_verification",
                            conversation_id=conversation,
                            task_id=task_id,
                            request=verification,
                        )
                    )
                    + "\n\n"
                )
            pending = self.client_requests.current(task_id)
            if pending != previous:
                previous = pending
                yield (
                    "data: "
                    + json.dumps(
                        {
                            "type": "client_request",
                            "conversation_id": conversation,
                            "task_id": task_id,
                            "request": pending,
                        },
                        ensure_ascii=False,
                    )
                    + "\n\n"
                )
            if time.monotonic() >= next_usage or any(
                kind in event for kind in ('"completed"', '"stopped"', '"error"')
            ):
                next_usage = time.monotonic() + 1
                usage = conversation_usage(self.store, conversation)
                if usage != last_usage:
                    last_usage = usage
                    yield (
                        "data: "
                        + json.dumps(
                            {
                                "type": "token_usage",
                                "conversation_id": conversation,
                                "task_id": task_id,
                                "token_usage": usage,
                            }
                        )
                        + "\n\n"
                    )
            yield event

    def conversation(self, conversation):
        from .token_usage import conversation_usage

        return super().conversation(conversation) | {
            "token_usage": conversation_usage(self.store, conversation)
        }

    def _quote_for_scope(self, conversation, quote, scope):
        if not quote or quote.get("source_type", "assistant") in {"user", "assistant"}:
            return super()._quote(conversation, quote)
        if (
            quote.get("source_type") != "pdf"
            or not isinstance(quote.get("text"), str)
            or not 0 < len(quote["text"].strip()) <= 4000
        ):
            raise HTTPException(422, "PDF 选区无效或超出 4000 字")
        source = next(
            (
                r
                for r in scope.get("attachments", scope["sources"])
                if r["library_id"] == quote.get("library_id")
                and r["attachment_key"] == quote.get("attachment_key")
            ),
            None,
        )
        if not source:
            raise HTTPException(422, "选区附件不在当前任务授权范围；请修改范围")
        page = quote.get("page_index")
        if type(page) is not int or page < 0:
            raise HTTPException(422, "PDF 物理页索引无效")
        return {
            "source_type": "pdf",
            "text": quote["text"],
            "library_id": source["library_id"],
            "item_key": source["item_key"],
            "attachment_key": source["attachment_key"],
            "document_id": source["document_id"],
            "sha256": source["sha256"],
            "page_index": page,
            "physical_page": page + 1,
            "position": quote.get("position"),
            "source_message_id": None,
        }

    def start(self, conversation, request):
        with self.start_lock:
            return self._start(conversation, request)

    def _start(self, conversation, request):
        # An HTTP retry must return its already-created turn even when its tab is
        # currently leased by that very task, or has since disconnected.
        with self.store.connect() as conn:
            old = conn.execute(
                """SELECT u.task_id,a.message_id FROM conversation_messages u
                JOIN conversation_messages a ON a.task_id=u.task_id AND a.role='assistant'
                WHERE u.conversation_id=? AND u.request_id=?""",
                (conversation, request.request_id),
            ).fetchone()
        if old:
            saved = self.runtime.registry.task_scope(old[0]) or {}
            return {
                "conversation_id": conversation,
                "task_id": old[0],
                "message_id": old[1],
                "created": False,
                "scope": saved.get("coverage", {}),
            }
        from .continuity import plan_for, record_plan

        direct = getattr(request, "agent_backend", "api") != "api"
        plan = (
            plan_for(self.store, conversation, request.question)
            if not direct and getattr(request, "online_search", False)
            else None
        )
        if plan and not plan["recall"] and not self.runtime.settings.openalex_enabled():
            raise HTTPException(422, "请先在联网检索设置中启用 OpenAlex 引文追踪。")
        if direct:
            from .client_workspace import start

            return start(self, conversation, request)
        roles = self.runtime.settings.snapshot(
            model_choice=getattr(request, "model_choice", None),
            model=request.model,
            model_connection=getattr(request, "model_connection", None),
            reasoning_choice=getattr(request, "reasoning_choice", None),
        )
        if not roles["main"]["key"]:
            raise HTTPException(422, "请先在 Zotero 设置中配置主模型连接")
        if not request.question.strip():
            raise HTTPException(422, "请输入问题")
        # Validate only a new research task. Loading settings, history or local
        # indexing must remain available while capacities are unconfigured.
        from thesis_research.model_capacity import ModelCapacity

        try:
            ModelCapacity.from_config(research_config(self.runtime.directory, roles))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        from thesis_research.lineage import api_trace_allowed

        use_index = bool(
            getattr(request, "online_search", False)
            and (plan or api_trace_allowed(request.question))
            and self.runtime.settings.openalex_enabled()
        )
        online_search_key = None
        browser_binding = None
        online_routes = None
        browser_requested = bool(
            not plan
            and getattr(request, "online_search", False)
            and getattr(request, "browser_session", None)
        )
        if (
            not plan
            and getattr(request, "online_search", False)
            and not browser_requested
        ):
            from .online_routing import BrowserRoutes

            online_routes = BrowserRoutes(self.runtime.browsers, request.question)
            # A WoS search is not a citation task. Allow only DOI lookups for
            # selected WoS records, without exposing citation tools to the model.
            if (
                online_routes.sessions
                and "webofscience.com" in online_routes.requested
                and not online_routes.read_limits
                and self.runtime.settings.openalex_enabled()
            ):
                online_routes.wos_copy_enabled = True
                online_routes.wos_copy_key = self.runtime.settings.openalex_key()
            online_search_key = self.runtime.settings.tinyfish_key()
            if not online_search_key and not online_routes.sessions and not use_index:
                raise HTTPException(
                    422,
                    "请先授权连接 Chrome / Edge 浏览器，或在设置中启用 TinyFish 并保存 Key。",
                )
        scope = (
            self.runtime.registry.snapshot(request.scope, allow_online_only=True)
            if online_routes or browser_requested or plan
            else self.runtime.registry.snapshot(request.scope)
        )
        scope["coverage"]["native_status"] = getattr(
            request, "native_status", "not_requested"
        )
        hits = set(getattr(request, "native_source_ids", []))
        scope["native_source_ids"] = [
            r["source_id"]
            for r in scope["attachments"]
            if r["source_id"] in hits and not r["lexical_ready"]
        ][:150]
        permitted = set(scope["native_source_ids"])
        scope["native_matches"] = [
            m.model_dump()
            for m in getattr(request, "native_matches", [])
            if m.source_id in permitted
        ]
        if scope["selection"]["mode"] == "attachments":
            self.runtime.registry.prioritize(
                [r["source_id"] for r in scope["attachments"]]
            )
        quote = self._quote_for_scope(conversation, request.quote, scope)
        if browser_requested:
            try:
                browser_binding = self.runtime.browsers.bind(
                    request.browser_session, request.browser_tab
                )
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from None
        try:
            tid, mid, created = self.store.prepare_chat_turn(
                conversation,
                request.question.strip(),
                roles["main"]["model"],
                request.request_id,
                quote,
            )
        except (KeyError, ValueError) as exc:
            if browser_binding:
                browser_binding.close()
            raise HTTPException(
                404 if isinstance(exc, KeyError) else 409,
                "会话不存在" if isinstance(exc, KeyError) else str(exc),
            ) from None
        if not created and browser_binding:
            browser_binding.close()
        if created:
            scope["task_id"] = tid
            scope["retry_online"] = bool(getattr(request, "online_search", False))
            scope["retry_skill"] = getattr(
                getattr(request, "custom_skill", None), "name", None
            )
            self.runtime.registry.save_scope(tid, scope)
            self.store.record_event(
                tid,
                "Zotero",
                "范围快照",
                {
                    "coverage": scope["coverage"],
                    "source_ids": [r["source_id"] for r in scope["sources"]],
                    "roles": {
                        k: {
                            f: v[f]
                            for f in (
                                "id",
                                "name",
                                "provider",
                                "base_url",
                                "model",
                                "model_choice",
                                "context_window",
                                "max_output_tokens",
                                "tokenizer_encoding",
                                "capabilities_source",
                                "api_protocol",
                                "output_token_parameter",
                                "reasoning_effort",
                                "reasoning_options",
                                "cache_options",
                            )
                            if f in v
                        }
                        for k, v in roles.items()
                    },
                },
            )
            skill = getattr(request, "custom_skill", None)
            record_plan(self.store, tid, plan)
            turn = ChatTurn(
                tid,
                mid,
                quote,
                self.store,
                openalex_enabled=use_index,
                citation_plan=plan,
                openalex_key=self.runtime.settings.openalex_key()
                if use_index
                else None,
                online_search_key=online_search_key,
                browser_binding=browser_binding,
                online_routes=online_routes,
                custom_skill_prompt=skill.prompt() if skill else "",
            )
            if browser_binding or online_routes is not None:
                from .browser_verification import Verification

                turn.browser_verification = Verification(turn.cancelled)
            if browser_binding:
                self.store.record_event(
                    tid, "浏览器", "本轮浏览器连接", browser_binding.describe()
                )
            with self.lock:
                self.jobs[tid] = turn

            def worker():
                token = active_turn.set(turn)
                try:
                    service = self.runtime.service(roles, scope)
                    if (
                        not plan
                        and not online_search_key
                        and not browser_binding
                        and not online_routes
                        and scope["selection"]["mode"] == "attachments"
                        and len(scope["attachments"]) == 1
                        and not scope["attachments"][0]["text_ready"]
                        and hasattr(service.rag, "resolve_document")
                    ):
                        row = scope["attachments"][0]
                        key = catalogue_id(row)
                        actual = service.rag.resolve_document(key)
                        info = scope.get("read_ranges", {}).get(key, {})
                        if actual == key and not info.get("pages"):
                            detail = service.rag.document_read_note(key) or {}
                            msg = (
                                detail.get("message", "当前附件暂未取得可引用的正文。")
                                + " 阶段："
                                + row["status"]
                                + "。"
                            )
                            self.store.finish_chat_turn(
                                tid, mid, "completed", "awaiting_text", msg, msg, [], ""
                            )
                            return
                        service.rag.scope_note += (
                            " 当前可读文献 "
                            + actual
                            + "；快速读取仅覆盖 PDF 页 "
                            + str(info.get("pages", []))
                            + "，共 "
                            + str(info.get("total_pages", "未知"))
                            + " 页。"
                        )
                    service.ask(
                        request.question,
                        roles["main"]["model"],
                        conversation,
                        turn=turn,
                    )
                except Exception as exc:
                    from thesis_research.streaming import TurnCancelled

                    cancelled = isinstance(exc, TurnCancelled)
                    self.store.finish_chat_turn(
                        tid,
                        mid,
                        "failed",
                        "cancelled" if cancelled else type(exc).__name__,
                        turn.partial
                        or (
                            ""
                            if cancelled
                            else "任务初始化失败，请检查设置和索引状态。"
                        ),
                        "",
                        [],
                        "",
                    )
                finally:
                    try:
                        returned = (
                            browser_binding.close(return_to_app=True)
                            if browser_binding
                            else False
                        )
                        if online_routes:
                            returned = (
                                online_routes.close(return_to_app=True) or returned
                            )
                        bindings = ([browser_binding] if browser_binding else []) + (
                            list(online_routes.bindings.values())
                            if online_routes
                            else []
                        )
                        for binding in bindings:
                            ack = getattr(binding, "cleanup", {})
                            self.store.record_event(
                                tid,
                                "浏览器",
                                "临时标签页清理",
                                {
                                    "confirmed": type(ack.get("closed")) is int,
                                    "closed": ack.get("closed")
                                    if type(ack.get("closed")) is int
                                    else None,
                                },
                            )
                        if returned:
                            self.store.record_event(
                                tid, "浏览器", "浏览器窗口已收起", {}
                            )
                    finally:
                        active_turn.reset(token)
                        with self.lock:
                            self.jobs.pop(tid, None)

            threading.Thread(target=worker, name="zra-task-" + tid, daemon=True).start()
        return {
            "conversation_id": conversation,
            "task_id": tid,
            "message_id": mid,
            "created": created,
            "scope": (self.runtime.registry.task_scope(tid) or scope)["coverage"],
        }

    def detail(self, conversation, task_id):
        from .citation_excerpt import enrich_reference

        value = super().detail(conversation, task_id)
        scope = self.runtime.registry.task_scope(task_id) or {}
        for ref in value["references"]:
            if ref.get("chunk_id"):
                ref["zotero"] = self.runtime.source(task_id, ref["chunk_id"])
                enrich_reference(ref, scope)
        value["scope"] = (self.runtime.registry.task_scope(task_id) or {}).get(
            "coverage", {}
        )
        return value
