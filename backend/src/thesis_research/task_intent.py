"""Conversation-local, immutable task intent shared by execution and presentation.

Only saved user requests and validated message associations establish continuity.
Assistant prose, quoted text and another conversation cannot turn a task into a
review. Historical fallback reads original records without changing old results.
"""

import json
import re

from .review_skill import CITATION_STYLE, review_declined, review_requested


NEW_TOPIC = re.compile(
    r"换(?:个|一个)?(?:话题|问题)|另(?:一个|外一个|外的)(?:话题|问题)|新(?:话题|问题|任务)|"
    r"与(?:上面|上述|之前|前面)(?:的)?(?:内容|问题|任务|综述)?无关|"
    r"\b(?:new|different|another|unrelated)\s+(?:topic|question|task)\b|\bchange\s+the\s+subject\b",
    re.I,
)
CONTINUATION = re.compile(
    r"重写|改写|重做|重来|重新(?:写|生成|组织|整理)|再(?:写|改|做|生成)(?:一|个|份|遍|次)|"
    r"继续|接着|补(?:写|充|全)|扩写|润色|修改|修订|完善|精简|压缩|缩短|调整|改(?:用|成|为)|"
    r"多(?:查|找|搜|读)|增加(?:引用|文献|参考|论证|比较)|质量(?:不高|太差|不好)|"
    r"\b(?:rewrite|revise|continue|expand|shorten|edit|improve|polish|rework)\b|"
    r"\b(?:add|find|search|read)\s+(?:more|additional)\s+(?:sources|references|papers|literature)\b",
    re.I,
)
# A new deliverable overrides a generic edit verb, e.g. "重写一封邮件".
OTHER_DELIVERABLE = re.compile(
    r"(?:写|做|生成|修改|重写|改写|润色|翻译|解释|讲解|实现|修复).{0,12}"
    r"(?:邮件|信件|请假条|简历|程序|代码|脚本|函数|合同|诗歌|小说|这篇论文|这篇文章)|"
    r"\b(?:write|rewrite|edit|revise|debug|implement|translate)\b.{0,32}"
    r"\b(?:email|letter|code|script|function|poem|novel|resume)\b",
    re.I,
)
NUMERIC_STYLE = re.compile(
    r"(?:改(?:为|成)|使用|采用|用)(?:数字编号|顺序编码|数字引用)|\bnumeric\s+citations?\b",
    re.I,
)


def _decision(question, task_id, previous=None, quoted=None, quote_message_id=None):
    text = str(question or "")
    style = None if NUMERIC_STYLE.search(text) else CITATION_STYLE.search(text)
    result = {
        "version": 2,
        "review": False,
        "reason": "standalone",
        "origin_task_id": None,
        "source_message_id": None,
        "citation_style": "numeric"
        if NUMERIC_STYLE.search(text)
        else style.group(0).strip()
        if style
        else None,
    }
    if review_declined(text):
        result["reason"] = "explicit_negation"
    elif review_requested(text):
        result.update(review=True, reason="explicit_review", origin_task_id=task_id)
        source = quoted if quote_message_id is not None else previous
        if (
            CONTINUATION.search(text)
            and not NEW_TOPIC.search(text)
            and source
            and source.get("review")
        ):
            result.update(
                reason="quoted_followup"
                if quote_message_id is not None
                else "review_followup",
                origin_task_id=source.get("origin_task_id"),
                source_message_id=quote_message_id,
            )
            if style is None and not NUMERIC_STYLE.search(text):
                result["citation_style"] = source.get("citation_style")
    elif NEW_TOPIC.search(text) or OTHER_DELIVERABLE.search(text):
        result["reason"] = "new_task"
    elif CONTINUATION.search(text):
        # A supplied quote names the intended object even when the immediately
        # preceding task was about something else. Invalid/cross-chat quotes
        # cannot silently fall back to a different previous review.
        source = quoted if quote_message_id is not None else previous
        if source and source.get("review"):
            result.update(
                review=True,
                reason="quoted_followup"
                if quote_message_id is not None
                else "review_followup",
                origin_task_id=source.get("origin_task_id"),
                source_message_id=quote_message_id,
            )
            if style is None and not NUMERIC_STYLE.search(text):
                result["citation_style"] = source.get("citation_style")
    return result


