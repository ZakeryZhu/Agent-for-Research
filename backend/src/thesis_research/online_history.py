"""Persist online source identity and fetched text; never persist the API key."""

import json


def initialize(store):
    with store.connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS conversation_online_sources(
            conversation_id TEXT PRIMARY KEY, task_id TEXT, payload TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS task_online_sources(
            task_id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, payload TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS conversation_online_fetch_cache(
            conversation_id TEXT NOT NULL, url TEXT NOT NULL, record TEXT NOT NULL,
            PRIMARY KEY(conversation_id,url))""")
        # Preserve the one actual legacy snapshot before a newer task replaces it.
        # Older missing task snapshots cannot be reconstructed from this table.
        db.execute("""INSERT OR IGNORE INTO task_online_sources(task_id,conversation_id,payload)
            SELECT task_id,conversation_id,payload FROM conversation_online_sources
            WHERE task_id IS NOT NULL AND task_id != '' """)


def fetch_cache(store, conversation_id):
    """Reuse already fetched public pages before handling this turn's pasted URLs."""
    initialize(store)
    with store.connect() as db:
        return {
            url: json.loads(record)
            for url, record in db.execute(
                "SELECT url,record FROM conversation_online_fetch_cache WHERE conversation_id=?",
                (conversation_id,),
            )
        }


def restore(reader, store, conversation_id, task_id):
    reader.fetch_cache = fetch_cache(store, conversation_id)
    reader.saved_fetches = set(reader.fetch_cache)
    fresh = list(reader.papers.values())
    with store.connect() as db:
        row = db.execute(
            "SELECT task_id,payload FROM task_online_sources WHERE task_id=? AND conversation_id=?",
            (task_id, conversation_id),
        ).fetchone()
        if not row:
            row = db.execute(
                "SELECT task_id,payload FROM conversation_online_sources WHERE conversation_id=?",
                (conversation_id,),
            ).fetchone()
        # Standalone online readers and older stores have no branch view.
        if (
            not row
            and db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='view' AND name='inherited_tasks'"
            ).fetchone()
        ):
            row = db.execute(
                """SELECT s.task_id,s.payload FROM inherited_tasks h
                JOIN task_online_sources s USING(task_id)
                WHERE h.conversation_id=? ORDER BY h.message_id DESC LIMIT 1""",
                (conversation_id,),
            ).fetchone()
    if not row:
        return
    saved = json.loads(row[1])
    reader.allowed_urls.update(saved.get("allowed_urls", []))
    reader.papers = saved["papers"]
    reader.pages = saved.get("pages", {})
    reader.issued = {k: tuple(v) for k, v in saved.get("issued", {}).items()}
    reader.exposed = set(reader.papers)
    reader.startup_sources = set()
    reader.baseline_sources = set(reader.papers)
    from .tinyfish import same_paper, _merge_location, sanitize_cached_paper

    # Reuse real cached text, but do not propagate the old extractor's author
    # affiliations / publisher widgets as scholarly body into a new task.
    # The historical task snapshot remains unchanged for auditing.
    if row[0] != task_id:
        for source, paper in reader.papers.items():
            if sanitize_cached_paper(paper):
                reader.pages.pop(source, None)
                reader.issued = {
                    key: value
                    for key, value in reader.issued.items()
                    if value[0] != source
                }
    for paper in fresh:
        old = next((p for p in reader.papers.values() if same_paper(p, paper)), None)
        if old:
            _merge_location(old, paper)
            continue
        source = f"〔网{len(reader.papers) + 1}〕"
        reader.papers[source] = paper | {"source": source}
        reader.startup_sources.add(source)
    if row[0] == task_id:
        reader.open_requests = saved.get("open_requests", 0)
        reader.requests = saved.get("requests", 0)
        reader.tokens_read = saved.get("tokens_read", 0)
        reader.delivered = {tuple(item) for item in saved.get("delivered", [])}
        reader.baseline_sources = set(
            saved.get("baseline_sources", reader.baseline_sources)
        )
        reader.task_exposed = set(saved.get("task_exposed", []))
        reader.task_reads = {
            source: set(kinds) for source, kinds in saved.get("task_reads", {}).items()
        }
        reader.searches = {
            (query, tuple(domains)): sources
            for query, domains, sources in saved.get("searches", [])
        }
        reader.last_coverage_notice = saved.get("last_coverage_notice")


def save(reader, store, conversation_id, task_id):
    initialize(store)
    payload = {
        k: getattr(reader, k)
        for k in ("papers", "pages", "issued", "requests", "tokens_read")
    }
    payload["delivered"] = list(reader.delivered)
    # A bounded client tool returns a matching excerpt, not the complete PDF page.
    if snippets := getattr(reader, "citation_contexts", None):
        payload["citation_contexts"] = snippets
    payload["baseline_sources"] = sorted(getattr(reader, "baseline_sources", set()))
    payload["task_exposed"] = sorted(getattr(reader, "task_exposed", set()))
    payload["task_reads"] = {
        source: sorted(kinds)
        for source, kinds in getattr(reader, "task_reads", {}).items()
    }
    payload["searches"] = [
        [query, list(domains), sources]
        for (query, domains), sources in getattr(reader, "searches", {}).items()
    ]
    payload["last_coverage_notice"] = getattr(reader, "last_coverage_notice", None)
    payload["allowed_urls"] = sorted(reader.allowed_urls)
    payload["open_requests"] = reader.open_requests
    encoded = json.dumps(payload, ensure_ascii=False)
    with store.connect() as db:
        db.execute(
            "INSERT OR REPLACE INTO conversation_online_sources VALUES(?,?,?)",
            (conversation_id, task_id, encoded),
        )
        db.execute(
            "INSERT OR REPLACE INTO task_online_sources VALUES(?,?,?)",
            (task_id, conversation_id, encoded),
        )
        fresh_cache = set(reader.fetch_cache) - reader.saved_fetches
        db.executemany(
            "INSERT OR REPLACE INTO conversation_online_fetch_cache VALUES(?,?,?)",
            [
                (
                    conversation_id,
                    url,
                    json.dumps(reader.fetch_cache[url], ensure_ascii=False),
                )
                for url in fresh_cache
            ],
        )
    reader.saved_fetches.update(fresh_cache)


def persisted_papers(store, conversation_id, task_id):
    """Resolve an answer against its own saved source catalogue, not a later task."""
    with store.connect() as db:
        tables = {
            r[0]
            for r in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('task_online_sources','conversation_online_sources')"
            )
        }
        row = (
            db.execute(
                "SELECT payload FROM task_online_sources WHERE task_id=? AND conversation_id=?",
                (task_id, conversation_id),
            ).fetchone()
            if "task_online_sources" in tables
            else None
        )
        if not row and "conversation_online_sources" in tables:
            row = db.execute(
                "SELECT payload FROM conversation_online_sources WHERE task_id=? AND conversation_id=?",
                (task_id, conversation_id),
            ).fetchone()
    if not row:
        return []
    return list(json.loads(row[0]).get("papers", {}).values())


