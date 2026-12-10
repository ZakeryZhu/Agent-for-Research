"""Reported conversation spending, separate from current context occupancy."""

import json


def count(value):
    return type(value) is int and 0 <= value <= 10**15


def _object(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def conversation_usage(store, conversation):
    with store.connect() as db:
        tasks = db.execute(
            "SELECT task_id FROM research_tasks WHERE conversation_id=?",
            (conversation,),
        ).fetchall()
        rows = db.execute(
            """SELECT e.event_id,e.task_id,e.action,
               json_extract(e.details_json,'$.usage') AS usage,
               json_extract(e.details_json,'$.prompt_cache') AS cache,
               json_extract(e.details_json,'$.session') AS session
               FROM task_events e JOIN research_tasks t ON t.task_id=e.task_id
               WHERE t.conversation_id=? AND e.action IN ('模型调用','客户端用量')
               ORDER BY e.event_id""",
            (conversation,),
        ).fetchall()
        sessions = (
            db.execute(
                """SELECT s.task_id,s.client || ':' || s.session AS session
                   FROM client_task_sessions s JOIN research_tasks t ON t.task_id=s.task_id
                   WHERE t.conversation_id=?""",
                (conversation,),
            ).fetchall()
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='client_task_sessions'"
            ).fetchone()
            else []
        )
    api, clients, covered = [], {}, set()
    for row in rows:
        # SQLite returns primitive JSON numbers as native values. Malformed or
        # unsupported receipts remain unknown rather than breaking chat loading.
        usage = _object(row["usage"])
        cache = _object(row["cache"])
        if row["action"] == "客户端用量":
            # Codex reports cumulative snapshots for its entire research session.
            # Replace, never sum snapshots from successive model calls/turns.
            key = row["session"]
            if key:
                clients[key] = (usage, cache)
                covered.add(row["task_id"])
        else:
            api.append((usage, cache))
            covered.add(row["task_id"])
    # A client with no usage protocol must not masquerade as zero-token usage.
    covered.update(s["task_id"] for s in sessions if s["session"] in clients)
    missing = sum(1 for t in tasks if t["task_id"] not in covered)
    records = api + list(clients.values())
    incoming = outgoing = cached = cache_input = 0
    known = cache_known = 0
    for usage, cache in records:
        if not isinstance(usage, dict) or not all(
            count(usage.get(k)) for k in ("input_tokens", "output_tokens")
        ):
            continue
        known += 1
        incoming += usage["input_tokens"]
        outgoing += usage["output_tokens"]
        if (
            isinstance(cache, dict)
            and count(cache.get("hit_tokens"))
            and count(cache.get("miss_tokens"))
            and cache["hit_tokens"] + cache["miss_tokens"] == usage["input_tokens"]
        ):
            cache_known += 1
            cached += cache["hit_tokens"]
            cache_input += usage["input_tokens"]
    complete = bool(records) and known == len(records) and not missing
    cache_complete = complete and cache_known == known
    return {
        "revision": [len(tasks), rows[-1]["event_id"] if rows else 0],
        "total_tokens": incoming + outgoing if known else None,
        "input_tokens": incoming if known else None,
        "output_tokens": outgoing if known else None,
        "cached_tokens": cached if cache_known else None,
        "uncached_tokens": cache_input - cached if cache_known else None,
        "cache_hit_rate": cached / cache_input if cache_input else None,
        "complete": complete,
        "cache_complete": cache_complete,
        "reported_requests": known,
        "unknown_requests": len(records) - known + missing,
        "cache_reported_requests": cache_known,
        "scope": "conversation",
    }
