"""Pure answer and work-log presentation, usable without a UI server."""

import json
import re
from pathlib import Path
from typing import Any


_CHUNK_REFERENCE = r"(?:doc_[0-9a-f]{16}_)?chunk_\d{4,}"


def display_status(payload: dict[str, Any]) -> str:
    status: str = payload["status"]
    return {
        "tool_failures": "工具错误（tool_failures）",
        "tool_batch_limit": "单轮工具批次超限（tool_batch_limit）",
    }.get(str(payload.get("end_reason") or ""), status)


def queue_pdf_uploads(
    existing: list[str] | None, uploaded: list[str] | None
) -> tuple[list[str], str]:
    """Accumulate files received in this browser session across separate drops."""
    paths = [path for path in existing or [] if Path(path).is_file()]
    seen = {str(Path(path).resolve()) for path in paths}
    for filename in uploaded or []:
        path = Path(filename)
        resolved = str(path.resolve())
        if path.is_file() and path.suffix.lower() == ".pdf" and resolved not in seen:
            paths.append(str(path))
            seen.add(resolved)
    if not paths:
        return paths, "待入库列表为空。可一次选择多份 PDF，也可逐份拖入。"
    names = "\n".join(
        f"{index}. {Path(path).name}" for index, path in enumerate(paths, 1)
    )
    return paths, f"**待入库：{len(paths)} 份 PDF**\n\n{names}"


def format_agent_answer(payload: dict[str, Any]) -> str:
    answer = payload.get("result") or ""
    answer = re.sub(r"(?im)^\s*(?:\*\*)?SOURCES\s*:\s*.*$", "", answer)
    answer = re.sub(r"(?im)^.*主要\s*Chunk\s*ID.*$", "", answer)
    answer = re.sub(
        rf"[（(]\s*{_CHUNK_REFERENCE}(?:\s*[、,，；;]\s*{_CHUNK_REFERENCE})*\s*[）)]",
        "",
        answer,
    )
    answer = re.sub(_CHUNK_REFERENCE, "", answer)
    answer = re.sub(r"[（(]\s*[、,，；;\s]*[）)]", "", answer)
    answer = re.sub(r"\n{3,}", "\n\n", answer).strip()
    if payload["status"] != "completed":
        answer += f"\n\n研究状态：{display_status(payload)}。"
    sources: dict[str, set[int]] = {}
    source_ids: dict[str, list[str]] = {}
    for item in payload.get("references", []):
        name = item["document_name"]
        sources.setdefault(name, set()).update(
            int(page) for page in item.get("pages", []) if page is not None
        )
        if item.get("chunk_id"):
            source_ids.setdefault(name, []).append(item["chunk_id"])
    if sources:
        lines = ["**核查来源**"]
        for name, pages in sources.items():
            page_text = "、".join(map(str, sorted(pages))) if pages else "未标注"
            ids = source_ids.get(name, []) if payload["status"] != "completed" else []
            id_text = " · " + "、".join(f"`{cid}`" for cid in ids) if ids else ""
            lines.append(f"- {name}，PDF 第 {page_text} 页{id_text}")
        return answer + "\n\n" + "\n".join(lines)
    return answer + "\n\n核查来源：本次回答未提供可核实的文献页码。"


