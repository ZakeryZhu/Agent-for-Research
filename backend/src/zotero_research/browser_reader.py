"""Browser transport using the existing online evidence, paging and citation flow."""

import re
from urllib.parse import urlsplit, unquote
from thesis_research.tinyfish import (
    OnlinePaperReader,
    EXTRACTOR_VERSION,
    same_paper,
    _canonical_url,
    sanitize_cached_paper,
)
from .browser_bridge import safe_url
from .browser_sites import host_matches, requested_domains
from .fulltext_links import direct_pdf_url, ordered_links, reading_priority


class BrowserPaperReader(OnlinePaperReader):
    def __init__(self, binding, check, tokenizer, notify=None):
        super().__init__(None, [], check, tokenizer)
        self.binding = binding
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

    def _request(self, action, **args):
        result = self.binding.request(action, self.check, **args)
        while result.get("status") in {"needs_user", "permission_required"}:
            retry_action = result.get("retry_action", False)
            self.notify(result.get("message", "请在原浏览器完成登录或验证后继续"))
            # Wait on the same tab, without re-submitting the search or solving challenges.
            import time

            ready_after = None
            while True:
                self.check()
                time.sleep(0.5)
                self.check()
                result = self.binding.request("snapshot", self.check)
                if result.get("status") not in {"needs_user", "permission_required"}:
                    # A cleared challenge first exposes an empty document shell.
                    # Give its actual search controls/results time to render before
                    # retrying the original action. Never resubmit during this wait.
                    waiting_for_search = action in {"search", "next"} and not (
                        (retry_action and result.get("search_ready"))
                        or result.get("kind") == "results"
                        or result.get("error")
                    )
                    waiting_for_document = action == "open" and not (
                        result.get("candidates")
                        or any(
                            reading_priority(link) for link in result.get("links", [])
                        )
                        or result.get("status") == "access_denied"
                        or result.get("error")
                    )
                    if waiting_for_search or waiting_for_document:
                        if ready_after is None:
                            ready_after = time.monotonic() + 20
                        if time.monotonic() < ready_after:
                            continue
                        if waiting_for_document:
                            raise ValueError(
                                "网页验证已结束，但文献页面仍未载入；尚未取得正文，请稍后重试。"
                            )
                        if waiting_for_search:
                            raise ValueError(
                                "网页验证已结束，但检索结果仍未载入；请重试相同检索，不能据此判断没有相关文献。"
                            )
                    break
                ready_after = None
                time.sleep(1)
            if retry_action:
                result = self.binding.request(action, self.check, **args)
        if result.get("error"):
            raise ValueError(str(result["error"])[:300])
        return result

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
            if not re.fullmatch(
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
            self.allowed_urls.add(url)
            row = {
                "title": title,
                "url": url,
                "authors": [str(x)[:160] for x in entry.get("authors", [])[:30]],
                "year": entry.get("year"),
                "venue": str(entry.get("venue", ""))[:300],
                "doi": str(entry.get("doi", ""))[:200],
                "snippet": str(entry.get("snippet", ""))[:1000],
                "pdf_url": "",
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
            if existing is None:
                existing = row | {"source": f"〔网{len(self.papers) + 1}〕"}
                self.papers[existing["source"]] = existing
            else:
                existing["transport"] = "local_browser"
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
            if entry.get("sections"):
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
                if entry.get("sections") or not existing.get("sections"):
                    existing.update(
                        read_url=url, body_truncated=bool(entry.get("body_truncated"))
                    )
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
            result = self._request("search", query=query)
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

    def open_source(self, url, source="", location=0, link_page=1):
        self.check()
        url = safe_url(url)
        known = set(self.allowed_urls)
        for paper in self.papers.values():
            known.add(paper.get("url", ""))
            known.update(p.get("url", "") for p in paper.get("source_links", []))
        if _canonical_url(url) not in {_canonical_url(x) for x in known}:
            raise ValueError("只能打开用户指定、实际检索结果或已读页面中出现的链接")
        if source and source not in self.exposed:
            raise ValueError("请使用已提供的来源编号")
        if link_page < 1:
            raise ValueError("link_page 从 1 开始")
        if not source and direct_pdf_url(url):
            # A user-supplied/download URL is already an observed source; no
            # HTML page or scholarly metadata is required to read that file.
            existing = next(
                (
                    p
                    for p in self.papers.values()
                    if _canonical_url(p["url"]) == _canonical_url(url)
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
            and direct_pdf_url(url)
            and _canonical_url(url) == _canonical_url(self.papers[source]["url"])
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
        result = self._request(
            "open",
            url=url,
            expected_body=html_target,
            **({"expected_reading": True} if source and origin else {}),
            **({"from_url": origin} if origin else {}),
        )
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
        if source and not rows and result.get("kind") != "article":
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

        def request(action, **args):
            result = self._request(action, **args)
            if action == "read_pdf":
                self._remember_access(source, result)
            return result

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

    def _load(self, source):
        paper = self.papers.get(source)
        if not paper:
            raise ValueError("来源不存在")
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
        if not paper.get("fetch_checked"):
            self.open_source(paper["url"], source)
            paper.update(fetch_checked=True, extractor_version=EXTRACTOR_VERSION)
        # "Metadata fetched" does not mean "full text attempted". Follow only
        # observed reading links, retaining the same authorized browser binding.
        if not hasattr(self, "_fulltext_attempts"):
            self._fulltext_attempts = {}
        attempted = self._fulltext_attempts.setdefault(source, [])
        paper["browser_fulltext_attempts"] = attempted
        for _ in range(5):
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
                    if relevant_reading_link(l) and l["url"] not in attempted
                ),
                None,
            )
            if not link:
                break
            attempted.append(link["url"])
            try:
                if reading_priority(link) == 90:
                    self._read_pdf(source, link)
                    continue
                self.open_source(link["url"], source)
            except ValueError as exc:
                paper.setdefault("browser_fulltext_errors", []).append(str(exc)[:300])
        # Browser sources must never fall back to TinyFish, which has no local session.
        loaded = super()._load(source)
        paper["browser_fulltext_status"] = paper.get("browser_access_status") or (
            "body_available"
            if loaded[1]
            else "attempted_no_body"
            if attempted
            else "no_reading_link"
        )
        return loaded

    def pending_fulltext_work(self, question):
        """Identify a premature site-wide failure while real alternatives remain.

        This only concerns explicit full-text discovery, not ordinary summaries,
        a named article's access check, or a request limited to the first result.
        It does not infer access from a publisher name or manufacture links.
        """
        if not (
            re.search(r"查找|检索|搜索|找|search|find|locate|retrieve", question, re.I)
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
        if read_sources:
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
