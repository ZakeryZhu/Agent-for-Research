"""Route task-selected websites through an authorized browser."""

import re
from urllib.parse import urlsplit

from thesis_research.tinyfish import (
    OnlinePaperReader,
    search_domains,
    EXTRACTOR_VERSION,
    MAX_QUERY_CHARS,
    TinyFishSearchError,
    _canonical_url,
)
from .browser_reader import BrowserPaperReader
from .browser_bridge import safe_url
from .browser_sites import (
    PUBLIC_SITES,
    SITES,
    host_matches,
    requested_domains,
    site_domain,
)
from .fulltext_links import direct_pdf_url, source_pdf_url
from . import public_pdf


ENTRIES = {
    "cnki.net": "https://kns.cnki.net/kns8s/search",
    "webofscience.com": "https://www.webofscience.com/wos/woscc/basic-search",
}


class BrowserRoutes:
    """Freeze browser authorization per task; lease each site's tab when used."""

    wos_copy_enabled: bool
    wos_copy_key: str | None

    def __init__(self, bridge, question):
        self.bridge = bridge
        self.requested = requested_domains(question)
        self.read_limits = public_pdf.site_limits(question)
        self.requested_urls = {
            url.rstrip("。，；,;").rstrip("/")
            for url in re.findall(r"https://[^\s<>\]）)]+", question)
        }
        self.tabs = []
        self.bindings = {}
        self.sessions = bridge.public()["sessions"]
        self.preferred = (
            "Edge"
            if re.search(r"\bEdge\b", question, re.I)
            else "Chrome"
            if re.search(r"\bChrome\b", question, re.I)
            else ""
        )
        self.refresh_tabs()

    def refresh_tabs(self):
        # New pages in the same authorized browser are usable. A new browser
        # connection cannot silently replace a task's disconnected session.
        authorized = {s["id"] for s in self.sessions}
        self.tabs = []
        for session in self.bridge.public()["sessions"]:
            if session["id"] not in authorized:
                continue
            for tab in session["tabs"]:
                self.tabs.append(
                    {"session": session["id"], "browser": session["browser"], **tab}
                )

    def matches(self, domain):
        return [
            tab
            for tab in self.tabs
            if host_matches(urlsplit(tab["url"]).hostname or "", domain)
            or site_domain(tab["url"]) == domain
        ]

    @property
    def sites(self):
        return sorted({site_domain(tab["url"]) for tab in self.tabs})

    def bind(self, domain, check=lambda: None, url=None):
        if domain in self.bindings:
            return self.bindings[domain]
        check()
        self.refresh_tabs()
        candidates = self.matches(domain)
        if self.preferred:
            candidates = [t for t in candidates if t["browser"] == self.preferred]
        # Honor an explicitly requested URL, then choose a search page before
        # an article: an awake article may have no usable search controls. Among
        # equally suitable pages, prefer those not suspended, then current
        # activity and recency before the session-ID fallback. These are tab
        # readiness hints, not a claim that the website is logged in.
        candidates.sort(
            key=lambda tab: (
                bool(self.preferred and tab["browser"] != self.preferred),
                tab["url"].rstrip("/") not in self.requested_urls,
                not bool(
                    re.search(
                        r"/kns8s/|/wos/[^/]+/(?:(?:smart|basic|advanced)-search|summary/)|/(?:[^/]*search[^/]*)/?$",
                        urlsplit(tab["url"]).path,
                        re.I,
                    )
                ),
                bool(
                    re.search(
                        r"/full-record/|/articles?/|/doi/|/kcms|/reader/",
                        urlsplit(tab["url"]).path,
                        re.I,
                    )
                ),
                bool(tab.get("suspended", False)),
                not tab.get("active", False),
                -tab.get("last_accessed", 0),
                tab["session"],
                tab["id"],
            )
        )
        error = None
        for tab in candidates:
            try:
                binding = self.bridge.bind(tab["session"], tab["id"])
                self.bindings[domain] = binding
                return binding
            except ValueError as exc:
                error = exc
        if error:
            raise ValueError(f"{SITES.get(domain, domain)}网页暂不可用：{error}")
        sessions = [
            s
            for s in self.sessions
            if not self.preferred or s["browser"] == self.preferred
        ]
        if not sessions:
            raise ValueError(
                f"尚未连接{SITES.get(domain, domain)}可用的浏览器。请确认{self.preferred or 'Chrome 或 Edge'}已打开，扩展已启用且未暂停连接。"
            )
        target = (
            url
            or next((u for u in self.requested_urls if site_domain(u) == domain), None)
            or ENTRIES.get(domain)
            or "https://" + domain + "/"
        )
        target = safe_url(target)
        if site_domain(target) != domain:
            raise ValueError("目标网址与请求网站不匹配")
        for session in sessions:
            try:
                binding = self.bridge.open_tab(session["id"], target, check)
                self.bindings[domain] = binding
                self.refresh_tabs()
                return binding
            except ValueError as exc:
                error = exc
        raise ValueError(f"{SITES.get(domain, domain)}网页暂不可用：{error}")

    def replace_error_page(self, domain, binding, check):
        """Recover a broken Chrome document once, in its original session."""
        previous = "failed-entry:" + domain
        if (
            domain != "webofscience.com"
            or previous in self.bindings
            or self.bindings.get(domain) is not binding
            or self.requested_urls
        ):
            return False
        check()
        self.bindings[previous] = binding
        self.bindings[domain] = self.bridge.open_tab(
            binding.sid, ENTRIES[domain], check
        )
        return True

    def close(self, *, return_to_app=False):
        returned = False
        for binding in self.bindings.values():
            returned = binding.close(return_to_app=return_to_app) or returned
        return returned

    def public_search(self, check):
        """Use a dedicated search tab in a browser authorized for this task."""
        key = "public-search"
        if key in self.bindings:
            return self.bindings[key]
        active = {s["id"] for s in self.bridge.public()["sessions"]}
        sessions = [
            s
            for s in self.sessions
            if s["id"] in active
            and (not self.preferred or s["browser"] == self.preferred)
        ]
        if not sessions:
            raise ValueError("没有本轮已授权且仍连接的浏览器可用于检索。")
        # Prefer an in-use browser; never navigate an unrelated existing tab.
        sessions.sort(key=lambda s: not bool(s["tabs"]))
        check()
        binding = self.bridge.open_tab(
            sessions[0]["id"], "https://www.bing.com/", check
        )
        self.bindings[key] = binding
        return binding