def _presentation_snapshots(store, conversation_id, task_id):
    """Newest first, including the cited task but never a later or foreign task."""
    with store.connect() as db:
        current = db.execute(
            "SELECT rowid FROM research_tasks WHERE task_id=? AND conversation_id=?",
            (task_id, conversation_id),
        ).fetchone()
        tables = {
            r[0]
            for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if not current:
            return
        snapshots = {}
        for table in ("task_online_sources", "conversation_online_sources"):
            if table in tables:
                for ordinal, payload in db.execute(
                    f"""SELECT t.rowid,s.payload FROM {table} s
                    JOIN research_tasks t ON t.task_id=s.task_id
                    WHERE s.conversation_id=? AND t.conversation_id=? AND t.rowid<=?
                    AND (t.rowid=? OR t.status!='running') ORDER BY t.rowid DESC""",
                    (conversation_id, conversation_id, current[0], current[0]),
                ):
                    snapshots.setdefault(ordinal, payload)
    for ordinal in sorted(snapshots, reverse=True):
        yield json.loads(snapshots[ordinal])


def presentation_papers(store, conversation_id, task_id):
    """Resolve labels without treating historical sources as new reading activity."""
    papers = {}
    for saved in _presentation_snapshots(store, conversation_id, task_id):
        for source, paper in saved.get("papers", {}).items():
            if paper.get("source") == source:
                papers.setdefault(source, paper)
    return list(papers.values())


def presentation_excerpts(store, conversation_id, task_id, sources):
    """Display saved source text, without fetching or creating reading receipts.

    Prefer delivered body pages, then a read abstract, then a search snippet.
    An inherited catalogue may retain read flags while its task has no new
    deliveries. Recover those pages only from the same source's older snapshot.
    A fetched but unread body, a model answer and a different source are never
    used to fill a missing excerpt.
    """
    from .citation_presentation import _key

    sources = set(sources)
    if not sources:
        return {}
    pending, latest, current_texts, result = set(sources), {}, {}, {}
    for saved in _presentation_snapshots(store, conversation_id, task_id):
        for source in tuple(pending):
            paper = saved.get("papers", {}).get(source)
            if not paper or paper.get("source") != source:
                continue
            first = latest.setdefault(source, paper)
            identity = lambda p: _key(p, p.get("url") or p.get("title") or source)
            if identity(paper) != identity(first):
                continue
            pages = saved.get("pages", {}).get(source, [])
            if paper is first:
                current_texts[source] = {
                    p["text"].strip() for p in pages if isinstance(p.get("text"), str)
                }
            delivered = sorted(
                {
                    item[1]
                    for item in saved.get("delivered", [])
                    if isinstance(item, list)
                    and len(item) == 2
                    and item[0] == source
                    and type(item[1]) is int
                    and 0 <= item[1] < len(pages)
                }
            )
            parts = list(
                dict.fromkeys(
                    pages[index]["text"].strip()
                    for index in delivered
                    if isinstance(pages[index].get("text"), str)
                    and pages[index]["text"].strip()
                )
            )
            contexts = saved.get("citation_contexts", {}).get(source, [])
            if contexts:
                parts = [
                    text
                    for text in contexts
                    if any(
                        text in " ".join(pages[i]["text"].split()) for i in delivered
                    )
                ]
            allow_body = paper is first or any(
                first.get(kind + "_read") for kind in ("body", "conclusion", "ending")
            )
            if paper is not first:
                parts = [text for text in parts if text in current_texts[source]]
            if parts and allow_body:
                result[source] = {
                    "excerpt": "\n\n[…]\n\n".join(parts),
                    "excerpt_kind": "body",
                }
                pending.remove(source)
                continue
            if paper is first:
                abstract, snippet = paper.get("abstract"), paper.get("snippet")
                if (
                    paper.get("abstract_read")
                    and isinstance(abstract, str)
                    and abstract.strip()
                ):
                    result[source] = {
                        "excerpt": abstract.strip(),
                        "excerpt_kind": "abstract",
                    }
                elif isinstance(snippet, str) and snippet.strip():
                    result[source] = {
                        "excerpt": snippet.strip(),
                        "excerpt_kind": "snippet",
                    }
                if not any(
                    first.get(kind + "_read")
                    for kind in ("body", "conclusion", "ending")
                ):
                    pending.remove(source)
        if not pending:
            break
    return {
        source: result.get(source, {"excerpt": "", "excerpt_kind": "unavailable"})
        for source in sources
    }


def task_activity_papers(store, conversation_id, task_id):
    """Only papers actually exposed/read in this task, never the chat catalogue.

    Historical catalogues still resolve citations via presentation_papers. Their
    cached reading flags are not evidence of a new search or read in this task.
    """
    with store.connect() as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='task_online_sources'"
        ).fetchone():
            return []
        row = db.execute(
            "SELECT payload FROM task_online_sources WHERE conversation_id=? AND task_id=?",
            (conversation_id, task_id),
        ).fetchone()
    if not row:
        return []
    saved = json.loads(row[0])
    reads = saved.get("task_reads", {})
    exposed = set(saved.get("task_exposed", [])) | set(reads)
    return [
        paper | {"task_read_kinds": reads.get(source, [])}
        for source, paper in saved.get("papers", {}).items()
        if source in exposed and paper.get("source") == source
    ]


def task_reading_label(paper):
    from .tinyfish import reading_label

    kinds = set(paper.get("task_read_kinds", []))
    return reading_label(
        paper
        | {
            kind + "_read": kind in kinds
            for kind in ("abstract", "conclusion", "ending", "body")
        }
    )


def cited_references(reader, answer):
    """Keep actual answer citations, before the UI appends a candidate list."""
    if reader is None:
        return []
    return [
        {"document": paper["title"], "chunk_ids": []}
        for source, paper in reader.papers.items()
        if source in answer and paper.get("title")
    ]
