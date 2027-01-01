"""Append-only task notes and factual, non-blocking coverage notices."""

import json
import re


def record_delta(previous, snapshot, notes):
    current = {k: snapshot.get(k, {}) for k in ("findings", "issues", "coverage")}
    current["reading_notes"] = {str(n["note_id"]): n["payload"] for n in notes}
    previous = previous or {}
    delta = {}
    for kind, rows in current.items():
        changes = {
            key: value
            for key, value in rows.items()
            if previous.get(kind, {}).get(key) != value
        }
        removed = sorted(set(previous.get(kind, {})) - set(rows))
        if changes or removed:
            delta[kind] = {"updated": changes, "removed": removed}
    return current, delta


def coverage_notice(safety, question, messages):
    state = safety.state()
    docs = set()
    for message in messages:
        try:
            payload = json.loads(message.content)
        except (ValueError, TypeError):
            continue
        docs.update(
            r["document_id"]
            for r in payload.get("items", [])
            if r.get("document_id") and r.get("text")
        )
        if message.name == "read_online_paper" and (
            payload.get("full_reading") or (payload.get("passage") or {}).get("text")
        ):
            docs.add("online:" + payload.get("source", ""))
    if not docs:
        return ""
    covered = set(state.get("coverage_documents", []))
    same = state.get("coverage_same_batches", 0) + 1 if docs <= covered else 1
    safety.update(coverage_documents=sorted(covered | docs), coverage_same_batches=same)
    safety.store.record_event(
        safety.task_id,
        "研究",
        "实际阅读覆盖",
        {
            "documents": sorted(covered | docs),
            "batch_documents": sorted(docs),
            "same_batches": same,
        },
    )
    # A reminder frequency is not a paper quota or a stopping condition.
    if (
        re.search(r"综述|比较|对比|review|compare", question, re.I)
        and same >= 3
        and same % 3 == 0
    ):
        return (
            "覆盖提醒：近期阅读未扩展到新的文献；当前实际读过 "
            + str(len(covered | docs))
            + " 篇。请结合本次问题检查是否需要核查其他候选，核心文献仍可按需要继续精读。"
            "这不是停止要求，也不要求提交笔记。"
        )
    return ""