def _quote(value):
    if isinstance(value, dict):
        return value
    try:
        value = json.loads(value or "null")
    except (ValueError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def resolve_task_intent(store, task, *, quote=None, persist=False):
    """Resolve once on execution; old-history rendering is strictly read-only.

    ``task`` may be a task ID or an already fetched row. Persisted snapshots win
    on resume. For pre-upgrade tasks, walk only earlier user tasks in this chat;
    do not infer from assistant answers or claim the skill had executed then.
    """
    task = store.get_task(task) if isinstance(task, str) else task
    task = task or {}
    tid, cid = task.get("task_id"), task.get("conversation_id")
    with store.connect() as db:
        table = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='task_intents'"
        ).fetchone()
        if table and tid:
            saved = db.execute(
                "SELECT intent_json FROM task_intents WHERE task_id=?", (tid,)
            ).fetchone()
            if saved and json.loads(saved[0]).get("version", 1) >= 2:
                return json.loads(saved[0])
        current = (
            db.execute(
                "SELECT rowid FROM research_tasks WHERE task_id=?", (tid,)
            ).fetchone()
            if tid
            else None
        )
        if current and cid:
            tasks = [
                dict(row)
                for row in db.execute(
                    "SELECT rowid AS task_order,* FROM research_tasks WHERE conversation_id=? AND rowid<=? ORDER BY rowid",
                    (cid, current[0]),
                )
            ]
            messages = [
                dict(row)
                for row in db.execute(
                    "SELECT message_id,task_id,role,quote_json FROM conversation_messages WHERE conversation_id=? ORDER BY message_id",
                    (cid,),
                )
            ]
            snapshots = (
                {
                    row["task_id"]: json.loads(row["intent_json"])
                    for row in db.execute(
                        "SELECT task_id,intent_json FROM task_intents WHERE conversation_id=?",
                        (cid,),
                    )
                }
                if table
                else {}
            )
        else:
            tasks, messages, snapshots = [task], [], {}

    message_tasks = {m["message_id"]: m["task_id"] for m in messages}
    user_messages = {}
    for message in messages:
        if message["role"] == "user":
            user_messages.setdefault(message["task_id"], message)
    resolved = {}
    previous = None
    for row in tasks:
        row_id = row.get("task_id")
        message = user_messages.get(row_id, {})
        selected = (
            quote
            if row_id == tid and quote is not None
            else _quote(message.get("quote_json"))
        )
        selected_id = selected.get("source_message_id") if selected else None
        selected_task = (
            message_tasks.get(selected_id)
            if selected and selected.get("conversation_id") == cid
            else None
        )
        # Only preceding tasks have been resolved, so future/current message
        # associations cannot leak into an old task's presentation.
        quoted = resolved.get(selected_task)
        intent = snapshots.get(row_id) or _decision(
            row.get("question"), row_id, previous, quoted, selected_id
        )
        if intent.get("version", 1) < 2:
            # v1 used null for both the default and an explicit numeric choice.
            # Recover the user's choice read-only, without changing old tasks.
            chosen = _decision(
                row.get("question"), row_id, previous, quoted, selected_id
            )
            intent = dict(
                intent,
                citation_style=intent.get("citation_style") or chosen["citation_style"],
            )
        resolved[row_id] = intent
        previous = intent
    result = resolved.get(tid) or _decision(task.get("question"), tid)
    if persist and tid and current:
        # The table is created by ResearchStore startup, never by rendering.
        with store.connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO task_intents(task_id,conversation_id,intent_json) VALUES(?,?,?)",
                (tid, cid, json.dumps(result, ensure_ascii=False)),
            )
            result = json.loads(
                db.execute(
                    "SELECT intent_json FROM task_intents WHERE task_id=?", (tid,)
                ).fetchone()[0]
            )
    return result
