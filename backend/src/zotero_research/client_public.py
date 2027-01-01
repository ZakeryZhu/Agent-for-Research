"""Task-local public paper reads for Zotero clients, independent of the browser connector."""

import re
import threading
from urllib.parse import urlsplit

from thesis_research import full_reading
from . import public_pdf
from .agy_public import normal
from .client_results import INLINE_BYTES, inline_json


def eligible(question):
    from thesis_research.lineage import index_lookup

    if index_lookup(question):
        return False
    if re.search(
        r"(?:不(?:要|用|需要|准)?|禁止|别|无需)\s*(?:再)?(?:联网|外网|查全文|读全文)|离线|"
        r"(?:仅|只)(?:访问|用|使用|在|查|看)*(?:本地|文献库|本篇|当前文献|摘要|题录|OpenAlex)|"
        r"\b(?:offline|local only|no internet|no network|metadata only|"
        r"do not (?:go online|search online|fetch)|without (?:web|network|internet))\b",
        question,
        re.I,
    ):
        return False
    discovery = re.search(
        r"联网|网上|在线|查找|检索|搜索|找.{0,12}篇|引用|施引|引文|参考文献|"
        r"知网|万方|维普|外文|公开版|谷歌学术|学术搜索|下载|https?://|10\.\d{4,9}/|"
        r"arxiv|cnki|wos\b|chrome|web of science|taylor|springer|researchgate|"
        r"\b(?:find|online|web|search|download|citing|cited|references?|doi|look up)\b",
        question,
        re.I,
    )
    content = re.search(
        r"论文|文献|原文|全文|正文|文章|引文|摘要|引用|出处|查证|讲解|精读|arxiv|"
        r"\b(?:papers?|articles?|study|studies|publications?|doi|pdf|full[- ]?text)\b",
        question,
        re.I,
    )
    return bool(
        (discovery and content)
        or re.search(
            r"(?:那篇|这几篇|其中一篇|第.{1,3}篇|上面.{0,6}篇|前.{1,3}篇|这.{1,3}篇).{0,28}"
            r"(全文|原文|正文|讲解|读完|通读)|(?:read|explain) (?:one of them|the .{1,10} one) in full",
            question,
            re.I,
        )
    )


GUIDE = (
    "For external paper discovery use your native search or the requested site. "
    "Respect the user's site, paper, rank, and selection. Find the candidate there first. "
    "Use complete text already obtained. For an article found in the user's browser, "
    "first read the full HTML or PDF there in that same authorized session. "
    "If that fails, or when starting from public search or a citation index, "
    "use agent_for_research.read_public_paper "
    "with its exact title and an observed public HTTPS article or PDF URL. Prefer the PDF. "
    "Set selection by meaning: choose_one for any one suitable article, specific for a fixed "
    "paper, multiple for several. Do not repeat failed routes. "
    "Do not automate sign-in or verification. "
    "Close only temporary tabs you created. Stop searching when enough full texts are found. "
    "Never send local content, private links, cookies or credentials. This tool cannot "
    "control the browser. Do not run commands, write code, or create files to fetch papers. "
    "Follow next_offset in order with the same title and URL to the end. "
    "When stop_search is true, report the gap and stop. Otherwise on unavailable, "
    "use an untried route via your own authorized reader or signed-in browser for that same "
    "paper. Decide from the user's intent: when any one paper is acceptable try another "
    "eligible candidate if necessary. For multiple papers keep a list of titles already "
    "verified, and continue only for missing papers. If a title has an accessible full text "
    "read it now, rather than gathering another set of search results. "
    "Do not repeat failed requests, change the requested site, or use the Zotero browser bridge. "
    "Cite the actual article. For a full reading cover all parts, including the beginning and "
    "appendices. Report any gaps. Never claim complete coverage from partial evidence.\n"
)


