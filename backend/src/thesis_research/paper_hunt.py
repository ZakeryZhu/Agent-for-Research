"""Track requested papers and distinct results across tools."""

from contextlib import contextmanager
import time
from typing import Literal

Selection = Literal["choose_one", "specific", "multiple", "lookup", "unspecified"]
INSTRUCTIONS = (
    "首次检索或读文献时根据用户完整意图传 selection，之后沿用。"
    "找任意一篇合适的全文选 choose_one，指定单篇全文选 specific，多篇全文选 multiple，"
    "只查题录、摘要、片段或普通网页选 lookup。用户指定的论文、范围、排名和网站必须遵守。"
    "choose_one 时优先挑方向相关、有全文入口的候选，可以同一轮对多个合适候选分别调用 "
    "read_online_paper(source)。浏览器候选先用原浏览器读取，失败后核对同篇公开副本。"
    "选定 WoS 论文后直接用 read_online_paper(source) 取全文，不要反复打开题录或另搜它的题名。"
    "登录或验证等用户本人完成后继续同一篇。仅确认无法访问、无正文或超时才尝试其他入口，"
    "choose_one 可换同范围其他候选，specific 只换同篇入口。"
    "多篇全文首次传 target_count 表示用户要读的篇数，不是候选数量，未指定数量可省略。"
    "逐篇用原 source 收齐正文，达到要求后停止。不要循环重搜同一批结果或用摘要冒充全文。"
)


class HaltAcquisition(Exception):
    """Do not swallow deadline or gate signals in link-level ValueError retries."""


class SearchClock:
    def __init__(self):
        self.waited = 0.0
        self.waiting = False

    @contextmanager
    def verification(self):
        """Track the human handoff. Cancellation still runs on every poll."""
        started = time.monotonic()
        self.waiting = True
        try:
            yield
        finally:
            self.waited += time.monotonic() - started
            self.waiting = False


