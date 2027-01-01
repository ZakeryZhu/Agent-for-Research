"""Browser transport using the existing online evidence, paging and citation flow."""

import re
import time
from contextlib import contextmanager, nullcontext
from urllib.parse import urlsplit, unquote
from thesis_research.tinyfish import (
    OnlinePaperReader,
    EXTRACTOR_VERSION,
    same_paper,
    _merge_location,
    _source_urls,
    _identity,
    _canonical_url,
    sanitize_cached_paper,
)
from thesis_research.paper_hunt import HaltAcquisition
from .browser_bridge import safe_url
from .wos_recovery import (
    _WOS_HOSTS,
    _WOS_PENDING,
    _wos_record,
    late_results,
    request_page,
)
from .browser_sites import host_matches, requested_domains, site_domain
from . import public_pdf
from .public_race import PublicRace
from .fulltext_links import (
    direct_pdf_url,
    ordered_links,
    reading_priority,
    source_pdf_url,
)

# The store extension reports this condition as text, not a status code.
_MISSING_FULLTEXT_LINK = {
    "当前页面未找到此前记录的全文入口；请刷新来源链接后继续。",
    "The previously recorded full-text link is absent from this page. Refresh the source links to continue.",
}


def _access_notice(text):
    # These are publisher navigation controls, even when presented as
    # a section. Never treat an article discussing access as a paywall.
    return bool(
        re.fullmatch(
            r"(?i)(?:view (?:all )?access and purchase options (?:for|to) this article|"
            r"get full access to this article|sign in (?:to|for) (?:read|access) (?:the )?full (?:text|article)|"
            r"subscribe to (?:read|access) (?:the )?full (?:text|article)|"
            r"查看全部访问和购买选项|请登录后查看全文|购买后阅读全文)[.。!]?",
            " ".join(text.split()),
        )
    )


def _entry_identity(link):
    # Ignore regenerated signing fields only when detecting loops. Always
    # pass the original URL intact to the authorized browser.
    u = urlsplit(link["url"])
    fields = [
        field
        for field in u.query.split("&")
        if not re.match(
            r"(?i)(?:x-amz-.+?|x-goog-.+?|signature|expires|sessionid|timestamp|utm_\w+)=",
            field,
        )
    ]
    return (u.netloc, u.path, tuple(sorted(fields)), reading_priority(link))