class PublicReading:
    def __init__(self, turn, client, question, kind):
        self.turn = turn
        self.policy = client.check_policy
        self.limits = public_pdf.site_limits(question)
        self.kind = kind
        self.lock = threading.Lock()
        self.closed = False
        self.attempts = {}
        self.ends = {}
        self.selection = ""
        self.pinned = ""
        self.selected = None

    def check(self):
        if self.closed or self.turn.cancelled.is_set():
            raise ValueError("client_task_not_active")
        if self.policy:
            self.policy()

    def close(self):
        self.closed = True
        with self.lock:
            self.attempts.clear()
            self.ends.clear()

    def call(self, title, url, offset, selection="unspecified"):
        with self.lock:
            self.check()
            resolved = public_pdf.public_url(url)
            if (
                not resolved
                or len(normal(title)) < 8
                or not public_pdf.permitted(resolved, self.limits)
            ):
                return {"status": "unavailable", "reason": "unsupported_public_link"}
            key = (resolved, normal(title))
            if not self.selection and selection != "unspecified":
                self.selection = selection
            if self.selected and self.selected != key:
                return {
                    "status": "read_in_order",
                    "reason": "paper_already_selected",
                    "url": self.selected[0],
                    "next_offset": self.ends.get(self.selected, 0),
                }
            if self.selection == "specific":
                self.pinned = self.pinned or key[1]
                if self.pinned != key[1]:
                    return {"status": "unavailable", "reason": "fixed_paper_only"}
            if key in self.attempts and self.attempts[key] is None:
                return {
                    "status": "unavailable",
                    "reason": "no_verified_public_text",
                    "already_checked": True,
                    "next_action": (
                        "Use another source for this same paper, or report what is missing."
                        if self.selection == "specific"
                        else "Use a different source, or another eligible paper if the user permits it."
                    ),
                }
            if key not in self.attempts:
                if offset:
                    raise ValueError("first_request_requires_offset_zero")
                self.check()
                body = public_pdf.text_copy(resolved, title, self.check)
                self.check()
                self.attempts[key] = body
                if body and self.selection in ("choose_one", "specific"):
                    self.selected = key
                self.turn.store.record_event(
                    self.turn.task_id,
                    "客户端",
                    "核对公开全文",
                    dict(
                        site=urlsplit(resolved).hostname,
                        matched=bool(self.attempts[key]),
                    ),
                )
            paper = self.attempts[key]
            if not paper:
                return {"status": "unavailable", "reason": "no_verified_public_text"}
            text = paper["text"]
            end = self.ends.get(key, 0)
            if offset > end or offset >= len(text):
                return {
                    "status": "read_in_order",
                    "next_offset": end if end < len(text) else None,
                }
            limit = 96000 if self.kind == "antigravity" else INLINE_BYTES
            stop = min(len(text), offset + limit)
            reply = {k: v for k, v in paper.items() if k != "text"}
            reply.update(status="verified_text", offset=offset, total_chars=len(text))
            while True:
                reply.update(
                    text=text[offset:stop],
                    next_offset=stop if stop < len(text) else None,
                    stop_search=stop == len(text)
                    and self.selection in ("specific", "choose_one"),
                )
                if (
                    self.kind == "antigravity"
                    or len(inline_json(reply).encode()) <= INLINE_BYTES
                ):
                    break
                stop = offset + (stop - offset) * 3 // 4
                if stop <= offset:
                    raise ValueError("public_read_metadata_too_large")
            self.check()
            self.ends[key] = max(end, stop)
            self.turn.store.record_event(
                self.turn.task_id,
                "客户端",
                "交付公开论文正文",
                dict(
                    title=title[:220],
                    start=offset,
                    end=stop,
                    total=len(text),
                    pages=paper["pages"],
                ),
            )
            return reply

    def incomplete(self):
        with self.lock:
            return [
                (paper["title"], end, len(paper["text"]))
                for key, end in self.ends.items()
                if (paper := self.attempts[key]) and end < len(paper["text"])
            ]


def prepare(client, turn, question, kind):
    if client.permissions.metadata_only or not eligible(question):
        return
    turn.public_reading = PublicReading(turn, client, question, kind)
    client.mcp["env"]["ZRA_PUBLIC_PAPER"] = turn.task_id
    client.prompt = GUIDE + client.prompt


def gaps(turn, question):
    guided = getattr(turn, "agy_reading", None)
    public = getattr(turn, "public_reading", None)
    if not full_reading.requested(question) and not any(
        getattr(tool, "selection", "") in ("specific", "choose_one", "multiple")
        for tool in (guided, public)
    ):
        return []
    if guided and guided.body and guided.delivered_end < len(guided.body["text"]):
        return [(guided.body["title"], guided.delivered_end, len(guided.body["text"]))]
    return public.incomplete() if public else []
