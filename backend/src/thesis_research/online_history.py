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


def presentation_papers(store, conversation_id, task_id):
    """Resolve display labels from this task or an earlier snapshot in this chat.

    An offline follow-up need not run TinyFish again. Never use a future task's
    snapshot, another chat, or model-written bibliography as source metadata.
    Existing reading receipts are preserved, not promoted to a new full read.
    """
    papers = {p["source"]: p for p in persisted_papers(store, conversation_id, task_id)}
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
            return list(papers.values())
        snapshots = []
        for table in ("task_online_sources", "conversation_online_sources"):
            if table in tables:
                snapshots.extend(
                    db.execute(
                        f"""SELECT t.rowid,s.payload FROM {table} s
                    JOIN research_tasks t ON t.task_id=s.task_id
                    WHERE s.conversation_id=? AND t.conversation_id=? AND t.rowid<?
                    AND t.status!='running' ORDER BY t.rowid DESC""",
                        (conversation_id, conversation_id, current[0]),
                    ).fetchall()
                )
    for _, payload in sorted(snapshots, key=lambda row: row[0], reverse=True):
        for source, paper in json.loads(payload).get("papers", {}).items():
            if paper.get("source") == source:
                papers.setdefault(source, paper)
    return list(papers.values())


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