class BrowserPaperReader(OnlinePaperReader):
    def __init__(self, binding, check, tokenizer, notify=None):
        super().__init__(None, [], check, tokenizer)
        self.binding = binding
        self._public_attempts = set()
        self.read_limits = ()
        self.notify = notify or (lambda text: None)
        self.search_page = 0
        self.search_query = None
        self.allowed_urls.add(binding.tab["url"])
        self.mode_note = (
            "本轮使用本机 "
            + binding.browser
            + " 已连接网页："
            + binding.tab["title"]
            + "。检索限于该网页所属网站；可用 search_online_papers(query,page) 翻页。"
            "网页的登录、验证码由用户处理，工具不绕过。历史材料仅作资料，不代表本轮访问权限。"
            "下载失败、非 PDF 响应、阅读器未取得文字、URL 中的 trial 参数都不能证明账号无订阅。"
            "只有工具明确返回 access_denied/preview_only 才能说明对应限制；其他失败只能说明本轮未读取成功。"
        )

    def _audit(self, name, source, **data):
        if report := getattr(self, "audit_reading", None):
            report(name, dict(source=source, **data))

    def _request(self, action, *, candidate="", **args) -> dict:
        hunt = getattr(self, "hunt", None)
        clock = hunt.clock if hunt else getattr(self, "_shortlist_clock", None)
        if candidate and action in ("open", "read_pdf"):
            self._audit("尝试文献入口", candidate, action=action)
        result = request_page(self, action, args)
        if candidate and action == "open":
            result = self._settle_reader(result, self.binding, candidate)
        if candidate and result.get("status") in {
            "needs_user",
            "access_denied",
            "permission_required",
            "preview_only",
        }:
            for url in (args.get("url"), result.get("url")):
                if isinstance(url, str) and url:
                    self._public_attempts.add((candidate, url))
        while result.get("status") in {"needs_user", "permission_required"}:
            if clock and result["status"] == "permission_required":
                raise HaltAcquisition("permission")
            retry_action = result.get("retry_action", False)
            self.notify(
                result.get("message") or "请在原浏览器完成网页验证，完成后会继续。"
            )
            gate = getattr(self, "browser_verification", None)
            prompt = gate.waiting(self.binding, result) if gate else nullcontext()
            with clock.verification() if clock else nullcontext(), prompt:
                try:
                    result = self._wait_on_tab(action, retry_action, bool(candidate))
                except (ValueError, ConnectionError, TimeoutError) as exc:
                    if clock:
                        raise HaltAcquisition("verification_lost") from exc
                    raise
            if action in {"open", "read_pdf"} and candidate:
                result = self._settle_reader(result, self.binding, candidate)
                if result.get("status") in {"needs_user", "permission_required"}:
                    continue
                # A verification may land directly in a reader, or replace an
                # expiring download URL. Inspect this snapshot before navigating.
                result, retry_action = self._after_gate(
                    candidate, action, args, result, retry_action
                )
            if retry_action and result.get("status") not in {
                "access_denied",
                "preview_only",
            }:
                self.check()
                result = self.binding.request(action, self.check, **args)
                if candidate and action == "open":
                    result = self._settle_reader(result, self.binding, candidate)
        if result.get("error"):
            raise ValueError(str(result["error"])[:300])
        if (
            hunt
            and hunt.mode == "choose_one"
            and result.get("status") == "access_denied"
        ):
            raise HaltAcquisition("denied")
        return result

    def _settle_reader(self, page, binding, source):
        """A CNKI XML viewer can render only the first chapters after login."""
        url = urlsplit(page.get("url") or "")
        if (
            not host_matches(url.hostname or "", "cnki.net")
            or url.path.rstrip("/") != "/reader/xml"
            or page.get("status")
            in {"access_denied", "preview_only", "needs_user", "permission_required"}
            or len(page.get("candidates", [])) != 1
        ):
            return page
        row = page["candidates"][0]
        sections = row.get("sections") or []
        if not sections:
            return page

        def size(parts):
            return sum(len(s["text"]) for s in parts)

        def ending(parts):
            return re.search(
                r"结论|结语|总结|结束语|展望|余论|conclusion",
                parts[-1].get("title", ""),
                re.I,
            )

        if (
            ending(sections)
            and not page.get("loading")
            and not row.get("body_truncated")
        ):
            return page

        # Accept a replacement snapshot only on the same document. Never
        # concatenate snapshots: later ones repeat the earlier paragraphs.
        initial = size(sections)
        quiet = 0
        while quiet < 4:
            self.check()
            time.sleep(0.8)
            self.check()
            other = binding.request("snapshot", self.check)
            if other.get("status") in {
                "needs_user",
                "permission_required",
                "access_denied",
                "preview_only",
            }:
                return other
            if other.get("error") or other.get("url") != page["url"]:
                break
            rows = other.get("candidates", [])
            if len(rows) != 1 or not same_paper(row, rows[0]):
                break
            parts = rows[0].get("sections") or []
            if size(parts) > size(sections):
                quiet = 0
            else:
                quiet += 1
            if size(parts) >= size(sections):
                page, row, sections = other, rows[0], parts
            if (
                ending(sections)
                and not page.get("loading")
                and not row.get("body_truncated")
            ):
                break
        # When a reader stalls in introductory material the normal same-paper
        # walk must continue to PDF or original-layout reading, if available.
        early = re.search(
            r"研究问题|语料与问题|研究语料|研究方法|研究设计|理论基础|文献综述|引言|绪论|"
            r"研究背景|研究工具|研究假设|方法与材料|introduction|methodology|research questions",
            sections[-1].get("title", ""),
            re.I,
        )
        incomplete = bool(
            row.get("body_truncated")
            or page.get("loading")
            or (not ending(sections) and (early or size(sections) < 1600))
        )
        self._audit(
            "核对知网正文加载",
            source,
            first=initial,
            final=size(sections),
            sections=len(sections),
            incomplete=incomplete,
        )
        if incomplete:
            return page | {"candidates": [row | {"body_truncated": True}]}
        return page

    def _after_gate(self, source, action, args, page, retry):
        url = safe_url(page.get("url") or args["url"])
        if not public_pdf.permitted(url, self.read_limits):
            raise ValueError("只可在用户限定的网站内阅读。")
        restricted = page.get("status") in {"access_denied", "preview_only"}
        links = [l for l in page.get("links", []) if reading_priority(l) >= 70]
        if direct_pdf_url(url) and not restricted:
            # Chrome may report just the URL of its PDF viewer.
            links = [{"url": url, "text": "PDF"}, *links]
            page = page | {"links": [links[0], *page.get("links", [])]}
        body = any(
            s.get("text") and not _access_notice(s["text"])
            for c in page.get("candidates", [])
            for s in c.get("sections", [])
            if isinstance(s, dict)
        )
        self._audit(
            "验证后检查入口",
            source,
            action=action,
            restricted=restricted,
            body=body,
            pdf=sum(reading_priority(l) == 90 for l in links),
            other=sum(reading_priority(l) != 90 for l in links),
        )
        if restricted:
            return page, False
        if action == "open":
            # A challenge on the parent still requires the original click if
            # it is the only remaining route to the target.
            resume = (
                retry
                and not body
                and not (url == args["url"] and page.get("kind") == "article")
                and (not links or any(l.get("url") == args["url"] for l in links))
            )
            return page, resume
        if not (body or links):
            return page, True
        if not body and any(l.get("url") == args["url"] for l in links):
            if direct_pdf_url(url) and url == args["url"]:
                args.pop("from_url", None)
            return page, True
        # Feed the new page through the exact same title, DOI and scope checks
        # as a normal browser open. A snapshot is never a PDF file ticket.
        self._accept_page(page, url, source, 1)
        return {"status": "verified_landing"}, False

    def _wait_on_tab(self, action, retry_action, settle_article=False):
        """Observe the original page. Only the user can clear a challenge."""
        ready_after = None
        metadata_since = None
        while True:
            self.check()
            time.sleep(0.5)
            self.check()
            page = self.binding.request("snapshot", self.check)
            if gate := getattr(self, "browser_verification", None):
                gate.observe(page)
            if page.get("status") == "permission_required" and (
                getattr(self, "hunt", None) or getattr(self, "_shortlist_clock", None)
            ):
                raise HaltAcquisition("permission")
            if page.get("status") in {"needs_user", "permission_required"}:
                ready_after = metadata_since = None
                time.sleep(1)
                continue
            if page.get("error"):
                raise ValueError(str(page["error"])[:300])
            if page.get("status") in {"access_denied", "preview_only"}:
                return page
            # Verification can redirect through a temporary blank shell.
            if action in {"search", "next"}:
                if (retry_action and page.get("search_ready")) or page.get(
                    "kind"
                ) == "results":
                    return page
            elif action in {"open", "read_pdf"}:
                rows = page.get("candidates", [])
                if (
                    any(
                        s.get("text") and not _access_notice(s["text"])
                        for c in rows
                        for s in c.get("sections", [])
                        if isinstance(s, dict)
                    )
                    or direct_pdf_url(page.get("url") or "")
                    or any(reading_priority(l) >= 70 for l in page.get("links", []))
                ):
                    return page
                if action == "read_pdf" and page.get("kind") == "article" and not rows:
                    return page
                if rows and not page.get("loading"):
                    if not settle_article:
                        return page
                    if metadata_since is None:
                        metadata_since = time.monotonic()
                    elif time.monotonic() - metadata_since >= 3:
                        return page
                else:
                    metadata_since = None
            else:
                return page
            if ready_after is None:
                ready_after = time.monotonic() + 20
            if time.monotonic() >= ready_after:
                if action == "open":
                    raise ValueError(
                        "网页验证已结束，但文献页面仍未载入；尚未取得正文，请稍后重试。"
                    )
                raise ValueError(
                    "网页验证已结束，但检索结果仍未载入；请重试相同检索，不能据此判断没有相关文献。"
                )

    def _clean_body(self, paper):
        """Validate live and legacy body data before it can suppress full-text discovery."""
        changed = sanitize_cached_paper(paper)
        sections = paper.get("sections", [])
        preview = re.compile(
            r"^this is a preview of subscription content[,.;]?\s*"
            r"log in via an institution\s*to check access[.!]?$",
            re.I,
        )
        previews = [s for s in sections if preview.fullmatch(s.get("text", "").strip())]
        if previews:
            paper["browser_preview_message"] = (
                "网页仅提供订阅内容预览，尚未取得主体正文。"
            )
        clean = [
            s
            for s in sections
            if not _access_notice(s.get("text", ""))
            and not re.fullmatch(
                r"\s*(?:key\s*words?|关键词|download\s*pdf|full\s*(?:text|article)|"
                r"get\s*access|log\s*in|sign\s*in)\s*[:：]?\s*",
                s.get("text", ""),
                re.I,
            )
            and s not in previews
        ]
        if clean != sections:
            paper["sections"] = clean
            changed = True
        if changed:
            source = paper["source"]
            self.pages.pop(source, None)
            self.issued = {k: v for k, v in self.issued.items() if v[0] != source}
            self.delivered = {v for v in self.delivered if v[0] != source}
            if not paper.get("sections"):
                for key in (
                    "body_read",
                    "conclusion_read",
                    "ending_read",
                    "browser_fulltext_status",
                ):
                    paper.pop(key, None)
        return changed

    def _ingest(self, page, source=""):
        candidates = []
        for entry in page.get("candidates", [])[:100]:
            title = str(entry.get("title", "")).strip()[:500]
            if not title:
                continue
            try:
                url = safe_url(entry.get("url"))
            except ValueError:
                continue
            if page.get("kind") == "article" and not public_pdf.permitted(
                url, self.read_limits
            ):
                continue
            self.allowed_urls.add(url)
            row = {
                "title": title,
                "url": url,
                "authors": [str(x)[:160] for x in entry.get("authors", [])[:30]],
                "year": entry.get("year"),
                "venue": str(entry.get("venue", ""))[:300],
                "doi": str(entry.get("doi", ""))[:200],
                "snippet": str(entry.get("snippet", ""))[:1000],
                "pdf_url": url if direct_pdf_url(url) else "",
                "transport": "local_browser",
            }
            if source and source in self.papers:
                existing = self.papers[source]
                if existing.get("source_kind") == "webpage":
                    # The browser adapter reports page contents, not scholarly
                    # identity. Preserve an existing web source's category; the
                    # URL match below still rejects an unrelated destination.
                    row["source_kind"] = "webpage"
                # A navigation destination must actually identify the requested paper.
                if not same_paper(existing, row):
                    continue
            else:
                existing = next(
                    (p for p in self.papers.values() if same_paper(p, row)), None
                )
                if existing is None and page.get("kind") == "results":
                    # A previous public-search batch was already classified as web.
                    # Match a file/landing pair, never two generic web pages.
                    existing = next(
                        (
                            p
                            for p in self.papers.values()
                            if p.get("source_kind") == "webpage"
                            and direct_pdf_url(p["url"]) != bool(row["pdf_url"])
                            and urlsplit(p["url"]).hostname == urlsplit(url).hostname
                            and len(_identity(title)) >= 12
                            and same_paper(p | {"source_kind": ""}, row)
                        ),
                        None,
                    )
            if existing is None:
                existing = row | {"source": f"〔网{len(self.papers) + 1}〕"}
                self.papers[existing["source"]] = existing
            else:
                existing["transport"] = "local_browser"
                _merge_location(existing, row)
                if (
                    not source
                    and not row["pdf_url"]
                    and direct_pdf_url(existing["url"])
                ):
                    # Keep the landing page as the fallback whichever result arrived first.
                    existing.setdefault("pdf_url", existing["url"])
                    existing["url"] = url
                    existing["alternate_urls"] = [
                        u for u in existing.get("alternate_urls", []) if u != url
                    ]
                for key in ("authors", "year", "venue", "doi"):
                    if row.get(key) and not existing.get(key):
                        existing[key] = row[key]
            if entry.get("alternate_titles"):
                existing["alternate_titles"] = list(
                    dict.fromkeys(
                        [
                            *existing.get("alternate_titles", []),
                            *[
                                str(t)[:500]
                                for t in entry["alternate_titles"][:5]
                                if str(t).strip()
                            ],
                        ]
                    )
                )[:10]
            if entry.get("abstract"):
                existing["abstract"] = str(entry["abstract"])[:20000]
                existing["abstract_truncated"] = len(str(entry["abstract"])) > 20000
            readable = page.get("status") not in {"access_denied", "preview_only"}
            if entry.get("sections") and readable:
                # Only explicit article-body containers are eligible, never the whole result page.
                sections = [
                    {
                        "title": str(s.get("title", "未分节正文"))[:95],
                        "text": str(s.get("text", "")),
                    }
                    for s in entry["sections"]
                    if isinstance(s, dict) and s.get("text")
                ]
                if sections and sections != existing.get("sections"):
                    existing["sections"] = sections
                    existing.pop("browser_access_status", None)
                    existing.pop("browser_access_message", None)
                    self.pages.pop(existing["source"], None)
                    self.issued = {
                        k: v
                        for k, v in self.issued.items()
                        if v[0] != existing["source"]
                    }
                    self.delivered = {
                        v for v in self.delivered if v[0] != existing["source"]
                    }
            if page.get("kind") == "article":
                self._clean_body(existing)
                existing.update(fetch_checked=True, extractor_version=EXTRACTOR_VERSION)
                if (entry.get("sections") and readable) or not existing.get("sections"):
                    existing.update(
                        read_url=url, body_truncated=bool(entry.get("body_truncated"))
                    )
            if not any(p is existing for p in candidates):
                candidates.append(existing)
        return candidates

    def search(self, query, domains=(), page=1, *, domain_type="research_paper"):
        self.check()
        if domain_type not in ("web", "research_paper"):
            raise ValueError("domain_type 只能为 web 或 research_paper。")
        host = urlsplit(self.binding.tab["url"]).hostname
        if domains and not any(host == d or host.endswith("." + d) for d in domains):
            raise ValueError("指定网站与已连接网页不一致，请连接目标网站后继续")
        if type(page) is not int or page < 1:
            raise ValueError("page 从 1 开始")
        query = query.strip()
        cache_key = (query, (host, "browser-page-" + str(page)))
        if cache_key in self.searches:
            return {
                "candidates": self._catalogue_entries(
                    self.papers[s] for s in self.searches[cache_key]
                ),
                "page": page,
                "next_page": getattr(self, "_browser_search_next", {}).get(cache_key),
                "status": "复用本任务这页真实检索结果；可用下一页或其他检索词。",
            }
        if page == 1:
            failed = getattr(self, "_stalled_searches", set())
            key = (host, " ".join(query.casefold().split()))
            if key in failed:
                raise ValueError(
                    "该检索未能载入，尚不能判断命中数。请精简主题词，勿原样重复。"
                )
            try:
                result = self._request("search", query=query)
            except ValueError as exc:
                if host not in _WOS_HOSTS or str(exc) not in _WOS_PENDING:
                    raise
                result = late_results(self, query)
                if not result:
                    if getattr(self, "hunt", None):
                        failed.add(key)
                        self._stalled_searches = failed
                        raise ValueError(
                            "WoS 结果页未能载入，无法判断命中数。请精简主题词，勿原样重复。"
                        ) from exc
                    raise
            self.search_query, self.search_page = query, 1
        elif query == self.search_query and page == self.search_page + 1:
            result = self._request("next")
            self.search_page = page
        else:
            raise ValueError("请从 page=1 发起检索，然后使用返回的 next_page 顺序翻页")
        rows = self._ingest(result)
        # A verification/redirect shell is not a successful empty search and
        # must not poison repeat searches in this task's cache.
        if result.get("kind") != "results" and not rows:
            raise ValueError(
                "网站尚未返回检索结果；请重试相同检索，或等待页面载入。未确认无匹配文献。"
            )
        self.searches[cache_key] = [r["source"] for r in rows]
        if not hasattr(self, "_browser_search_next"):
            self._browser_search_next = {}
        self._browser_search_next[cache_key] = (
            page + 1 if result.get("has_next") else None
        )
        return {
            "candidates": self._catalogue_entries(rows),
            "page": page,
            "next_page": page + 1 if result.get("has_next") else None,
            "status": result.get("message")
            or "本机浏览器返回的题录；选中后打开来源读取原始摘要和正文。",
        }

    def wos_read_target(self, url, source="", location=0, link_page=1):
        """An exact record selected from this turn, never arbitrary links or mirrors."""
        if location or link_page != 1 or not _wos_record(url):
            return ""
        if not public_pdf.permitted(safe_url(url), self.read_limits):
            return ""
        for group in self.searches.values():
            for key in group:
                if (
                    (not source or source == key)
                    and key in self.task_exposed
                    and key in self.exposed
                    and self.papers.get(key, {}).get("url") == url
                ):
                    return key
        return ""

    def _refresh_wos_link(self, source, origin, url):
        """Recover a rotated publisher URL on the same leased WoS reading tab."""
        paper = self.papers.get(source)
        if not paper or not origin or origin != paper.get("url"):
            return None
        if not _wos_record(origin) or urlsplit(url).netloc != "ct.prod.getft.io":
            return None
        original = next(
            (
                link
                for link in paper.get("source_links", [])
                if link["url"] == url and link.get("from_url") == origin
            ),
            None,
        )
        if not original or reading_priority(original) != 70:
            return None

        # Re-read the record, never the search page. Do not ingest unverified
        # links or match by URL alone, which could accept a redirect or stale DOM.
        self.check()
        page = self._request("open", url=origin, expected_body=False)
        rows = page.get("candidates", [])
        if (
            page.get("url") != origin
            or page.get("kind") != "article"
            or page.get("status") in {"access_denied", "preview_only"}
            or len(rows) != 1
            or rows[0].get("url") != origin
            or not same_paper(
                {k: paper.get(k, "") for k in ("title", "doi")},
                {k: rows[0].get(k, "") for k in ("title", "doi")},
            )
        ):
            return None
        matches = set()
        for link in page.get("links", [])[:300]:
            if link.get("text") != original["text"]:
                continue
            try:
                target = safe_url(link.get("url"))
            except ValueError:
                continue
            if urlsplit(target).netloc == "ct.prod.getft.io":
                matches.add(target)
        if len(matches) != 1 or url in matches:
            return None
        fresh = matches.pop()
        self.check()
        # Replace the stale entry rather than accumulating variants in the
        # automatic reader's candidate list. Keep its one-attempt-per-link rule.
        original["url"] = fresh
        self.allowed_urls.discard(url)
        self.allowed_urls.add(fresh)
        attempted = getattr(self, "_fulltext_attempts", {}).get(source, [])
        if url in attempted:
            attempted.append(fresh)
        return fresh

    def _has_readable_copy(self, paper):
        return (
            paper
            and paper.get("fetch_checked")
            and paper.get("sections")
            and not paper.get("body_truncated")
            and (
                paper.get("source") in self.pages
                or paper.get("transport") == "open_pdf"
            )
            and public_pdf.permitted(
                paper.get("read_url") or paper.get("url", ""), self.read_limits
            )
        )

    def _wos_lookup(self, paper):
        """Resolve only the selected WoS record, never substitute a discovery result."""
        from thesis_research.openalex import identifier

        doi = identifier(paper.get("doi") or "")
        routes = getattr(self, "routes", None)
        allow_copy = getattr(routes, "wos_copy_enabled", False)
        if (
            not (allow_copy or self.openalex_enabled)
            or self.read_limits
            or not doi.startswith("https://doi.org/")
            or not _wos_record(paper.get("url") or "")
            or getattr(getattr(self, "hunt", None), "mode", "")
            not in {"choose_one", "specific"}
        ):
            return None
        if not hasattr(self, "_wos_lookups"):
            self._wos_lookups = set()
        if doi in self._wos_lookups:
            return None
        self._wos_lookups.add(doi)
        key = getattr(routes, "wos_copy_key", None) if allow_copy else self.openalex_key
        return doi, key

    def _browser_first(self, paper):
        return bool(paper and paper.get("transport") == "local_browser")

    def _try_public_first(self, paper, url=""):
        # A browser result has an authorized session. Never probe its publisher
        # anonymously before trying the article and its actual reading links.
        return not self._browser_first(paper) and self._public_file(paper, url)

    def _public_file(self, paper, url="", *, defer=False):
        """Try a selected article only. Do not turn a search result list into N downloads."""
        if (
            not paper
            or not paper.get("title")
            or paper.get("is_retracted")
            or paper.get("source") not in self.exposed
            or getattr(self, "citation_plan", None)
        ):
            return False
        source = paper["source"]
        limits = self.read_limits
        if paper.get("sections") and not paper.get("body_truncated"):
            return paper.get("transport") == "open_pdf" and public_pdf.permitted(
                paper.get("read_url", ""), limits
            )
        if any(s == source for s, _ in self.delivered):
            return False
        links = [
            url,
            *(
                r.get("url")
                for r in paper.get("source_links", [])
                if isinstance(r, dict) and reading_priority(r)
            ),
        ]
        if self._browser_first(paper):
            # Include verified destinations learned after a DOI redirect, but
            # do not try the identical denied publisher URL without cookies.
            links.append(paper.get("read_url"))

        direct = [
            u
            for u in public_pdf.files(paper, links)
            if (source, u) not in self._public_attempts
            and public_pdf.permitted(u, limits)
        ]
        lookup = self._wos_lookup(paper)
        if not direct and not lookup:
            return False
        self.check()
        task = public_pdf.CopyRequest(
            paper["title"],
            direct,
            bool(paper.get("openalex_id")),
            lookup,
            {url for key, url in self._public_attempts if key == source},
        )
        self._public_attempts.update((source, u) for u in direct)
        if defer and (race := getattr(self, "_copy_race", None)):
            race.submit(source, task)
            return False
        hit = task(self.check)
        if not hit:
            return False
        self.check()
        self._accept_copy(source, hit)
        return True

    def _accept_copy(self, source, hit):
        actual, sections = hit
        paper = self.papers[source]
        for field in (
            "browser_access_status",
            "browser_access_message",
            "browser_fulltext_status",
            "browser_preview_message",
        ):
            paper.pop(field, None)
        paper.update(
            read_url=actual,
            sections=sections,
            body_truncated=False,
            transport="open_pdf",
            fetch_checked=True,
            extractor_version=EXTRACTOR_VERSION,
            source_kind="paper",
        )
        self.pages.pop(source, None)
        self.issued = {k: v for k, v in self.issued.items() if v[0] != source}
        if report := getattr(self, "on_route", None):
            report({"transport": "open_pdf", "site": site_domain(actual)})

    @contextmanager
    def public_batch(self, hunt):
        """Overlap an earlier browser miss with the next approved read only."""
        original = self.check
        with PublicRace() as race:

            def poll(timeout: float = 0):
                if hunt.selected or hunt.stopped or not race.pending:
                    return
                if hit := race.take(original, timeout=timeout):
                    source, body = hit
                    self._accept_copy(source, body)
                    hunt.selected = source
                    hunt.excluded.pop(hunt.identity(source), None)
                    hunt.log(
                        "检索进展", {"source": source, "reason": "verified_public_copy"}
                    )

            self._copy_race = race
            hunt.poll_copies = poll
            try:
                yield
                while race.pending and not (hunt.selected or hunt.stopped):
                    poll(0.08)
            finally:
                hunt.poll_copies = None
                self._copy_race = None

    def open_source(self, url, source="", location=0, link_page=1):
        self.check()
        url = safe_url(url)
        known = self.known_urls()
        if _canonical_url(url) not in {_canonical_url(x) for x in known}:
            raise ValueError("只能打开用户指定、实际检索结果或已读页面中出现的链接")
        if source and source not in self.exposed:
            raise ValueError("请使用已提供的来源编号")
        if link_page < 1:
            raise ValueError("link_page 从 1 开始")
        target = self.papers.get(source)
        if not public_pdf.permitted(url, self.read_limits):
            raise ValueError("只可在用户限定的网站内阅读。")
        if (
            target is not None
            and not location
            and link_page == 1
            and self._try_public_first(target, url)
        ):
            self.open_requests += 1
            return dict(
                url=target["read_url"],
                candidates=self._catalogue_entries([target]),
                links=[],
                link_count=0,
                next_link_page=None,
                availability="article_body",
                status="已直接取得公开 PDF 并核对题名，请按来源编号读取正文。",
            )
        if (
            target
            and url == target.get("url")
            and target.get("pdf_url")
            and target["pdf_url"] != url
            and not target.get("sections")
            and not location
            and link_page == 1
            and self._try_indexed_pdf(target)
        ):
            self.open_requests += 1
            return dict(
                url=target.get("read_url", target["pdf_url"]),
                candidates=self._catalogue_entries([target]),
                links=[],
                link_count=0,
                next_link_page=None,
                availability="article_body",
                status="PDF 正文已取得并核对题名；请按来源编号选读。",
            )
        if not source and direct_pdf_url(url):
            # A user-supplied/download URL is already an observed source; no
            # HTML page or scholarly metadata is required to read that file.
            existing = next(
                (
                    p
                    for p in self.papers.values()
                    if _canonical_url(url)
                    in {_canonical_url(u) for u in _source_urls(p)}
                ),
                None,
            )
            if existing is None:
                parts = unquote(urlsplit(url).path).strip("/").split("/")
                filename = next(
                    (part for part in reversed(parts) if part.lower().endswith(".pdf")),
                    "PDF · " + parts[-1],
                )
                existing = self._ingest(
                    {"candidates": [{"title": filename, "url": url}]}
                )[0]
                existing["source_kind"] = "webpage"
            source = existing["source"]
        self.open_requests += 1
        html_target = any(
            l["url"] == url and reading_priority(l) == 100
            for p in self.papers.values()
            for l in p.get("source_links", [])
        )
        origin = next(
            (
                l.get("from_url") or p["url"]
                for p in self.papers.values()
                for l in p.get("source_links", [])
                if l["url"] == url and reading_priority(l) and l.get("from_url")
            ),
            None,
        )
        pdf_link = next(
            (
                l
                for l in self.papers.get(source, {}).get("source_links", [])
                if l["url"] == url and reading_priority(l) == 90
            ),
            None,
        )
        direct_pdf = (
            source in self.papers
            and source_pdf_url(self.papers[source], url)
            and _canonical_url(url)
            in {_canonical_url(u) for u in _source_urls(self.papers[source])}
        )
        if direct_pdf:
            pdf_link = {"url": url, "text": "PDF"}
        if pdf_link:
            self._read_pdf(source, pdf_link)
            paper = self.papers[source]
            return {
                "url": url,
                "candidates": self._catalogue_entries([paper]),
                "links": [],
                "link_count": 0,
                "next_link_page": None,
                "availability": "article_body",
                "status": "PDF 正文已从来源链接取得；请按来源编号选读。"
                if direct_pdf
                else "PDF 正文已取得并核对题名；请按来源编号选读。",
            }
        try:
            result = self._request(
                "open",
                candidate=source,
                url=url,
                expected_body=html_target,
                **({"expected_reading": True} if source and origin else {}),
                **({"from_url": origin} if origin else {}),
            )
        except ValueError as exc:
            if str(exc) not in _MISSING_FULLTEXT_LINK:
                raise
            refreshed = self._refresh_wos_link(source, origin, url)
            if not refreshed:
                raise
            url = refreshed
            result = self._request(
                "open",
                candidate=source,
                url=url,
                expected_body=html_target,
                expected_reading=True,
                from_url=origin,
            )
        return self._accept_page(result, url, source, link_page)

    def _accept_page(self, result, url, source, link_page):
        if not public_pdf.permitted(result.get("url") or url, self.read_limits):
            raise ValueError("只可在用户限定的网站内阅读。")
        links = []
        for link in result.get("links", [])[:300]:
            try:
                target = safe_url(link.get("url"))
            except ValueError:
                continue
            links.append(
                {
                    "url": target,
                    "text": str(link.get("text", ""))[:180],
                    "from_url": safe_url(result.get("url") or url),
                }
            )
            self.allowed_urls.add(target)
        rows = self._ingest(result, source)
        if source:
            self._remember_access(source, result)
        links = ordered_links(links)
        for row in rows:
            row["source_links"] = ordered_links(
                list(
                    {
                        l["url"]: l for l in [*row.get("source_links", []), *links]
                    }.values()
                )
            )
        if (
            source
            and not rows
            and not result.get("candidates")
            and result.get("kind") != "results"
        ):
            # A publisher/reader gateway can expose the next step without yet
            # identifying an article. Keep its observed links, not its prose.
            paper = self.papers[source]
            paper["source_links"] = ordered_links(
                list(
                    {
                        l["url"]: l for l in [*paper.get("source_links", []), *links]
                    }.values()
                )
            )
        if source:
            self._audit(
                "核对文献网页",
                source,
                entries=sum(bool(reading_priority(l)) for l in links),
                matched=bool(rows),
                body=any(r.get("sections") for r in rows),
            )
        return {
            "url": url,
            "candidates": self._catalogue_entries(rows),
            "links": links[(link_page - 1) * 12 : link_page * 12],
            "link_count": len(links),
            "next_link_page": link_page + 1 if len(links) > link_page * 12 else None,
            "availability": "search_results"
            if result.get("kind") == "results"
            else "article_body"
            if any(r.get("sections") for r in rows)
            else "original_abstract_only"
            if any(r.get("abstract") for r in rows)
            else "navigation_only",
            "status": result.get("message") or "页面已取得；正文需按来源编号另行选读。",
            **(
                {"fulltext_status": result["status"]}
                if result.get("status") in {"access_denied", "preview_only"}
                else {}
            ),
        }

    def _remember_access(self, source, result):
        if not hasattr(self, "_access_checked_sources"):
            self._access_checked_sources = set()
        self._access_checked_sources.add(source)
        paper = self.papers[source]
        paper.pop("browser_access_status", None)
        paper.pop("browser_access_message", None)
        if result.get("status") in {"access_denied", "preview_only"}:
            paper.update(
                browser_access_status=result["status"],
                browser_access_message=result.get("message", "网站明确限制全文访问"),
            )
        elif paper.get("browser_preview_message") and not paper.get("sections"):
            paper.update(
                browser_access_status="preview_only",
                browser_access_message=paper["browser_preview_message"],
            )

    def _read_pdf(self, source, link):
        from .browser_pdf import read_browser_pdf

        paper = self.papers[source]

        class NewLanding(Exception):
            pass

        def request(action, **args):
            result = self._request(action, candidate=source, **args)
            if result.get("status") == "verified_landing":
                raise NewLanding
            if action == "read_pdf":
                self._remember_access(source, result)
            return result

        try:
            sections, truncated = read_browser_pdf(
                self.binding,
                link["url"],
                paper["title"],
                self.check,
                request=request,
                from_url=link.get("from_url"),
                alternate_titles=paper.get("alternate_titles", ()),
                # A search engine's label for a file can be just its filename.
                # For that URL-backed web source, the exact downloaded URL supplies
                # identity. Linked full texts still require a matching paper title.
                verify_title=not (
                    paper.get("source_kind") == "webpage"
                    and direct_pdf_url(paper["url"])
                    and _canonical_url(link["url"]) == _canonical_url(paper["url"])
                ),
            )
        except NewLanding:
            if paper.get("sections") and not paper.get("body_truncated"):
                return
            raise ValueError(
                "全文入口返回了网页而不是 PDF，未将其记为已读正文。"
            ) from None
        self._audit("核对文献PDF", source, body=bool(sections), truncated=truncated)
        paper.update(
            sections=sections,
            body_truncated=truncated,
            read_url=link["url"],
            fetch_checked=True,
            extractor_version=EXTRACTOR_VERSION,
        )
        paper.pop("browser_access_status", None)
        self.pages.pop(source, None)
        self.issued = {k: v for k, v in self.issued.items() if v[0] != source}
        self.delivered = {v for v in self.delivered if v[0] != source}

    def _skip_failed_link(self, exc):
        if str(exc) == "link_timeout":
            return
        raise exc

    def _try_indexed_pdf(self, paper):
        """An observed file for the same paper takes priority over a landing page."""
        if paper.get("sections") and not paper.get("body_truncated"):
            return True
        if not hasattr(self, "_pdf_attempts"):
            self._pdf_attempts = set()
        for url in _source_urls(paper):
            key = (paper["source"], url)
            if (
                key in self._pdf_attempts
                or not source_pdf_url(paper, url)
                or not public_pdf.permitted(url, self.read_limits)
            ):
                continue
            self.check()
            self._pdf_attempts.add(key)
            try:
                self._read_pdf(paper["source"], {"url": url, "text": "PDF"})
            except HaltAcquisition as exc:
                self._skip_failed_link(exc)
            except ValueError as exc:
                paper.setdefault("browser_fulltext_errors", []).append(str(exc)[:300])
                continue
            if paper.get("sections") and not paper.get("body_truncated"):
                return True
        return False

    def _load(self, source):
        paper = self.papers.get(source)
        if not paper:
            raise ValueError("来源不存在")
        if self._has_readable_copy(paper):
            return OnlinePaperReader._load(self, source)
        if paper.get("sections") and not public_pdf.permitted(
            paper.get("read_url") or paper.get("url", ""), self.read_limits
        ):
            raise ValueError("只可在用户限定的网站内阅读。")
        try:
            loaded = self._load_source(source)
        except HaltAcquisition as exc:
            if str(exc) not in {"denied", "link_timeout"}:
                raise
            if self._fallback_copy(paper):
                return OnlinePaperReader._load(self, source)
            raise
        if (not loaded[1] or paper.get("body_truncated")) and self._fallback_copy(
            paper
        ):
            return OnlinePaperReader._load(self, source)
        return loaded

    def _fallback_copy(self, paper):
        hunt = getattr(self, "hunt", None)
        if (
            not self._browser_first(paper)
            or not hunt
            or hunt.mode not in {"choose_one", "specific", "multiple"}
        ):
            return False
        return self._public_file(paper, defer=hunt.mode == "choose_one")

    def _load_source(self, source):
        paper = self.papers[source]
        if self._clean_body(paper) and not paper.get("sections"):
            paper["fetch_checked"] = False
        # A previous task's access denial is not a permanent property of a paper.
        # The user may have logged in since then. Re-check once in this task;
        # a fresh denial still stops repeated attempts within the same task.
        if paper.get(
            "browser_access_status"
        ) == "access_denied" and source not in getattr(
            self, "_access_checked_sources", set()
        ):
            paper.pop("browser_access_status", None)
            paper.pop("browser_access_message", None)
            paper["fetch_checked"] = False
        if paper.get("pdf_url") and paper.get("url") != paper.get("pdf_url"):
            self._try_indexed_pdf(paper)
        if not paper.get("fetch_checked"):
            self.open_source(paper["url"], source)
            paper.update(fetch_checked=True, extractor_version=EXTRACTOR_VERSION)
        # "Metadata fetched" does not mean "full text attempted". Follow only
        # observed reading links, retaining the same authorized browser binding.
        if not hasattr(self, "_fulltext_attempts"):
            self._fulltext_attempts = {}
        attempted = self._fulltext_attempts.setdefault(source, [])
        paper["browser_fulltext_attempts"] = attempted
        # Each observed entry is tried once. Neither waits nor the number
        # of previously checked articles consume this article's access.
        seen = set()
        while True:
            self.check()
            if paper.get("sections") and not paper.get("body_truncated"):
                break
            if paper.get("browser_access_status") == "access_denied":
                break

            def relevant_reading_link(link):
                priority = reading_priority(link)
                if priority == 60:
                    # Bare DOI links inside a bibliography belong to other papers.
                    return (
                        bool(paper.get("doi"))
                        and unquote(urlsplit(link["url"]).path).strip("/").casefold()
                        == paper["doi"].casefold()
                    )
                return bool(priority)

            link = next(
                (
                    l
                    for l in ordered_links(paper.get("source_links", []))
                    if relevant_reading_link(l)
                    and l["url"] not in attempted
                    and _entry_identity(l) not in seen
                    and (source, l["url"]) not in getattr(self, "_pdf_attempts", ())
                    and public_pdf.permitted(l["url"], self.read_limits)
                ),
                None,
            )
            if not link:
                break
            attempted.append(link["url"])
            seen.add(_entry_identity(link))
            try:
                if reading_priority(link) == 90:
                    self._read_pdf(source, link)
                    continue
                self.open_source(link["url"], source)
            except HaltAcquisition as exc:
                self._skip_failed_link(exc)
            except ValueError as exc:
                paper.setdefault("browser_fulltext_errors", []).append(str(exc)[:300])
        # Browser sources must never fall back to TinyFish, which has no local session.
        loaded = super()._load(source)
        paper["browser_fulltext_status"] = paper.get("browser_access_status") or (
            "partial_body"
            if paper.get("body_truncated")
            else "body_available"
            if loaded[1]
            else "attempted_no_body"
            if attempted
            else "no_reading_link"
        )
        return loaded

    def pending_fulltext_work(self, question, *, hunt=None):
        """Identify a premature site-wide failure while real alternatives remain.

        This only concerns explicit full-text discovery, not ordinary summaries,
        a named article's access check, or a request limited to the first result.
        It does not infer access from a publisher name or manufacture links.
        """
        if hunt and hunt.mode in ("specific", "lookup"):
            return []
        if not hunt or not hunt.mode:
            # Compatibility for old callers that do not send model decisions.
            if not (
                re.search(
                    r"查找|检索|搜索|找|search|find|locate|retrieve", question, re.I
                )
                and re.search(r"正文|全文|full[\s-]*(?:text|article)", question, re.I)
            ):
                return []
            if re.search(
                r"(?:不需要|无需|不要|只要摘要|仅需摘要).{0,4}(?:正文|全文)|"
                r"(?:abstracts?\s+only|only\s+abstracts?|no\s+full[\s-]*text)|"
                r"(?:只|仅).{0,6}(?:第一篇|第一个结果)|only.{0,12}first",
                question,
                re.I,
            ):
                return []
        groups = {}
        for key, sources in self.searches.items():
            query, domains = key
            if len(domains) != 2 or not domains[1].startswith("browser-page-"):
                continue
            group = groups.setdefault(
                (query, domains[0]), {"sources": [], "last_key": key, "page": 0}
            )
            group["sources"].extend(sources)
            page = int(domains[1].removeprefix("browser-page-"))
            if page > group["page"]:
                group.update(last_key=key, page=page)
        read_sources = {
            source
            for source, kinds in self.task_reads.items()
            if set(kinds) & {"body", "conclusion", "ending"}
            and self.papers.get(source, {}).get("sections")
        }
        if hunt and getattr(hunt, "target_count", 0):
            read_sources = set(hunt.delivered_sources())
            if len(read_sources) >= hunt.target_count:
                return []
            # Reading one paper does not satisfy a request for several.
            for group in groups.values():
                group["sources"] = [
                    s for s in group["sources"] if hunt.identity(s) not in hunt.verified
                ]
        elif read_sources:
            # The model may explore several sites to satisfy one general request.
            # Those choices do not create a user requirement to read every site.
            # Preserve the per-site guard only for sites the user actually named.
            required = requested_domains(question)
            required.extend(
                host
                for _, host in groups
                if re.search(
                    r"(?<![\w.-])" + re.escape(host) + r"(?![\w.-])", question, re.I
                )
            )
            groups = {
                key: group
                for key, group in groups.items()
                if any(host_matches(key[1], domain) for domain in required)
            }
        pending = []
        satisfied = {
            host
            for (_, host), group in groups.items()
            if read_sources.intersection(group["sources"])
        }
        for (query, host), group in groups.items():
            sources = list(dict.fromkeys(group["sources"]))
            if host in satisfied:
                continue
            tried = set(getattr(self, "_fulltext_attempts", {}))
            alternatives = [
                self.papers[s]
                for s in sources
                if s in self.papers
                and (not hunt or hunt.identity(s) not in hunt.excluded)
                and (s not in tried or self.papers[s].get("sections"))
            ]
            alternatives.sort(
                key=lambda p: (
                    not bool(
                        re.search(
                            r"open access|full access", p.get("snippet", ""), re.I
                        )
                    )
                )
            )
            next_page = getattr(self, "_browser_search_next", {}).get(group["last_key"])
            if not alternatives and not next_page:
                continue
            item = {
                "query": query,
                "domain": host,
                "unread_candidates": self._catalogue_entries(alternatives[:3]),
                **(
                    {"remaining_papers": hunt.target_count - len(read_sources)}
                    if hunt and getattr(hunt, "target_count", 0)
                    else {}
                ),
            }
            if next_page:
                item["next_search"] = {
                    "query": query,
                    "domains": [host],
                    "page": next_page,
                }
            pending.append(item)
        return pending

    def read(self, source, **kwargs):
        result = super().read(source, **kwargs)
        paper = self.papers.get(source, {})
        if not self.pages.get(source) and paper.get("transport") == "local_browser":
            result["links"] = ordered_links(paper.get("source_links", []))[:12]
            result["fulltext_status"] = paper.get(
                "browser_fulltext_status", "not_attempted"
            )
            result["status"] = (
                "尚未取得可按段阅读的正文。"
                + (
                    "已尝试网页中实际存在的全文入口；"
                    if paper.get("browser_fulltext_attempts")
                    else "当前页面未发现可继续读取的全文入口；"
                )
                + "这不等于登录失效或没有订阅，只有网站明确返回该限制时才能这样说明。"
            )
            if paper.get("browser_fulltext_errors"):
                result["attempt_errors"] = paper["browser_fulltext_errors"][-3:]
            if paper.get("browser_access_status") in {"access_denied", "preview_only"}:
                result["status"] = paper["browser_access_message"]
            # Carry forward actual search results so a failed candidate does not
            # strand the model among a publisher's footer/navigation links.
            host = urlsplit(self.binding.tab["url"]).hostname
            query = self.search_query
            known = [
                s
                for (q, domains), sources in self.searches.items()
                if q == query and domains and domains[0] == host
                for s in sources
            ]
            tried = set(getattr(self, "_fulltext_attempts", {})) | {source}
            hunt = getattr(self, "hunt", None)
            if hunt and hunt.mode != "choose_one":
                return result
            if hunt:
                tried.update(s for s in known if hunt.identity(s) in hunt.excluded)
            alternatives = [
                self.papers[s] for s in dict.fromkeys(known) if s not in tried
            ]
            alternatives.sort(
                key=lambda p: (
                    not bool(
                        re.search(
                            r"open access|full access", p.get("snippet", ""), re.I
                        )
                    )
                )
            )
            result["alternative_candidates"] = self._catalogue_entries(alternatives[:5])
            key = (query, (host, "browser-page-" + str(self.search_page)))
            next_page = getattr(self, "_browser_search_next", {}).get(key)
            if next_page:
                result["next_search"] = {
                    "query": query,
                    "domains": [host],
                    "page": next_page,
                }
            if alternatives or next_page:
                result["status"] += (
                    " 此篇未取得正文不代表本站没有可读文献；请继续核验其他相关候选或返回的下一页。"
                )
        return result