class PaperHunt:
    def __init__(self, reader, log):
        self.reader = reader
        self.log = log
        self.clock = SearchClock()
        self.mode = ""
        self.selected = ""
        self.pinned = ""
        self.pinned_source = ""
        self.excluded = {}
        self.stopped = ""
        self.failed_links = set()
        self.read_timeouts = set()
        self.poll_copies = None
        self.target_count = 0
        self.verified = {}
        self.results_seen = set()
        self.queries = {}
        self.opened = {}

    def configure(self, selection, whole, target_count=0):
        if (
            selection != "unspecified"
            and self.mode in ("", "lookup")
            and selection != self.mode
        ):
            self.mode = selection
            self.log("检索目标", {"selection": selection})
        if self.mode == "multiple" and not self.target_count and target_count > 1:
            self.target_count = target_count
            self.log("请求全文篇数", {"count": target_count})
        return self.mode != "lookup" if self.mode else whole

    def source_of(self, url):
        for key, paper in self.reader.papers.items():
            if key not in self.reader.exposed:
                continue
            if url in (paper.get("url"), paper.get("pdf_url")) or any(
                link.get("url") == url for link in paper.get("source_links", ())
            ):
                return key
        return ""

    def identity(self, source):
        record = self.reader.papers.get(source, {})
        return (record.get("doi") or record.get("title") or source).casefold().strip()

    def delivered_sources(self):
        r = self.reader
        return [
            s
            for s in self.verified.values()
            if r.pages.get(s)
            and not r.papers[s].get("body_truncated")
            and all((s, i) in r.delivered for i in range(len(r.pages[s])))
        ]

    def _catalogue(self, result, query):
        rows = result.get("candidates", ())
        if not rows:
            return result
        found = {self.identity(row["source"]) for row in rows if row.get("source")}
        fresh = found - self.results_seen
        self.results_seen.update(found)
        if query:
            self.queries[query] = result
        self.log("候选去重", {"new": len(fresh), "total": len(self.results_seen)})
        if found and not fresh:
            return result | {
                "status": "未新增论文。请直接读未尝试的候选，或按返回的下一页继续，无可用入口时说明缺口。"
            }
        return result

    @contextmanager
    def scope(self, key):
        reader = self.reader
        original = reader.check
        waited = self.clock.waited

        def checked():
            original()
            if self.clock.waiting:
                return
            if self.poll_copies and self.clock.waited == waited:
                self.poll_copies()
                if self.selected:
                    raise HaltAcquisition("selected")

        reader.check = checked
        reader.hunt = self
        try:
            checked()
            yield
            checked()
        finally:
            reader.check = original
            reader.hunt = None

    def reject(self, reason, source):
        one = self.mode == "choose_one"
        status = {
            "link_timeout": "该链接没有及时响应，请换入口，不要重复打开此链接。",
            "record_timeout": "题录页未能及时打开，勿重复读取该入口。",
            "permission": "当前工具未获授权，停止尝试；不要代替用户授权。",
            "verification_lost": "验证页面已关闭或连接中断，未能继续当前文献。请保留原页面后重试。",
            "denied": "当前入口没有可访问正文。",
            "pinned": "用户指定了文献，只能检查同一篇的其他入口。",
            "selected": "已取得正文，停止搜索，使用返回的 selected 继续阅读。",
            "repeated": "该入口已尝试过。",
        }[reason]
        if source and reason in {"denied", "record_timeout"} and one:
            self.excluded[self.identity(source)] = reason
        if reason in {"permission", "verification_lost"}:
            self.stopped = reason
        alternatives = []
        next_search = None
        if (
            not self.stopped
            and not self.selected
            and reason not in {"pinned", "link_timeout"}
        ):
            status += (
                "请从同一范围改选另一篇相关论文。"
                if one
                else "只可尝试同一篇的其他可用入口。"
            )
            if one:
                known = set(self.reader.exposed)
                for cache_key, ids in self.reader.searches.items():
                    if source not in ids:
                        continue
                    alternatives = [
                        self.reader.papers[s]
                        for s in ids
                        if s in known
                        and s in self.reader.papers
                        and s != source
                        and self.identity(s) not in self.excluded
                    ]
                    alternatives.sort(
                        key=lambda p: (
                            not (
                                p.get("pdf_url")
                                or "open access" in p.get("snippet", "").lower()
                            )
                        )
                    )
                    next_page = getattr(self.reader, "_browser_search_next", {}).get(
                        cache_key
                    )
                    if next_page:
                        query, domains = cache_key
                        next_search = dict(
                            query=query, domains=[domains[0]], page=next_page
                        )
                    break
        self.log("检索进展", {"source": source, "reason": reason})
        return dict(
            source=source,
            status=status,
            fulltext_status=reason,
            candidates=[],
            links=[],
            selected=self.selected or None,
            next_search=next_search,
            alternative_candidates=self.reader._catalogue_entries(alternatives[:5])
            if alternatives
            else [],
        )

    def run(self, action, source, call, url="", request_key=None):
        reader = self.reader
        source = source or (self.source_of(url) if url else "")
        key = self.identity(source) if source else url
        paper = reader.papers.get(source, {})
        if self.selected and (action != "read" or source != self.selected):
            return self.reject("selected", source)
        if (
            self.target_count
            and len(self.verified) >= self.target_count
            and (action != "read" or source not in self.verified.values())
        ):
            return dict(
                candidates=[],
                links=[],
                fulltext_status="targets_found",
                sources=list(self.verified.values()),
                status="已取得所需篇数。按 sources 补读未交付片段。",
            )
        if action == "search" and request_key in self.queries:
            return self._catalogue(self.queries[request_key], request_key)
        route = (source, url, request_key)
        if action == "open" and url and route in self.opened:
            return self.opened[route] | {
                "status": "这个入口已经打开过，请读取正文或尝试其他已发现的入口。"
            }
        if self.pinned and key and key != self.pinned and source != self.pinned_source:
            return self.reject("pinned", source)
        if self.mode == "specific" and source and source in reader.exposed:
            self.pinned_source = self.pinned_source or source
            self.pinned = self.pinned or key
            key = self.pinned
        ready = (
            paper.get("sections")
            and paper.get("fetch_checked")
            and not paper.get("body_truncated")
        )
        if not ready and self.stopped:
            return self.reject(self.stopped, source)
        if not ready and key in self.excluded:
            return self.reject(self.excluded[key], source)
        if not ready and action == "read" and key in self.read_timeouts:
            return self.reject("record_timeout", source)
        if url and (key, url) in self.failed_links:
            return self.reject("repeated", source)
        try:
            if ready and action == "read":
                result = call()
            else:
                with self.scope(key):
                    result = call()
        except HaltAcquisition as exc:
            if action == "read" and str(exc) == "link_timeout":
                self.read_timeouts.add(key)
                return self.reject("record_timeout", source)
            if url:
                self.failed_links.add((key, url))
            return self.reject(str(exc), source)
        if action == "search":
            return self._catalogue(result, request_key)
        if (
            action == "open"
            and url
            and (result.get("links") or result.get("candidates"))
        ):
            self.opened[route] = result
        if not source and action == "open":
            source = next(
                (
                    p["source"]
                    for p in result.get("candidates", ())
                    if p.get("source") in reader.papers
                ),
                "",
            )
        paper = reader.papers.get(source, {})
        if self.mode == "specific" and source and not self.pinned and paper:
            self.pinned_source = source
            self.pinned = self.identity(source)
        if paper.get("browser_access_status") == "access_denied" and not paper.get(
            "sections"
        ):
            return self.reject("denied", source)
        if (
            self.mode == "choose_one"
            and action == "read"
            and source in reader.exposed
            and result.get("fulltext_status")
            in ("attempted_no_body", "no_reading_link", "preview_only")
            and not paper.get("sections")
        ):
            return self.reject("denied", source)
        if (
            source
            and self.mode in ("choose_one", "specific", "multiple")
            and paper.get("sections")
            and not paper.get("body_truncated")
            and paper.get("source_kind") != "webpage"
        ):
            if self.mode == "multiple":
                self.verified.setdefault(self.identity(source), source)
            else:
                self.selected = source
        return result