def format_work_log(task: dict[str, Any]) -> str:
    events = task.get("events") or []
    memory_in = task.get("memory_prompt_tokens", 0)
    memory_out = task.get("memory_completion_tokens", 0)
    token_line = (
        f"已记录模型 Token：输入 {task['prompt_tokens']} · 输出 {task['completion_tokens']}。"
        f"其中 Memory LLM：输入 {memory_in} · 输出 {memory_out}；"
        f"主路径及其他已记录调用：输入 {task['prompt_tokens'] - memory_in} · 输出 {task['completion_tokens'] - memory_out}。"
        "未知用量按保守估算计入预算。"
    )
    usage = {}
    for event in events:
        detail = event.get("details") or {}
        if event["action"] != "模型调用" or "usage" not in detail:
            continue
        kind = detail["kind"]
        row = usage.setdefault(kind, [0, 0, 0, 0.0])
        row[0] += 1
        row[3] += detail.get("seconds", 0)
        if detail["usage"] is None:
            row[2] += 1
        else:
            row[1] += sum(detail["usage"].values())
    names = {
        "main": "主 Agent",
        "final": "收尾",
        "paper_read": "全文分批阅读",
        "query_expansion": "扩词",
        "memory": "记忆",
        "compaction": "历史压缩",
        "rerank_api": "专用精排",
    }
    for kind, (calls, tokens, unknown, seconds) in usage.items():
        amount = f"{tokens:,} 实际 Token" if calls > unknown else "实际用量未知"
        token_line += f"\n\n{names.get(kind, kind)} · {calls} 次 · {amount} · {unknown} 次用量未知 · {seconds:.1f} 秒"
    if not events:
        return (
            "### 工作日志（历史摘要）\n\n此任务创建时尚未记录逐步事件。以下仅依据已保存的任务字段：\n\n"
            f"{token_line}\n\n"
            f"- 路由：{task['mode']}；原因：`{task['route_reason']}`；记录的模型字段：`{task['model']}`\n"
            f"- 工具调用：{task['tool_calls']}；已读 Chunk：{len(task.get('read_chunk_ids', []))}\n"
            f"- 状态：{display_status(task)}；结束原因：`{task['end_reason']}`"
        )
    lines = [f"### 工作日志 · `{task['task_id']}`", token_line]
    if any(event["action"] in {"批次正文", "模型输入组成"} for event in events):
        counts = task.get("safety") or {}
        from .config import TASK_TIME_LIMIT_SECONDS

        lines.append(
            f"剩余预算 · 模型请求 {max(0, 100 - counts.get('model_calls', 0))} · 时间 {max(0, counts.get('time_limit_seconds', TASK_TIME_LIMIT_SECONDS) - int(counts.get('elapsed_seconds', 0)))} 秒"
        )
        tool_stream_issues = {
            "invalid_arguments": "工具参数不完整或格式错误",
            "invalid_call_identity": "调用名称或标识缺失，或标识重复",
            "missing_calls": "未收到结束状态指示的工具调用",
            "unexpected_finish_reason": "流式结束状态与工具调用不一致",
        }
        for event in events:
            detail = event.get("details") or {}
            if event["action"] == "批次正文":
                lines.append(
                    f"- 正文 {detail['tokens']:,} 估算 Token · 文献发现 {detail['discovered']} / 选择 {detail['selected']} / 提供 {detail['provided']} / 处理 {detail['processed']} · 发现 {detail['findings']} 条"
                )
                lines.extend(f"  - 待核查：{issue}" for issue in detail["open_issues"])
            elif event["action"] == "工具目的":
                lines.append(
                    f"- {detail['tool']} · {detail.get('purpose') or '首次定位材料'}"
                )
            elif event["action"] == "单轮工具批次超限":
                lines.append(
                    f"- 单轮提出 {detail['requested']} 个工具调用，上限 {detail['limit']} 个，整批未执行。"
                )
            elif (
                event["action"] == "模型调用"
                and detail.get("tool_stream_issue") in tool_stream_issues
            ):
                issue = tool_stream_issues[detail["tool_stream_issue"]]
                finish = detail.get("finish_reason") or "缺失"
                lines.append(f"- {issue} · 结束状态 {finish}")
            elif event["action"] == "重试模型决策":
                lines.append(f"- 第 {detail['attempt']} 次重试当前模型决策。")
            elif event["action"] == "模型连接重试":
                lines.append(
                    f"- 模型连接中断，{detail['delay_seconds']} 秒后进行第 {detail['attempt']}/{detail['max_retries']} 次重试。"
                )
            elif event["action"] == "模型连接恢复":
                lines.append(f"- 模型连接已恢复，完成第 {detail['retries']} 次重试。")
            elif event["action"] == "连接重试停止":
                lines.append(
                    "- 已保留输出正文，连接中断后停止自动重试。"
                    if detail["reason"] == "public_answer_started"
                    else f"- 已用完 {detail['retries']} 次连接重试。"
                )
            elif event["action"] == "检索100次提醒":
                lines.append("- 已达到 100 次累计检索。")
            elif (
                event["action"] == "三路候选发现"
                and detail.get("rerank_status") == "failed_fallback_rrf"
            ):
                lines.append(
                    f"- 精排失败，使用完整 RRF 排序 · {detail.get('rerank_error_type')}"
                )
        return "\n".join(
            lines + [f"- 结束原因：{task.get('end_reason') or task.get('status')}"]
        )
    if task.get("safety"):
        lines.append(
            "任务执行计数：`" + json.dumps(task["safety"], ensure_ascii=False) + "`"
        )
    for event in events:
        details = event.get("details") or {}
        detail_text = json.dumps(details, ensure_ascii=False, separators=(",", ":"))
        lines.append(
            f"- {event['created_at']} · **{event['phase']} / {event['action']}** · `{detail_text}`"
        )
    return "\n".join(lines)


def format_response(payload: dict[str, Any]) -> str:
    if payload["status"] == "failed" and payload.get("end_reason") != "tool_failures":
        return f"任务失败（{payload['end_reason']}）。\n\n{payload.get('error', payload['result'])}"
    if (payload.get("task_kind") or payload["mode"]) == "RAG":
        rows = payload.get("results", [])
        method = payload.get("retrieval_method") or (
            rows[0].get("retrieval_method", "semantic") if rows else "unknown"
        )
        if not rows and payload.get("literal_term"):
            return (
                f"已索引文献文本中未检出 **{payload['literal_term']}** 的字面提及（检索方式：exact_phrase）。"
                "这只说明当前索引没有该词，不能排除原 PDF 中的 OCR 漏识别或其他表述。"
            )
        if not rows:
            return payload.get("result") or "当前语料中未找到可用的原文 Chunk。"
        sections = [
            f"检索到 {len(rows)} 个原文 Chunk。检索方式：{method}。以下是文献原文，没有模型改写。"
        ]
        if rows and rows[0].get("ranking_policy") == "body_first_then_vector_distance":
            sections.append(
                "展示顺序：优先正文，再按向量距离排序；脚注仍可检索。所列余弦距离是原始分数，跨类型展示时不一定逐条递增。"
            )
        elif rows and rows[0].get("ranking_policy") == "body_first_then_mention_count":
            sections.append("展示顺序：优先正文，再按该词的字面出现次数排序。")
        for index, row in enumerate(payload.get("results", []), 1):
            pages = ", ".join(map(str, row["pages"])) or "未标注"
            if row["score_semantics"] == "literal_mention_count_higher_is_better":
                score_text = f"字面命中次数：{int(row['score'])}"
            elif row["score_semantics"].startswith("fts5"):
                score_text = f"BM25 原始得分：{row['score']:.4f}（越小越相关）"
            else:
                score_text = f"余弦距离：{row['score']:.4f}（越小越相关）"
            role = {"body": "正文", "footnote": "脚注", "structural": "标题等结构"}.get(
                row.get("content_role"), "未标注"
            )
            sections.append(
                f"### {index}. {row['document_name']} · PDF 第 {pages} 页\n"
                f"Chunk ID：`{row['chunk_id']}`　{score_text} · 类型：{role}\n\n"
                f"{row['text']}\n\n原始 PDF：`{row['source_path']}`"
            )
        return "\n\n".join(sections)
    return format_agent_answer(payload)
