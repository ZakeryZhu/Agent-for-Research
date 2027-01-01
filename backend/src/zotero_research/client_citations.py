"""Task-scoped OpenAlex metadata for external clients. No browser capability."""

import threading
from types import SimpleNamespace

from thesis_research import online_history
from thesis_research.lineage import Lineage, local_index
from thesis_research.openalex import IndexUnavailable, identifier
from thesis_research.tinyfish import OnlinePaperReader
from .channels import catalogue_id
from .client_results import INLINE_BYTES, inline_json


def page_for_client(data, offset):
    """Page whole edges, always returning both endpoints and the original anchor."""
    edges = data["edges"]
    if offset and offset >= len(edges):
        raise ValueError("invalid_citation_offset")
    info = {k: v for k, v in data.items() if k not in {"edges", "candidates"}}
    result = None
    for end in range(offset + 1, max(offset + 1, len(edges)) + 1):
        selected = edges[offset:end]
        labels = {data["anchor"]} | {n for edge in selected for n in edge.values()}
        records = [item for item in data["candidates"] if item["source"] in labels]
        page = info | dict(
            candidates=records,
            edges=selected,
            offset=offset,
            total_edges=len(edges),
            next_offset=end if end < len(edges) else None,
        )
        if len(inline_json(page).encode()) > INLINE_BYTES:
            if result is None:
                # Bound long titles, URLs and author lists without truncating identifiers.
                page["candidates"] = [
                    {
                        k: v
                        for k, v in rec.items()
                        if k not in {"authors", "url", "title"}
                    }
                    | {"title": rec["title"][:120]}
                    for rec in records
                ]
                page["metadata_truncated"] = True
                if len(inline_json(page).encode()) <= INLINE_BYTES:
                    result = page
            break
        result = page
    if result is None:
        raise ValueError("citation_result_too_large_reduce_depth_or_limit")
    return result


class ClientCitations:
    instructions = """
Use agent_for_research.trace_citations to obtain the OpenAlex metadata. Omit
seed for one selected paper. Use citations for papers citing it, references
for papers it cites. For a top-N citing shortlist use citations, limit=N.
Only request the next page when needed. If a complete candidate set is
already returned, do not query it again. scope_matches covers the selection only.
For a metadata-only question stop at the index. For a full-text request
starting from the index use read_public_paper first if a public link is available.
If already in a signed-in browser, use that session's full text or PDF first.
For any remaining gaps use your own authorized web or browser
tools from the public URLs, DOI or title. Follow the client's normal
permissions. For public articles, your own PDF and web reading capabilities
remain available independently of the local Zotero tools. The Zotero browser connector is
for API turns only. Never invoke it or its local service. Do not expand access.
A shortlist is a selection pool. For a summary choose the requested number
of accessible papers, prefer direct PDF links, read the requested material,
and stop when satisfied. Do not search the original Zotero selection for
unselected papers or substitute a review of its reference list.
Locate citing passages and evaluate stance only if the user asks. Verify
the exact wording against the citing text, provide a source URL and page or
section where available. A mention alone does not establish support.
If your own tools cannot read the text, say which evidence is missing.
Never claim to have read a whole paper from metadata or an abstract.
Do not send private notes, file paths or other local material to the web.
"""

    def __init__(self, runtime, turn, conversation, question, policy, status):
        self.runtime = runtime
        self.turn = turn
        self.conversation = conversation
        self.question = question
        self.plan = getattr(turn, "citation_plan", None)
        self.policy = policy
        self.status = status
        self.lock = threading.RLock()
        self.closed = False
        self._selected = None
        self._selection = {}
        self.calls = 0
        # Share only the citation catalogue format with API turns. No browser
        # sessions, TinyFish credentials, PDF readers or tool dispatchers.
        self.reader = OnlinePaperReader(None, [], self.check, None)
        self.reader.openalex_key = runtime.settings.openalex_key()
        self.graph = Lineage(self.reader, None, question=question)
        self.pages = {}

    def check(self):
        if self.closed or self.turn.cancelled.is_set():
            raise ValueError("client_task_not_active")
        self.policy()
        if not self.runtime.settings.openalex_enabled():
            raise ValueError("citation_tracking_disabled")
        if self._selected and not self.runtime.registry.visible(
            self._selected, self._selection
        ):
            raise ValueError("citation_selection_changed")

    def call(self, name, args, rows):
        if name != "trace_citations":
            raise ValueError("unknown_tool")
        with self.lock:
            self.check()
            if self.calls >= 60:
                raise ValueError("citation_turn_limit")
            if not self.calls:
                online_history.initialize(self.runtime.store)
                online_history.restore(
                    self.reader,
                    self.runtime.store,
                    self.conversation,
                    self.turn.task_id,
                )
            self.calls += 1
            if len(rows) == 1:
                scope = self.runtime.registry.task_scope(self.turn.task_id)
                self._selected = rows[0]
                self._selection = scope["selection"]
            self.graph.local = local_index(
                SimpleNamespace(
                    citation_catalogue=lambda: (
                        (catalogue_id(row), row["metadata"]) for row in rows
                    )
                )
            )
            args = dict(args)
            offset = args.pop("offset", 0)
            if self.plan:
                args.update(self.plan["options"])
                if (
                    self.plan["repeat"]
                    or self.plan["seed"]
                    or len(rows) == 1
                    and not self.plan["seed"]
                ):
                    args["seed"] = self.plan["seed"]
            seed = args.get("seed", "").strip()
            target = identifier(seed)
            if (
                target
                and target not in {r[1] for r in self.graph.local}
                and seed.casefold() not in self.question.casefold()
                and not any(
                    target in {p.get("openalex_id"), identifier(p.get("doi", ""))}
                    for k, p in self.reader.papers.items()
                    if k in self.reader.exposed
                )
            ):
                raise ValueError("use_selected_document_or_supplied_identifier")
            key = tuple(sorted(args.items()))
            if key not in self.pages:
                self.status("正在查询 OpenAlex 引文关系…")
                try:
                    data: dict = self.graph.trace(**args)
                except IndexUnavailable as exc:
                    data = dict(
                        anchor=None,
                        candidates=[],
                        edges=[],
                        coverage=[],
                        issues=[str(exc)],
                        status="未取得有效索引结果，不能据此认定无人引用。",
                    )
                self.check()
                self.pages[key] = data
                self.runtime.store.record_event(
                    self.turn.task_id,
                    "联网",
                    "引文网络检索",
                    dict(
                        anchor=data["anchor"],
                        count=len(data["edges"]) if data["coverage"] else None,
                        depth=args.get("depth", 1),
                        issues=data["issues"],
                        edges=data["edges"],
                        mode="client_openalex_only",
                        coverage=data["coverage"],
                        direction=args.get("direction", "citations"),
                        limit=args.get("limit", 5),
                    ),
                )
            page = page_for_client(self.pages[key], offset)
            self.graph.accept(page)
            return page

    def finish(self, answer):
        with self.lock:
            self.check()
            if self.plan and not any(p.get("coverage") for p in self.pages.values()):
                from .client_process import ClientError

                error = next(
                    (s for p in self.pages.values() for s in p.get("issues", []) if s),
                    "客户端未取得 OpenAlex 查询结果。",
                )
                raise ClientError(f"引文查询未完成。{error} 查询失败不代表没有引用。")
            if self.reader.task_exposed:
                online_history.save(
                    self.reader,
                    self.runtime.store,
                    self.conversation,
                    self.turn.task_id,
                )
            return answer

    def close(self):
        with self.lock:
            self.closed = True
            self.pages.clear()