class AutoOnlinePaperReader(BrowserPaperReader):
    """One source catalogue and reading ledger across public and local websites."""

    def __init__(self, key, routes, check, tokenizer, notify=None, on_route=None):
        OnlinePaperReader.__init__(self, key, [], check, tokenizer)
        self.routes = routes
        self.citation_contexts: dict[str, list[str]] = {}
        self._retried_citation_pdfs: set[str] = set()
        self.index_only = not key and not getattr(routes, "sessions", [])
        self._public_attempts = set()
        self.read_limits = getattr(routes, "read_limits", ())
        self.notify = notify or (lambda text: None)
        self.on_route = on_route or (lambda route: None)
        self.binding = None
        self.search_query, self.search_page = None, 0
        self.site_pages = {}
        self.public_search_error = None
        self.public_fetch_error = None
        self.public_search_state = (None, 0)
        self._metadata_checked_sources = set()
        self.source_bindings = {}
        self.url_bindings = {}
        names = [
            (SITES.get(site) or site) + "（" + site + "）"
            for site in routes.sites
            if site in SITES or site in routes.requested
        ]
        self.mode_note = (
            "联网入口由程序按网站自动匹配。当前已连接网站："
            + ("、".join(names) or "无")
            + "。"
            "用户指定网站时，search_online_papers 的 domains 必须填写该网站域名；多个网站分别调用。"
            "本轮用户明确给出检索词时，先按该词原样执行指定网站检索，不得擅自加入旧对话的主题或收窄条件。"
            "只有用户要求扩展，或实际结果不足以满足本轮要求时，才说明缺口并调整检索词；旧网页标题不是本轮检索要求。"
            "知网域名 cnki.net，Web of Science/WoS 域名 webofscience.com。"
            "维基百科/Wikipedia 域名 wikipedia.org，使用 domain_type=web 在该域名下搜索真实词条网址。"
            "ResearchGate 域名 researchgate.net，arXiv 域名 arxiv.org。指定检索来源时必须先在指定范围找到论文。"
            "浏览器检索到的论文优先通过原浏览器读取正文或 PDF，失败后才核对同篇公开副本。题录、目录或下载成功均不代表已经读完。"
            "通用网页、百科、官网说明使用 domain_type=web；学术论文使用 research_paper。"
            "用户只说网站名称而未给网址时，自行按主题和域名搜索，不要求用户提供网址，不猜造文章网址。"
            "指定网站在已授权浏览器中打开时，优先在该网站实际检索，使用当前浏览器的访问权限；无需用户先打开某一篇论文。"
            "知网、WoS及明确指定的网址也可自动打开；普通网站使用页面实际提供的检索表单。工具若不支持该表单会明确返回原因，不冒充站内检索成功。"
            "需要可读全文时，优先检查结果标注 Full access/Open access 的相关候选；标记和 /doi/full/ 路径本身不证明已经取得全文。"
            "必须实际打开候选并读取正文。某篇无法读取时继续检查其他相关候选及返回的下一页，直到满足用户数量或可说明的检索边界；不得由一篇失败推断整个网站不可读。"
            "工具能读取 HTML 正文和真实 PDF 入口；不得把一次提取失败说成工具永远不支持 PDF，或要求用户代替检索、复制正文。"
            "下载失败、非 PDF 响应、阅读器未取得文字、URL 中的 trial 参数都不能证明账号无订阅。"
            "只有工具明确返回 access_denied/preview_only 才能说明对应限制；其他失败只能说明本轮未读取成功。"
            "未指定网站时直接调用 search_online_papers，不需要用户补充网址或安装另一种检索服务。"
            "云端检索停用或未配置时，通过已连接浏览器的搜索引擎检索；"
            "启用云端检索时优先使用云端服务，失败后可使用本轮已授权浏览器接续检索。"
            "仅在工具返回 next_page 时继续翻页；"
            "此时返回的是网页候选，论文身份与全文仍须打开来源核验。"
            "登录或验证需要用户在原网页完成；不得把未连接的登录网站替换为公网搜索。"
        )
        self.allowed_urls.update(routes.requested_urls)
        self.allowed_urls.update(
            tab["url"]
            for tab in routes.tabs
            if site_domain(tab["url"]) in set(SITES) | set(routes.requested)
        )

    def _browser(self, domain, url=None):
        binding = self.routes.bind(domain, self.check, url)
        self.binding = binding
        self.search_query, self.search_page = self.site_pages.get(domain, (None, 0))
        self.on_route(
            {"transport": "local_browser", "site": domain, **binding.describe()}
        )
        return binding

    def _ingest(self, page, source=""):
        rows = super()._ingest(page, source)
        if self.binding:
            for row in rows:
                self.source_bindings[row["source"]] = self.binding
                self.url_bindings[_canonical_url(row["url"])] = self.binding
            for link in page.get("links", [])[:300]:
                try:
                    url = safe_url(link.get("url"))
                except ValueError:
                    continue
                self.url_bindings[_canonical_url(url)] = self.binding
        return rows

    def _source_browser(self, paper):
        # Read a result through the browser lease which discovered it. Opening
        # another primary tab first duplicates navigation, can time out before
        # the actual reading tab starts, and downloads can close that primary tab.
        binding = self.source_bindings.get(
            paper.get("source")
        ) or self.url_bindings.get(_canonical_url(paper["url"]))
        if binding is None and source_pdf_url(paper, paper["url"]):
            binding = self.routes.public_search(self.check)
        if binding is None:
            return self._browser(site_domain(paper["url"]), paper["url"])
        self.binding = binding
        self.on_route(
            {
                "transport": "local_browser",
                "site": site_domain(paper["url"]),
                **binding.describe(),
            }
        )
        return binding

    def _cloud(self, domains, domain_type=None):
        if not self.key:
            raise ValueError(
                "请先授权连接 Chrome / Edge 浏览器，或在设置中启用 TinyFish 并保存 Key。"
            )
        self.on_route(
            {
                "transport": "public_search",
                "domains": list(domains),
                **({"domain_type": domain_type} if domain_type else {}),
            }
        )

    def _browser_first(self, paper):
        if not paper:
            return False
        domain = site_domain(paper.get("url", ""))
        return (
            super()._browser_first(paper)
            or paper.get("source") in self.source_bindings
            or (domain in self.routes.requested and self._use_browser(domain))
        )

    def _use_browser(self, domain, domain_type="research_paper"):
        return domain in SITES or (
            domain not in PUBLIC_SITES
            and (
                domain in self.routes.requested
                or domain_type != "web"
                and bool(self.routes.matches(domain))
            )
        )

    def search(self, query, domains=(), page=1, domain_type=""):
        self.check()
        if not 0 < len(query.strip()) <= MAX_QUERY_CHARS:
            raise ValueError(f"请输入 1–{MAX_QUERY_CHARS} 字的联网检索词")
        if type(page) is not int or page < 1:
            raise ValueError("page 从 1 开始")
        if domain_type not in ("", "web", "research_paper"):
            raise ValueError("domain_type 只能为 web 或 research_paper。")
        domains = (
            list(
                dict.fromkeys(
                    site_domain("https://" + d) for d in search_domains(domains)
                )
            )
            or self.routes.requested
        )
        if self.routes.requested and any(
            d not in self.routes.requested for d in domains
        ):
            raise ValueError(
                "本轮指定的检索网站为 "
                + "、".join(self.routes.requested)
                + "。请在指定网站检索；更换检索网站需要用户同意。"
            )
        if len(domains) > 1 and any(self._use_browser(d, domain_type) for d in domains):
            raise ValueError(
                "请对指定网站分别调用检索，每次 domains 传一个网站；各站返回独立的 next_page。"
            )
        domain = domains[0] if len(domains) == 1 else None
        # Explicit domains with a connected browser use its real search form.
        # An unrelated open tab never changes an unrestricted public search.
        if domain and self._use_browser(domain, domain_type):
            self._browser(domain)
            try:
                try:
                    return BrowserPaperReader.search(self, query, domains, page)
                except ValueError as exc:
                    # A browser error document has no usable search form.
                    # Never replay pagination, a challenge or a download.
                    if (
                        page != 1
                        or str(exc) != "Frame with ID 0 is showing error page"
                        or not self.routes.replace_error_page(
                            domain, self.binding, self.check
                        )
                    ):
                        raise
                    self._audit("检索页加载失败，重开同站检索页", "", site=domain)
                    self._browser(domain)
                    return BrowserPaperReader.search(self, query, domains, page)
            finally:
                self.site_pages[domain] = (self.search_query, self.search_page)
        if self.public_search_error or not self.key and self.routes.sessions:
            return self._public_browser_search(query, domains, page)
        if page != 1:
            raise ValueError("当前公网检索没有下一页，请调整关键词继续检索。")
        domain_type = (
            "web"
            if any(d in PUBLIC_SITES for d in domains)
            else domain_type or "research_paper"
        )
        self._cloud(domains, domain_type)
        result = OnlinePaperReader.search(self, query, domains, domain_type=domain_type)
        if result.get("search_error") and self.routes.sessions:
            self.public_search_error = result["search_error"]
            self.notify("公网检索暂不可用，正在通过已连接的浏览器继续检索…")
            return self._public_browser_search(query, domains, page)
        if result.get("fetch_error") and self.routes.sessions:
            result["status"] = "已返回检索结果；原文读取将使用已连接的浏览器。"
        return result

    def _fetch_papers(self, papers):
        # Search and fetch are independent services. A failed fetch must not
        # discard search results or repeat the same network wait for every hit.
        if self.public_fetch_error and self.routes.sessions:
            raise self.public_fetch_error
        try:
            return super()._fetch_papers(papers)
        except TinyFishSearchError as exc:
            self.public_fetch_error = exc
            raise

    def _browser_fetch(self, url, source, location, link_page):
        self.notify(
            "原文读取服务暂不可用，正在通过已连接的浏览器打开来源…"
            if self.public_fetch_error
            else "正在通过已连接的浏览器打开来源…"
        )
        binding = self._source_browser(self.papers.get(source) or {"url": url})
        self.on_route(
            {
                "transport": "local_browser",
                "purpose": "public_fetch_fallback"
                if self.public_fetch_error
                else "public_fetch",
                "fallback": self.public_fetch_error.details()
                if self.public_fetch_error
                else None,
                **binding.describe(),
            }
        )
        if source:
            self.papers[source]["transport"] = "local_browser"
        try:
            return BrowserPaperReader.open_source(
                self, url, source, location, link_page
            )
        except ValueError as exc:
            # One retry of the identical PDF for a transient browser network error.
            # Never repeat a login, CAPTCHA, denied operation or title mismatch.
            paper = self.papers.get(source) or {}
            if (
                str(exc) != "Failed to fetch"
                or not self.openalex_enabled
                or not paper.get("openalex_id")
                or url != paper.get("pdf_url")
                or source in self._retried_citation_pdfs
            ):
                raise
            self._retried_citation_pdfs.add(source)
            self.check()
            self.notify("浏览器读取 PDF 时连接失败，正在重试同一篇文献…")
            return BrowserPaperReader.open_source(
                self, url, source, location, link_page
            )

    def _public_open_source(self, url, source, location, link_page):
        if not self.key and self.routes.sessions:
            return self._browser_fetch(url, source, location, link_page)
        if not self.public_fetch_error:
            self._cloud([site_domain(url)])
            result = OnlinePaperReader.open_source(
                self, url, source, location, link_page
            )
            error = result.get("fetch_error")
            if not error or not self.routes.sessions:
                return result
            self.public_fetch_error = TinyFishSearchError(
                result["status"],
                code=error["code"],
                status=error["http_status"],
                attempts=error["attempts"],
            )
        if not self.routes.sessions:
            return OnlinePaperReader.open_source(self, url, source, location, link_page)
        return self._browser_fetch(url, source, location, link_page)

    def _public_browser_search(self, query, domains, page):
        self.binding = self.routes.public_search(self.check)
        self.search_query, self.search_page = self.public_search_state
        self.on_route(
            {
                "transport": "local_browser",
                "purpose": "public_search_fallback"
                if self.public_search_error
                else "public_search",
                "fallback": self.public_search_error,
                **self.binding.describe(),
            }
        )
        scoped = (
            query
            if not domains
            else ("(" + query + ") (" + " OR ".join("site:" + d for d in domains) + ")")
        )
        try:
            result = BrowserPaperReader.search(
                self, scoped, page=page, domain_type="web"
            )
        finally:
            self.public_search_state = (self.search_query, self.search_page)
        candidates = result["candidates"]
        if domains:
            candidates = [
                p
                for p in candidates
                if any(
                    host_matches(urlsplit(p["url"]).hostname or "", d) for d in domains
                )
            ]
        for entry in candidates:
            self.papers[entry["source"]]["source_kind"] = "webpage"
            entry["source_kind"] = "webpage"
        result.update(
            candidates=candidates,
            domain_type="web",
            transport="local_browser",
            status="已通过浏览器返回网页候选；请打开原始来源核验内容。",
        )
        return result

    def open_source(self, url, source="", location=0, link_page=1):
        # Validate before opening a new browser tab, not after that side effect.
        url = safe_url(url)
        known = self.known_urls()
        if _canonical_url(url) not in {_canonical_url(x) for x in known}:
            raise ValueError("只能打开用户指定、实际检索结果或已读页面中出现的链接")
        if source and source not in self.exposed:
            raise ValueError("请使用已提供的来源编号")
        domain = site_domain(url)
        paper = self.papers.get(source) or next(
            (
                p
                for p in self.papers.values()
                if _canonical_url(p.get("url", "")) == _canonical_url(url)
                or (
                    p.get("pdf_url")
                    and _canonical_url(p["pdf_url"]) == _canonical_url(url)
                )
            ),
            {},
        )
        if not public_pdf.permitted(url, self.read_limits):
            raise ValueError("只可在用户限定的网站内阅读。")
        if not location and link_page == 1 and self._try_public_first(paper, url):
            self.open_requests += 1
            return dict(
                url=paper["read_url"],
                candidates=self._catalogue_entries([paper]),
                links=[],
                link_count=0,
                next_link_page=None,
                availability="article_body",
                status="已直接取得公开 PDF 并核对题名，请按来源编号读取正文。",
            )
        if direct_pdf_url(url) or _canonical_url(url) in self.url_bindings:
            self._source_browser(paper or {"url": url})
            return BrowserPaperReader.open_source(
                self, url, source, location, link_page
            )
        if paper.get("transport") == "local_browser":
            # Publisher links reached from WoS must use the same browser/profile,
            # even when another connected browser also has that publisher open.
            self._source_browser(paper)
            return BrowserPaperReader.open_source(
                self, url, source, location, link_page
            )
        if domain in self.routes.requested and domain not in PUBLIC_SITES:
            self._browser(domain, url)
            return BrowserPaperReader.open_source(
                self, url, source, location, link_page
            )
        if paper.get("source_kind") == "webpage" or domain in PUBLIC_SITES:
            return self._public_open_source(url, source, location, link_page)
        if (
            self.routes.matches(domain)
            or domain in SITES
            or domain in self.routes.requested
            and self.routes.sessions
        ):
            self._browser(domain, url)
            return BrowserPaperReader.open_source(
                self, url, source, location, link_page
            )
        if source and self.papers.get(source, {}).get("transport") == "local_browser":
            # Keep linked publisher pages in the authorized browser as well.
            self._browser(domain, url)
            return BrowserPaperReader.open_source(
                self, url, source, location, link_page
            )
        return self._public_open_source(url, source, location, link_page)

    def _load(self, source):
        paper = self.papers.get(source)
        if self._has_readable_copy(paper) or self._try_public_first(paper):
            return OnlinePaperReader._load(self, source)
        if self.index_only:
            if not paper or not paper.get("openalex_id"):
                raise ValueError("请使用本轮在线目录里的实际〔网N〕编号。")
            if not paper.get("sections"):
                from .citation_pdf import read_public_pdf

                read_public_pdf(paper, self.check)
                self.pages.pop(source, None)
            return OnlinePaperReader._load(self, source)
        if paper and (
            paper.get("transport") == "local_browser"
            or self._use_browser(
                site_domain(paper.get("url", "")),
                "web" if paper.get("source_kind") == "webpage" else "research_paper",
            )
        ):
            # Public discovery is not a reason to discard the browser's access
            # when reading that very same paper, including after a cloud miss.
            if paper.get("transport") != "local_browser":
                paper["transport"] = "local_browser"
                if not paper.get("sections"):
                    paper["fetch_checked"] = False
                    self.pages.pop(source, None)
            self._source_browser(paper)
            return super()._load(source)
        if (
            paper
            and self.routes.sessions
            and (
                not self.key or (paper.get("openalex_id") and not paper.get("sections"))
            )
            and not paper.get("fetch_checked")
        ):
            self._browser_fetch(paper["url"], source, 0, 1)
            self._metadata_checked_sources.add(source)
            paper.update(fetch_checked=True, extractor_version=EXTRACTOR_VERSION)
            return super()._load(source)
        if paper and not paper.get("fetch_checked"):
            self._cloud([site_domain(paper.get("url", ""))])
        try:
            return OnlinePaperReader._load(self, source)
        except TinyFishSearchError as exc:
            if not paper or not self.routes.sessions:
                raise
            self.public_fetch_error = exc
            self._browser_fetch(paper["url"], source, 0, 1)
            self._metadata_checked_sources.add(source)
            # Build read receipts from the actual browser response. An access
            # barrier or an empty response still cannot count as read text.
            paper.update(fetch_checked=True, extractor_version=EXTRACTOR_VERSION)
            return super()._load(source)

    def _load_source(self, source):
        paper = self.papers[source]
        if source in self._metadata_checked_sources:
            return super()._load_source(source)
        self._read_already_open_body(source)
        if (
            paper.get("pdf_url")
            and paper["pdf_url"] != paper.get("url")
            and self._try_indexed_pdf(paper)
        ):
            return OnlinePaperReader._load(self, source)
        missing_metadata = not paper.get("authors") or not paper.get("year")
        if (
            not paper.get("fetch_checked")
            or missing_metadata
            or (
                paper.get("extractor_version", 0) < EXTRACTOR_VERSION
                and paper.get("fetch_diagnostics")
            )
        ):
            self._metadata_checked_sources.add(source)
            self.open_source(paper["url"], source)
            paper.update(fetch_checked=True, extractor_version=EXTRACTOR_VERSION)
        return super()._load_source(source)

    def _read_already_open_body(self, source):
        """Reuse a reader the user already unlocked, without copying its login state."""
        paper = self.papers[source]
        if paper.get("sections") or not hasattr(self.routes, "refresh_tabs"):
            return
        if not hasattr(self, "_checked_open_body"):
            self._checked_open_body = set()
        if source in self._checked_open_body:
            return
        self._checked_open_body.add(source)
        self.routes.refresh_tabs()
        normal = lambda s: re.sub(r"[^\w\u3400-\u9fff]", "", s).casefold()
        title = normal(paper["title"])
        if len(title) < 8:
            return
        if self.binding is None:
            return
        for tab in self.routes.tabs:
            if not public_pdf.permitted(tab["url"], self.read_limits):
                continue
            if tab["session"] != self.binding.sid or tab["id"] == self.binding.tab_id:
                continue
            if title not in normal(tab.get("title", "")) or not re.search(
                r"/reader/|/articles?/|/full/", urlsplit(tab["url"]).path
            ):
                continue
            other = None
            try:
                other = self.routes.bridge.bind(tab["session"], tab["id"])
                page = other.request("snapshot", self.check)
                page = self._settle_reader(page, other, source)
                # A trial/gated page stays unread. Normal fallback asks for verification.
                if page.get("status") in {
                    "needs_user",
                    "permission_required",
                } or page.get("error"):
                    continue
                self._ingest(page, source)
                if paper.get("sections"):
                    return
            except ValueError:
                continue
            finally:
                if other:
                    other.close(return_to_app=True)
