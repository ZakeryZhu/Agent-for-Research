"""Local chat transport and presentation adapter for the Gradio workspace."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from html import escape
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import threading
import time
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from markdown_it import MarkdownIt
from latex2mathml.converter import convert as mathml
from pydantic import BaseModel, Field

from .streaming import active_turn
from .store import ResearchStore
from .answer_style import readable_body


ASSETS = Path(__file__).with_name("chat_assets")
CITATION_TOKEN = (
    r"(?:(?:doc_[0-9a-f]{16}_)?chunk_\d{4,}|\[未核实 Chunk ID\]|〔来源待核对〕)"
)
CITATION = re.compile(rf"(?<![A-Za-z0-9_]){CITATION_TOKEN}(?![A-Za-z0-9_])")
CITATION_GROUP = re.compile(
    rf"[（(]\s*{CITATION_TOKEN}(?:\s*[、,，；;]\s*{CITATION_TOKEN})*\s*[）)]"
)
SOURCES = re.compile(r"(?im)^[ \t]*(?:\*\*)?SOURCES[ \t]*:.*$")
ANSWER_LABEL = re.compile(
    r"\A\s{0,3}(?:#{1,6}[ \t]+简短回答|\*\*简短回答\*\*)[ \t]*(?:\n(?:[ \t]*\n)*|\Z)"
)
markdown = MarkdownIt("commonmark", {"html": False}).enable("table")


def _cjk_strong(state, silent):
    """Allow CJK punctuation beside ** without changing English or code rules."""
    pos = state.pos
    if not state.src.startswith("**", pos) or state.src.startswith("***", pos):
        return False
    end = state.src.find("**", pos + 2)
    body = state.src[pos + 2 : end]
    after = state.src[end + 2 : end + 3]
    if (
        end < 0
        or not body
        or len(body) > 800
        or body != body.strip()
        or "\n" in body
        or "*" in body
        or not re.search(r"[\u3400-\u9fff]", body)
        or body[-1] not in "，。；：、！？）】”》"
        or not re.match(r"[\u3400-\u9fff]", after)
    ):
        return False
    if not silent:
        token = state.push("cjk_strong", "strong", 0)
        token.content = body
    state.pos = end + 2
    return True


markdown.inline.ruler.before("emphasis", "cjk_strong", _cjk_strong)
markdown.add_render_rule(
    "cjk_strong",
    lambda _renderer, tokens, i, _options, env: (
        "<strong>" + markdown.renderInline(tokens[i].content, env) + "</strong>"
    ),
)


def _math(state, silent):
    opening = re.match(r"\$\$|\$(?![\s\d])|\\\(|\\\[", state.src[state.pos :])
    if not opening:
        return False
    opener = opening[0]
    closer = {"\\(": "\\)", "\\[": "\\]"}.get(opener, opener)
    start = state.pos + len(opener)
    end = state.src.find(closer, start)
    if (
        end < 0
        or end - start > 1600
        or (opener == "$" and "\n" in state.src[start:end])
    ):
        return False
    if not silent:
        token = state.push("safe_math", "", 0)
        token.content = state.src[start:end]
        token.meta = {"display": opener in ("$$", "\\[")}
    state.pos = end + len(closer)
    return True


def _render_math(_renderer, tokens, index, _options, _env):
    token = tokens[index]
    # MathML converter receives math expressions, never user-provided HTML.
    if re.search(r"[<>]|\\(?:href|url|includegraphics|html\w*)\b", token.content):
        return escape(token.content)
    try:
        result = mathml(
            token.content, display="block" if token.meta["display"] else "inline"
        )
        if re.search(r"<(?:script|iframe|a|img)\b|(?:href|on\w+)\s*=", result, re.I):
            return escape(token.content)
        return result
    except Exception:
        return escape(token.content)


markdown.inline.ruler.before("escape", "safe_math", _math)
markdown.add_render_rule("safe_math", _render_math)
markdown.add_render_rule(
    "image",
    lambda renderer, tokens, i, options, env: escape(
        renderer.renderInlineAsText(tokens[i].children or [], options, env)
    ),
)


def _answer_display(text, refs=()):
    ids = {row["chunk_id"]: index for index, row in enumerate(refs, 1)}
    aliases = {}
    for chunk_id, index in ids.items():
        if chunk_id.startswith("doc_") and "_chunk_" in chunk_id:
            short = "chunk_" + chunk_id.rsplit("_chunk_", 1)[1]
            aliases[short] = None if short in aliases else index
    unresolved = False

    def marker(match):
        nonlocal unresolved
        index = ids.get(match[0], aliases.get(match[0]))
        if index is None:
            unresolved = True
            return ""
        return f"〔{index}〕"

    text = CITATION_GROUP.sub(
        lambda group: "".join(marker(match) for match in CITATION.finditer(group[0])),
        text or "",
    )
    text = CITATION.sub(marker, text)
    return readable_body(
        ANSWER_LABEL.sub("", SOURCES.sub("", text))
    ).strip(), unresolved


def public_body(text, refs=()):
    return _answer_display(text, refs)[0]


def streaming_body(text):
    """Hide transport locators until the completed answer can resolve sources."""
    from .citation_presentation import TOKEN

    text = TOKEN.sub("", text or "")
    # A streaming chunk may end halfway through an internal source marker.
    text = re.sub(
        r"(?:[〔【\[])?(?:doc_[0-9a-f]*(?:_chunk_\d*)?|chunk_\d*|〔网\d*)$", "", text
    )
    text = re.sub(r"[（(]\s*[、,，；;\s]*[）)]", "", text)
    return readable_body(ANSWER_LABEL.sub("", SOURCES.sub("", text))).strip()


PERMISSION_NOTICE = "客户端权限已更改，本轮已中断。发送“继续”可按新权限接着处理。"


def incomplete_notice(task, body):
    if task and task.get("status") == "failed":
        if task.get("end_reason") == "client_permission_changed":
            return None if body == PERMISSION_NOTICE else PERMISSION_NOTICE
        if task.get("end_reason") == "client_failed" and body:
            return "客户端任务中断，回答未完成。"

    if (
        not task
        or task.get("status") != "budget_exhausted"
        or not str(body or "").strip()
    ):
        return None
    reason = task.get("end_reason")
    if reason == "cancelled":
        return None
    detail = {
        "time_limit": "任务执行时间已用完",
        "model_call_limit": "本次模型调用次数已用完",
        "token_limit": "本次任务的用量额度已用完",
    }.get(reason, "本次任务达到执行限制")
    return "本次回答尚未完成：" + detail + "。"


class TextOnly(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in {"p", "br", "li", "td", "th", "h1", "h2", "h3", "pre", "blockquote"}:
            self.parts.append(" ")


@dataclass
class ChatTurn:
    task_id: str
    message_id: int
    quote: dict | None
    store: ResearchStore
    cancelled: threading.Event = field(default_factory=threading.Event)
    partial: str = ""
    last_save: float = 0.0
    _saved_text: str = field(default="", init=False, repr=False)
    online_search_key: str | None = field(default=None, repr=False)
    browser_binding: object | None = field(default=None, repr=False)
    online_routes: object | None = field(default=None, repr=False)
    custom_skill_prompt: str = field(default="", repr=False)
    client_citations: Any = field(default=None, repr=False)
    public_reading: Any = field(default=None, init=False, repr=False)
    browser_verification: Any = field(default=None, init=False, repr=False)
    citation_plan: dict | None = None
    openalex_enabled: bool = False
    openalex_key: str | None = field(default=None, repr=False)

    def on_delta(self, text, *, replace=False):
        self.partial = text if replace else self.partial + text
        if not self.last_save:
            self.store.record_event(
                self.task_id, "流式", "模型首次公开文本", {"at": time.time()}
            )
        self.flush(False)

    def flush(self, force=True):
        """Only the producing worker writes snapshots, never a late timer."""
        if self.partial == self._saved_text:
            return
        now = time.monotonic()
        if force or now - self.last_save >= 0.08:
            self.store.save_chat_snapshot(self.message_id, self.partial)
            self._saved_text = self.partial
            self.last_save = now


class TurnInput(BaseModel):
    question: str = Field(max_length=30000)
    model: str
    request_id: str = Field(min_length=8, max_length=96)
    quote: dict | None = None


class EditInput(BaseModel):
    title: str = Field(min_length=1, max_length=150)


def utc_timestamp(value):
    if not value:
        return None
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc).isoformat()


REASONS = {
    "client_failed": "客户端任务未完成，请检查连接",
    "client_permission_changed": "客户端权限已更改，本轮已中断。",
    "cancelled": "已停止",
    "interrupted": "回答未完成",
    "model_request_failed": "模型连接中断",
    "model_rate_limited": "模型限流，等待重试后仍未恢复",
    "model_quota_exceeded": "模型账户额度不足",
    "citation_verification_incomplete": "部分来源未完成核验",
    "mixed_public_answer_and_tools": "模型混合输出了回答和工具请求",
    "tool_failures": "工具调用失败",
    "missing_public_answer_marker": "模型未按回答协议输出正文",
    "incomplete_tool_stream": "模型工具指令校验失败",
    "model_stream_length": "模型输出达到长度上限",
    "model_stream_content_filter": "模型流被服务商中断",
    "time_limit": "到达时间上限",
    "token_limit": "到达 Token 上限",
    "model_call_limit": "到达模型请求上限",
    "no_progress": "研究未能继续推进",
    "context_capacity_conflict": "上下文容量不足，原始历史已保留",
    "compaction_failed": "历史整理未完成，原始历史已保留",
}


def status_text(task):
    if task["status"] == "completed":
        return "已完成"
    if task["status"] == "running":
        return "正在准备…"
    failure = (task.get("safety") or {}).get("model_failure", {})
    if (
        task.get("end_reason") in {"model_rate_limited", "model_quota_exceeded"}
        and failure
    ):
        from .model_retries import rate_limit_text

        return rate_limit_text(failure)
    return REASONS.get(
        task["end_reason"], f"回答未完成（{task['end_reason'] or task['status']}）"
    )


def progress_text(event):
    details = event["details"]
    action = event["action"]
    if action == "核对施引关系":
        return f"通过 {details['index']} 新核实 {details['new']} 篇施引文献"
    if action == "已核对施引名单":
        return f"已核实 {details['count']} 篇施引文献"
    if action in {"核对公开全文", "核对施引文献正文"}:
        # Client MCP reads have a public site but no numbered online source.
        if not details.get("source"):
            return "正在读取和核对材料…"
        return f"正在读取 {details['source']} 的原文…"
    if action == "等待模型响应":
        return f"模型正在处理，已等待 {details['seconds']} 秒…"
    if action == "等待网页操作":
        # Only surface the extension's own prompts, never text from a web page.
        message = details.get("message")
        if message in (
            "请在原浏览器完成网页验证，完成后会继续。",
            "请在原浏览器完成正文阅读验证，完成后会继续。",
            "请在原浏览器完成登录，Agent 不读取账号或密码。",
            "Web of Science 已跳转到登录页，请在原浏览器恢复机构登录后继续。",
        ):
            return message
    if action == "客户端状态":
        return details.get("text", "正在连接客户端…")
    if action == "客户端工具":
        return "客户端正在检索和读取文献…"
    if action == "交稿前核验未通过":
        return "正在补读原文并核对引用…"
    if action == "交稿前引用核验通过":
        return "引用核验完成，正在整理回答…"
    if action == "研究请求超时，转入收尾":
        return "研究请求等待超时，正在用已取得的材料整理回答…"
    if action == "请求时间预算" and details.get("kind") == "final":
        return "正在整理已取得的材料并撰写回答…"
    if action in {"历史压缩开始", "正在整理较早对话"}:
        return "正在整理较早对话…"
    if action == "联网检索论文":
        return "正在联网查找论文…"
    if action == "联网检索结果":
        return (
            f"找到 {details['count']} 条在线论文候选"
            if details["ok"]
            else "在线检索未完成，正在继续研究…"
        )
    if action == "读取在线文献":
        return "正在打开在线论文，读取可访问的摘要和正文…"
    if action == "在线文献读取结果":
        if "error" in details:
            return "在线原文读取未完成，正在继续研究…"
        return f"在线阅读取得 {details['abstract_count']} 篇摘要、{details['body_count']} 篇正文片段"
    if action == "准备在线文献目录":
        return "正在取得在线论文的题录和摘要…"
    if action == "在线文献目录就绪":
        if "error" in details:
            return "在线摘要获取未完成，正在继续研究…"
        return f"已取得 {details['abstract_count']} 篇在线论文摘要"
    if action == "已交付在线正文片段":
        return f"已读取 {details['source']} 的{details.get('kind', '正文')}片段"
    if action == "联网工具返回候选":
        return (
            f"在线检索返回 {details['count']} 条新候选"
            if details["count"]
            else details["status"]
        )
    if action == "工具目的":
        tool = details.get("tool")
        if tool in {"search", "search_in_document", "library_retrieve"}:
            return "正在检索相关文献…"
        if tool == "trace_citations":
            return "正在查询 OpenAlex 引文关系…"
        if tool == "read_citation_context":
            return "正在定位施引论文中的原句…"
        if tool == "assess_citation":
            return "正在逐字核对引文…"
        if tool == "search_online_papers":
            return "正在联网查找资料…"
        if tool == "paper_read":
            return "正在分批阅读文献…"
        return "正在读取和核对材料…"
    if action == "批次正文" and any(
        details.get(k) for k in ("discovered", "provided", "processed")
    ):
        return f"候选 {details.get('discovered', 0)} 篇 · 已提供正文 {details.get('provided', 0)} 篇 · 已处理 {details.get('processed', 0)} 篇"
    if action == "全文阅读覆盖":
        return f"已分析 {details['processed_chunks']}/{details['total_chunks']} 个片段"
    if action in {"模型首次公开文本", "正在核对引用"}:
        return "正在生成回答…" if action == "模型首次公开文本" else "正在核对来源…"
    if action == "继续生成长回答":
        return "正在接着生成回答…"
    if action == "模型连接重试":
        if details.get("server_error"):
            return f"模型服务暂时不可用（HTTP {details['http_status']}），{details['delay_seconds']} 秒后进行第 {details['attempt']}/{details['max_retries']} 次重试…"
        return f"模型连接中断，{details['delay_seconds']} 秒后进行第 {details['attempt']}/{details['max_retries']} 次重试…"
    if action == "模型限流等待":
        from .model_retries import rate_limit_text

        return (
            rate_limit_text(details)
            + f"。{details['delay_seconds']} 秒后进行第 {details['attempt']}/{details['max_retries']} 次重试，可随时中止。"
        )
    if action == "模型限流重试开始":
        return f"限流等待结束，正在重试模型请求（第 {details['attempt']}/{details['max_retries']} 次）…"
    if action == "限流重试停止":
        from .model_retries import rate_limit_text

        suffix = {
            "account_quota": "请检查服务商账户余额或额度。",
            "public_answer_started": "已保留输出内容，没有重复生成。",
            "task_time_remaining": "服务商要求的等待时间超出本轮剩余时间，已保留材料。",
        }.get(details["reason"], f"已重试 {details['retries']} 次，仍未恢复。")
        return rate_limit_text(details) + "。" + suffix
    if action == "模型连接重试开始":
        return f"正在重新连接模型（第 {details['attempt']}/{details['max_retries']} 次重试）…"
    if action == "模型连接恢复":
        return "模型连接已恢复，继续处理…"
    if action == "连接重试停止":
        if details.get("server_error"):
            return f"模型服务暂时不可用（HTTP {details['http_status']}）"
        return (
            "连接中断，已保留输出内容"
            if details["reason"] == "public_answer_started"
            else f"模型连接失败，已用完 {details['retries']} 次重试"
        )
    if action == "重试模型决策" and details.get("reason") in {
        "incomplete_tool_stream",
        "tool_argument_runaway",
    }:
        return "模型工具指令有误，正在重试当前步骤…"
    if action in {"重试被截断的决定", "重试模型决策"}:
        return "正在恢复被截断的模型响应…"
    if action == "停止请求":
        return "正在停止…"
    if action == "自主研究开始":
        return "正在处理问题…"
    return None


def summarize_prompt_cache(events):
    groups = {
        "main": "主 Agent",
        "final": "主 Agent",
        "memory": "记忆",
        "post_answer_memory": "记忆",
        "query_expansion": "扩词",
        "paper_read": "全文分批阅读",
        "compaction": "历史压缩",
    }
    empty = dict(
        calls=0,
        known_calls=0,
        hit_tokens=0,
        miss_tokens=0,
        unclassified_tokens=0,
        unknown_input_calls=0,
    )
    total = empty.copy()
    by_group = {}
    for event in events:
        if event["action"] != "模型调用":
            continue
        detail = event["details"]
        group = groups.get(detail.get("kind"))
        if group is None:
            continue
        cache = detail.get("prompt_cache")
        usage = detail.get("usage")
        for row in (total, by_group.setdefault(group, empty.copy())):
            row["calls"] += 1
            if cache is not None:
                row["known_calls"] += 1
                row["hit_tokens"] += cache["hit_tokens"]
                row["miss_tokens"] += cache["miss_tokens"]
            elif usage is not None:
                row["unclassified_tokens"] += usage["input_tokens"]
            else:
                row["unknown_input_calls"] += 1
    return {"total": total, "groups": by_group}


class ChatWorkspace:
    def __init__(self, service):
        self.service = service
        self.store = service.store
        self.jobs = {}
        self.lock = threading.Lock()
        self._citation_metadata_cache = {}
        self._review_intent_cache = {}
        self.store.recover_chat_snapshots()

    def _review_presentation(self, text, task, refs):
        from .task_intent import resolve_task_intent
        from .citation_presentation import (
            present,
            document_id,
            strip_generated_catalogue,
            TOKEN,
        )

        if (
            not task
            or task.get("status") == "running"
            or (task.get("task_kind") or task.get("mode")) == "RAG"
        ):
            return None
        intent_key = (
            task["task_id"],
            task.get("conversation_id"),
            task.get("question"),
        )
        if intent_key not in self._review_intent_cache:
            self._review_intent_cache[intent_key] = resolve_task_intent(
                self.store, task
            )
        intent = self._review_intent_cache[intent_key]
        tid = task["task_id"]
        if "[未核实 Chunk ID]" in (text or ""):
            from .history_provenance import recover_display

            runtime = getattr(self, "runtime", None)
            rag = getattr(self.service, "rag", None)
            if runtime is not None:
                from zotero_research.scopes import ScopedRAG

                snapshot = runtime.registry.task_scope(tid)
                rag = (
                    ScopedRAG(runtime.base_rag(), snapshot, registry=runtime.registry)
                    if snapshot
                    else None
                )
            text, recovered = recover_display(self.store, task, text, rag)
            refs = [*refs, *recovered]
        from .online_history import presentation_papers

        papers = presentation_papers(self.store, task.get("conversation_id"), tid)
        cleaned = strip_generated_catalogue(text or "", papers)
        if cleaned == (text or "") and not TOKEN.search(text or ""):
            return None
        if tid not in self._citation_metadata_cache:
            metadata = {}
            runtime = getattr(self, "runtime", None)
            if runtime is not None:
                snapshot = runtime.registry.task_scope(tid) or {}
                for source in snapshot.get("sources", []):
                    metadata.setdefault(
                        source["document_id"], source.get("metadata") or {}
                    )
            self._citation_metadata_cache[tid] = metadata
        metadata = dict(self._citation_metadata_cache[tid])
        runtime = getattr(self, "runtime", None)
        resolver = getattr(runtime, "bibliography", None)
        citation_metadata = {}
        if resolver is not None and runtime is not None:
            # Saved chat rows contain authorized citation IDs, whereas the task
            # detail endpoint already supplies their physical pages. Hydrate
            # those locators through the SAME task snapshot before attributing
            # an article inside an issue PDF. This does not create read receipts
            # or let the model use sources outside its current task.
            if any(not ref.get("pages") for ref in refs) and callable(
                getattr(runtime, "base_rag", None)
            ):
                from zotero_research.scopes import ScopedRAG

                snapshot = runtime.registry.task_scope(tid)
                if snapshot:
                    locator = ScopedRAG(
                        runtime.base_rag(), snapshot, registry=runtime.registry
                    )
                    locator.historical = (
                        True  # Display saved citations, as HistoryFacade does.
                    )
                    located = []
                    for ref in refs:
                        ref = dict(ref)
                        if not ref.get("pages"):
                            chunk = locator.get_chunk(ref.get("chunk_id"))
                            if chunk:
                                ref["pages"] = chunk.get("pages", [])
                        located.append(ref)
                    refs = located
            # Enrich only cited publications. Refresh from the content-addressed
            # cache so newly completed OCR can repair an already-open conversation.
            cited = {
                document_id(ref.get("chunk_id")) for ref in refs if ref.get("chunk_id")
            }
            sources = []
            for source in (runtime.registry.task_scope(tid) or {}).get("sources", []):
                if source["document_id"] in cited:
                    sources.append(source)
                    cited.discard(source["document_id"])
            # A follow-up may cite an already verified historical source. Recover
            # its bibliographic snapshot only from this conversation; the refs
            # supplied by the provenance audit remain the authorization boundary.
            if cited and task.get("conversation_id"):
                with self.store.connect() as db:
                    previous = [
                        r[0]
                        for r in db.execute(
                            """SELECT task_id FROM research_tasks
                        WHERE conversation_id=? AND rowid<(SELECT rowid FROM research_tasks WHERE task_id=?)
                        ORDER BY rowid DESC""",
                            (task["conversation_id"], tid),
                        )
                    ]
                for previous_id in previous:
                    for source in (runtime.registry.task_scope(previous_id) or {}).get(
                        "sources", []
                    ):
                        if source["document_id"] in cited:
                            sources.append(source)
                            cited.discard(source["document_id"])
                    if not cited:
                        break
            if hasattr(resolver, "resolve_many"):
                metadata.update(resolver.resolve_many(sources))
            else:
                metadata.update(
                    {s["document_id"]: resolver.resolve(s) for s in sources}
                )
            if hasattr(resolver, "resolve_citations"):
                citation_metadata = resolver.resolve_citations(sources, refs, metadata)
        enriched = []
        for ref in refs:
            row = dict(ref)
            meta = citation_metadata.get(
                row.get("chunk_id"), metadata.get(document_id(row.get("chunk_id")), {})
            )
            for key in (
                "title",
                "authors",
                "year",
                "venue",
                "publicationTitle",
                "doi",
                "DOI",
                "url",
                "volume",
                "issue",
                "publisher",
                "place",
                "itemType",
                "bibliography_provenance",
                "bibliography_identity",
                "bibliography_conflicts",
                "bibliography_verified_fields",
                "bibliography_author_aliases",
            ):
                if meta.get(key):
                    row[key] = meta[key]
            if meta.get("pages"):
                row["bibliographic_pages"] = meta["pages"]
            enriched.append(row)
        # Missing online metadata must not disable formatting of verified local
        # citations. The exact unresolved source stays marked as unverified.
        return present(
            cleaned,
            enriched,
            papers,
            renderer=markdown.render,
            style="numeric" if intent["citation_style"] == "numeric" else "author_year",
            append_bibliography=bool(
                intent["review"] and intent["citation_style"] in (None, "numeric")
            ),
        )

    def _task(self, conversation, task_id):
        task = self.store.get_task(task_id)
        if not task or task["conversation_id"] != conversation:
            raise HTTPException(404, "任务不在此会话。")
        return task

    def _message(self, row, task: dict | None = None, refs=()):
        user = row["role"] == "user"
        body = row["content"] if user else public_body(row["content"], refs)
        if not user and task and task.get("status") == "running":
            body = streaming_body(row["content"])
        if (
            not user
            and task
            and task.get("end_reason") == "client_failed"
            and task.get("task_id")
        ):
            # Older versions stored this specific failure only in the status log.
            with self.store.connect() as db:
                last = db.execute(
                    "SELECT details_json FROM task_events WHERE task_id=? AND action='客户端状态' ORDER BY rowid DESC LIMIT 1",
                    (task["task_id"],),
                ).fetchone()
            if (
                last
                and json.loads(last[0]).get("text")
                == "客户端授权设置已更改，请重新发起任务。"
            ):
                task = dict(task, end_reason="client_permission_changed")
        review = None if user else self._review_presentation(row["content"], task, refs)
        if review:
            body = review.text
        retry = None
        notice = incomplete_notice(task, body) if not user else None
        if (
            not user
            and task
            and task.get("status") == "failed"
            and task.get("end_reason") == "model_request_failed"
        ):
            from .model_retries import model_failure_label

            # Older turns stored only the SDK error type. Use the same public
            # presentation for live events and history; never expose raw errors.
            failure = (task.get("safety") or {}).get("model_failure") or {}
            if not failure:
                with self.store.connect() as db:
                    last = db.execute(
                        "SELECT details_json FROM task_events WHERE task_id=? "
                        "AND action='交付未确认' ORDER BY event_id DESC LIMIT 1",
                        (task["task_id"],),
                    ).fetchone()
                failure = json.loads(last[0]) if last else {}
            if (
                "citation_pending" not in failure
                and body
                and not body.startswith("研究提前结束")
            ):
                with self.store.connect() as db:
                    call = db.execute(
                        "SELECT details_json FROM task_events WHERE task_id=? "
                        "AND action='模型调用' ORDER BY event_id DESC LIMIT 1",
                        (task["task_id"],),
                    ).fetchone()
                if call and json.loads(call[0]).get("kind") == "citation_repair":
                    failure = {**failure, "citation_pending": True}
            label = model_failure_label(failure)
            if not body or body.startswith(("研究提前结束（", "研究提前结束(")):
                if "部分发现" in body:
                    body = body.replace("model_request_failed", label, 1)
                elif "已取得材料" in body:
                    body = label + "。已取得材料，回答尚未完成。"
                else:
                    body = label + "。"
            elif failure.get("citation_pending"):
                notice = "模型请求中断，已保留回答草稿。引用尚待核对。"
            else:
                notice = "模型请求中断，已保留部分回答。"
            if failure.get("http_status") not in (400, 401, 403, 404, 422):
                retry = {"citation_pending": bool(failure.get("citation_pending"))}
        if (
            task
            and (task.get("task_kind") or task["mode"]) == "RAG"
            and row.get("display_content")
            and not user
        ):
            body = row["display_content"]
        return dict(
            id=row["message_id"],
            role=row["role"],
            task_id=row["task_id"],
            timestamp=utc_timestamp(row["created_at"]),
            text=body,
            html=(review.html if review else markdown.render(body))
            if not user
            else None,
            citations=review.citations if review else [],
            incomplete_notice=notice,
            **({"model_retry": retry} if retry is not None else {}),
            quote=json.loads(row["quote_json"]) if row.get("quote_json") else None,
            status=task["status"] if task else None,
            state_text=status_text(task) if task else None,
            model=task["model"] if task else None,
            **(
                {"client_run": json.loads(task["client_run_json"])}
                if not user and task and task.get("client_run_json")
                else {}
            ),
            sequence=row["stream_seq"],
        )

    def _quote(self, conversation, quote):
        if quote is None:
            return None
        text, mid = quote.get("text"), quote.get("source_message_id")
        if (
            quote.get("conversation_id") != conversation
            or not isinstance(mid, int)
            or not isinstance(text, str)
            or not 0 < len(text.strip()) <= 2000
        ):
            raise HTTPException(422, "引用必须来自当前会话中的一条消息，最长 2000 字。")
        row = next(
            (
                item
                for item in self.store.conversation_messages(conversation)
                if item["message_id"] == mid
            ),
            None,
        )
        if row is None or row["role"] not in {"user", "assistant"}:
            raise HTTPException(422, "找不到引用的消息。")
        normalized = lambda value: re.sub(r"\s+", "", value)
        if row["role"] == "user":
            # User messages are displayed verbatim, not as rendered citations.
            # Derive the source role from the saved message, never the client.
            if normalized(text) not in normalized(row["content"]):
                raise HTTPException(422, "引用已变化，请重新选择当前消息中的文字。")
            return dict(
                conversation_id=conversation,
                source_message_id=mid,
                source_type="user",
                text=text.strip(),
            )
        parser = TextOnly()
        task = self.store.get_task(row["task_id"]) if row.get("task_id") else None
        refs = [{"chunk_id": cid} for cid in row.get("source_chunk_ids", [])]
        shown = self._message(row, task, refs)
        parser.feed(shown["html"] or markdown.render(public_body(row["content"])))
        # Citation labels may be rendered as numbered chips in the browser.
        strip_marks = lambda value: re.sub(r"〔(?:\d+|来源待核对)〕|\[\d+\]", "", value)
        needle = normalized(strip_marks(text))
        if not needle or not any(
            needle in normalized(strip_marks(v))
            for v in (row["content"], "".join(parser.parts))
        ):
            raise HTTPException(422, "引用已变化，请重新选择当前消息中的文字。")
        return dict(
            conversation_id=conversation,
            source_message_id=mid,
            source_type="assistant",
            text=text.strip(),
        )

    def start(self, conversation, request):
        question = request.question.strip()
        if not question or request.model not in self.service.allowed_agent_models():
            raise HTTPException(422, "请输入问题并选择有效模型。")
        quote = self._quote(conversation, request.quote)
        try:
            task_id, message_id, created = self.store.prepare_chat_turn(
                conversation, question, request.model, request.request_id, quote
            )
        except KeyError:
            raise HTTPException(404, "会话不存在。") from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        if created:
            turn = ChatTurn(task_id, message_id, quote, self.store)
            with self.lock:
                self.jobs[task_id] = turn

            def worker():
                token = active_turn.set(turn)
                try:
                    self.service.ask(question, request.model, conversation, turn=turn)
                finally:
                    active_turn.reset(token)
                    with self.lock:
                        self.jobs.pop(task_id, None)

            threading.Thread(target=worker, name=f"chat-{task_id}", daemon=True).start()
        return dict(
            conversation_id=conversation, task_id=task_id, message_id=message_id
        )

    def events(self, conversation, task_id):
        self._task(conversation, task_id)
        return StreamingResponse(
            self._events(conversation, task_id),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    def _events(self, conversation, task_id):
        from .context_usage import ContextUsage

        context_usage = ContextUsage(task_id)
        sequence, event_id, previous, last_text = -1, 0, "", ""
        previous_run = None
        while True:
            with self.store.connect() as conn:
                conn.execute("BEGIN")
                task = dict(
                    conn.execute(
                        "SELECT * FROM research_tasks WHERE task_id=?", (task_id,)
                    ).fetchone()
                )
                row = conn.execute(
                    "SELECT * FROM conversation_messages WHERE task_id=? AND role='assistant' ORDER BY message_id DESC LIMIT 1",
                    (task_id,),
                ).fetchone()
                entries = conn.execute(
                    "SELECT * FROM task_events WHERE task_id=? AND event_id>? ORDER BY event_id",
                    (task_id, event_id),
                ).fetchall()
            if row is None:
                break
            identity = dict(
                conversation_id=conversation,
                task_id=task_id,
                message_id=row["message_id"],
            )

            def emit(kind, **data):
                return (
                    "data: "
                    + json.dumps(identity | {"type": kind} | data, ensure_ascii=False)
                    + "\n\n"
                )

            if task.get("client_run_json") and task["client_run_json"] != previous_run:
                previous_run = task["client_run_json"]
                yield emit("client_run", client_run=json.loads(previous_run))
            for entry in entries:
                event_id = entry["event_id"]
                event = dict(entry) | {"details": json.loads(entry["details_json"])}
                if context_usage.accept(event):
                    yield emit("context_usage", context_usage=context_usage.value)
                status = progress_text(event)
                if status and status != previous:
                    previous = status
                    yield emit(
                        "progress",
                        sequence=event_id,
                        text=status,
                        at=utc_timestamp(entry["created_at"]),
                    )
            if task["status"] != "running":
                # A terminal answer may be committed just before worker cleanup.
                # Publish completion after its bounded browser-release handshake.
                with self.lock:
                    cleaning = task_id in self.jobs
                if cleaning:
                    time.sleep(0.05)
                    continue
                with self.store.connect() as conn:
                    browser_returned = bool(
                        conn.execute(
                            "SELECT 1 FROM task_events WHERE task_id=? AND phase='浏览器' AND action='浏览器窗口已收起' LIMIT 1",
                            (task_id,),
                        ).fetchone()
                    )
                refs = self.service.get_task(task_id)["references"]
                message = self._message(dict(row), task, refs)
                if refs:
                    yield emit(
                        "sources",
                        sequence=row["stream_seq"],
                        chunk_ids=[ref["chunk_id"] for ref in refs],
                    )
                yield emit(
                    "completed"
                    if task["status"] == "completed"
                    else ("stopped" if task["end_reason"] == "cancelled" else "error"),
                    sequence=row["stream_seq"],
                    message=message,
                    browser_returned=browser_returned,
                )
                break
            if row["stream_seq"] > sequence:
                sequence = row["stream_seq"]
                if row["content"]:
                    body = streaming_body(row["content"])
                    replace = not body.startswith(last_text)
                    yield emit(
                        "answer_delta",
                        sequence=sequence,
                        text=body,
                        html=markdown.render(body),
                        delta=body if replace else body[len(last_text) :],
                        replace=replace,
                    )
                    last_text = body
            yield ": heartbeat\n\n"
            time.sleep(0.12)

    def stop(self, conversation, task_id):
        task = self._task(conversation, task_id)
        with self.lock:
            turn = self.jobs.get(task_id)
            if task["status"] == "running" and turn:
                turn.cancelled.set()
                self.store.record_event(task_id, "流式", "停止请求", {})
        return {"requested": bool(task["status"] == "running" and turn)}

    def conversation(self, conversation):
        from .context_usage import conversation_context_usage

        info = self.store.get_conversation(conversation)
        if not info or info["archived_at"]:
            raise HTTPException(404, "会话不存在。")
        tasks = {t["task_id"]: t for t in self.store.conversation_tasks(conversation)}
        rows = self.store.conversation_messages(conversation)
        messages = []
        for row in rows:
            task = tasks.get(row["task_id"])
            refs = (
                [{"chunk_id": cid} for cid in row["source_chunk_ids"]]
                if task and task["status"] != "running"
                else ()
            )
            messages.append(self._message(row, task, refs))
        associated = {m["task_id"] for m in messages if m["role"] == "assistant"}
        legacy = [
            dict(task_id=t["task_id"], question=t["question"])
            for t in tasks.values()
            if t["task_id"] not in associated
        ]
        return dict(
            conversation_id=conversation,
            title=info["title"],
            messages=messages,
            legacy=legacy,
            context_usage=conversation_context_usage(self.store, conversation),
        )

    def detail(self, conversation, task_id) -> dict[str, Any]:
        from .presentation import format_work_log

        self._task(conversation, task_id)
        with self.lock:
            active_job = task_id in self.jobs
        task = self.service.get_task(task_id)
        refs = []
        spans = {}
        with self.store.connect() as conn:
            if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE name='task_deliveries'"
            ).fetchone():
                for chunk_id, start, end in conn.execute(
                    "SELECT chunk_id,start,end FROM task_deliveries WHERE task_id=? ORDER BY chunk_id,end-start DESC,start",
                    (task_id,),
                ):
                    spans.setdefault(chunk_id, (start, end))
        for ref in task["references"]:
            name = Path(ref["document_name"]).stem
            short = re.split(
                r"\s*\(z-library|\s*\(z-lib", name, maxsplit=1, flags=re.I
            )[0]
            start, end = spans.get(ref["chunk_id"], (0, len(ref["text"])))
            refs.append(
                dict(
                    name=ref["document_name"],
                    short=short,
                    pages=ref["pages"],
                    excerpt=ref["text"][start : min(end, start + 480)],
                    chunk_id=ref["chunk_id"],
                    pdf=bool(
                        ref.get("source_path") and Path(ref["source_path"]).is_file()
                    ),
                )
            )
        events = []
        for event in task["events"]:
            label = progress_text(event)
            if label and (not events or events[-1]["text"] != label):
                events.append(dict(text=label, at=utc_timestamp(event["created_at"])))
        raw_log = json.dumps(task["events"], ensure_ascii=False, indent=2)
        raw_log = re.sub(
            r"(?i)(?:sk|bearer)[- ][a-z0-9_-]{16,}", "[已隐藏凭据]", raw_log
        )
        accounting_pending = task["status"] == "completed" and active_job
        review = self._review_presentation(task.get("result"), task, refs)
        from .online_history import (
            task_activity_papers,
            task_reading_label,
            presentation_excerpts,
        )

        current_online = task_activity_papers(self.store, conversation, task_id)
        online_excerpts = (
            {}
            if task.get("route_reason") == "openalex:index"
            or any(event.get("action") == "引文查询范围" for event in task["events"])
            else presentation_excerpts(
                self.store,
                conversation,
                task_id,
                {
                    source
                    for citation in (review.citations if review else [])
                    for source in citation["sources"]
                },
            )
        )
        legacy_answer, unresolved_citations = _answer_display(task.get("result"), refs)
        if review:
            legacy_answer, unresolved_citations = review.text, review.unresolved
        if review and review.citations:
            refs = [
                ref
                | {
                    "citation_number": review.chunk_numbers[ref["chunk_id"]],
                    "kind": "local",
                }
                for ref in refs
                if ref["chunk_id"] in review.chunk_numbers
            ]
            # Old saved answers may have lost IDs during a premature audit.
            # Recovered links retain the same source-detail route as new ones.
            known = {ref["chunk_id"] for ref in refs}
            for citation in review.citations:
                for cid in citation["chunk_ids"]:
                    if cid not in known:
                        refs.append(
                            dict(
                                name=citation["title"],
                                short=citation["title"],
                                pages=citation["pages"],
                                excerpt="沿用此前核实的来源，可点击查看原文。",
                                chunk_id=cid,
                                pdf=True,
                                citation_number=citation["number"],
                                kind="local",
                                verification="historical_citation",
                            )
                        )
                        known.add(cid)
            for citation in review.citations:
                if citation["sources"]:
                    excerpt = next(
                        (
                            online_excerpts[s]
                            for s in citation["sources"]
                            if online_excerpts.get(s, {}).get("excerpt")
                        ),
                        {"excerpt": "", "excerpt_kind": "unavailable"},
                    )
                    refs.append(
                        dict(
                            name=citation["title"],
                            short=citation["title"],
                            citation_number=citation["number"],
                            kind="online",
                            url=citation["url"],
                            source=citation["sources"][0],
                            pages=[],
                            **excerpt,
                            chunk_id=None,
                            pdf=False,
                            metadata_missing=citation["metadata_missing"],
                        )
                    )
        # Only this task's actual search/read receipts belong in its candidate
        # list. Historical sources remain available when genuinely cited above.
        from .citation_presentation import _url

        cited_online = {
            source
            for citation in (review.citations if review else [])
            for source in citation["sources"]
        }
        for paper in current_online:
            if paper.get("source") in cited_online:
                continue
            refs.append(
                dict(
                    name=paper.get("title") or "题名未记录",
                    short=paper.get("title") or "题名未记录",
                    kind="online",
                    url=_url(paper.get("read_url")) or _url(paper.get("url")),
                    source=paper.get("source"),
                    publication_url=_url(paper.get("url")),
                    pdf_url=_url(paper.get("pdf_url")),
                    read_url=_url(paper.get("read_url")),
                    pages=[],
                    excerpt=(
                        "本轮读取 · " if paper["task_read_kinds"] else "本轮检索候选 · "
                    )
                    + task_reading_label(paper),
                    chunk_id=None,
                    pdf=False,
                    candidate=True,
                )
            )
        return dict(
            model=task["model"],
            **(
                {"client_run": json.loads(task["client_run_json"])}
                if task.get("client_run_json")
                else {}
            ),
            usage_source="client"
            if (task.get("route_reason") or "").startswith("client:")
            else "api",
            elapsed=task["safety"].get("elapsed_seconds"),
            status=status_text(task),
            end_reason=task["end_reason"],
            input_tokens=task["prompt_tokens"],
            output_tokens=task["completion_tokens"],
            estimated_tokens=task["safety"].get("unknown_tokens", 0),
            references=refs,
            timeline=events,
            citations=review.citations if review else [],
            prompt_cache=summarize_prompt_cache(task["events"]),
            accounting_pending=accounting_pending,
            log=format_work_log(task),
            diagnostics=raw_log,
            legacy_answer=legacy_answer,
            unresolved_citations=unresolved_citations,
        )


def create_app(service=None):
    import gradio as gr  # Optional developer UI, never imported by the plugin service.
    from .service import ResearchService
    from .debug_ui import APP_CSS, build_app

    service = service or ResearchService()
    chat = ChatWorkspace(service)
    app = FastAPI()
    api = "/workspace"

    @app.get(api + "/assets/{name}")
    def asset(name: str):
        if name not in {"chat.js", "chat.css", "i18n.js"}:
            raise HTTPException(404)
        return FileResponse(ASSETS / name, headers={"Cache-Control": "no-cache"})

    @app.get(api + "/conversations")
    def conversations():
        rows = service.list_conversations(300)
        return {
            "conversations": [
                dict(
                    id=r["conversation_id"],
                    title=r["title"],
                    updated_at=utc_timestamp(r["updated_at"]),
                )
                for r in rows
            ],
            "models": service.allowed_agent_models(),
            "default_model": service.config.agent_model,
        }

    @app.post(api + "/conversations")
    def create():
        return {"id": service.create_conversation()}

    @app.get(api + "/conversations/{cid}")
    def conversation(cid: str):
        return chat.conversation(cid)

    @app.patch(api + "/conversations/{cid}")
    def rename(cid: str, edit: EditInput):
        service.store.manage_conversation(cid, title=edit.title)
        return {"ok": True}

    @app.delete(api + "/conversations/{cid}")
    def archive(cid: str):
        try:
            service.store.manage_conversation(cid, archive=True)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return {"ok": True}

    @app.post(api + "/conversations/{cid}/tasks")
    def start(cid: str, data: TurnInput):
        return chat.start(cid, data)

    @app.get(api + "/conversations/{cid}/tasks/{tid}/events")
    def events(cid: str, tid: str):
        return chat.events(cid, tid)

    @app.post(api + "/conversations/{cid}/tasks/{tid}/stop")
    def stop(cid: str, tid: str):
        return chat.stop(cid, tid)

    @app.get(api + "/conversations/{cid}/tasks/{tid}")
    def detail(cid: str, tid: str):
        return chat.detail(cid, tid)

    @app.get(api + "/conversations/{cid}/tasks/{tid}/pdf/{chunk_id}")
    def pdf(cid: str, tid: str, chunk_id: str):
        chat._task(cid, tid)
        row = next(
            (
                ref
                for ref in service.get_task(tid)["references"]
                if ref["chunk_id"] == chunk_id
            ),
            None,
        )
        path = Path(row["source_path"]) if row and row.get("source_path") else None
        if not path or path.suffix.lower() != ".pdf" or not path.is_file():
            raise HTTPException(404, "原 PDF 不可用。")
        return FileResponse(
            path,
            media_type="application/pdf",
            filename=path.name,
            content_disposition_type="inline",
        )

    @app.get(api + "/library/{document_id}/assets")
    def library_assets(document_id: str):
        return {
            "tables": [
                {k: r.get(k) for k in ("table_id", "caption", "pages")}
                for r in service.rag.list_tables(document_id)
            ],
            "images": [
                {k: r.get(k) for k in ("image_id", "caption", "pages")}
                for r in service.rag.list_images(document_id)
            ],
        }

    @app.get(api + "/library")
    def library():
        return [
            {"id": r["document_id"], "name": r["document_name"]}
            for r in service.rag.list_documents()
        ]

    @app.get(api + "/library/tables/{asset_id}")
    def table(asset_id: str):
        row = service.rag.get_table(asset_id)
        if not row:
            raise HTTPException(404)
        return {
            "html": markdown.render(
                row.get("markdown") or "此表格没有可显示的提取正文，请查阅原 PDF。"
            )
        }

    @app.get(api + "/library/images/{asset_id}")
    def image(asset_id: str):
        row = service.rag.get_image(asset_id)
        path = Path(row["file_path"]) if row and row.get("file_path") else None
        if (
            not path
            or path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}
            or not path.is_file()
        ):
            raise HTTPException(404, "图片不可用。")
        return FileResponse(path)

    return gr.mount_gradio_app(
        app, build_app(service).queue(), path="/", css=APP_CSS, footer_links=[]
    )
