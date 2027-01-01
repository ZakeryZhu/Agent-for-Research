"""Narrow WoS/CNKI routes. URLs and browser authentication never enter the prompt."""

import html
import re
import time
import unicodedata
from urllib.parse import urlsplit, parse_qs

from thesis_research.paper_hunt import SearchClock

from .agy_chrome import (
    USER_GATES,
    VERIFY_LOST,
    TaskPage,
    Unavailable,
    chrome,
    parse_pages,
    problem,
    wait_for_user,
)
from .agy_public import normal
from .public_pdf import public_url, text_copy
from .wos_recovery import _count

_HOME = {
    "wos": "https://www.webofscience.com/wos/woscc/basic-search",
    "cnki": "https://kns.cnki.net/kns8s/search",
}
_SITE = {
    "wos": {"www.webofscience.com", "webofscience.com"},
    "cnki": {"kns.cnki.net", "kns8.cnki.net"},
}
_GATE = re.compile(
    r"拖动.{0,10}拼图|滑块验证|请完成安全验证|verify (?:you are|that you are) human|人机验证|请先通过.{0,8}验证|captcha challenge|just a moment|validate user",
    re.I,
)
_LINK = re.compile(r'\blink "(.+?)"(?: description=".*?")? url="(https://[^"\s]+)"')
_HEADING = re.compile(r'\bheading "([^"]{9,440})" level="1"')
_QUERY = re.compile(r"""[A-Za-z0-9\u3400-\u9fffÀ-ž .,'’()\-–"]{2,100}""")
_UI = re.compile(
    r'\buid=\d+_\d+ (?:(?:StaticText|heading|paragraph) )?"(.*)"(?: level="\d+")?$'
)


def _idle_search_widget(url, snap):
    """The empty, off-screen CNKI template still has a nonzero layout box."""
    if host(url) not in _SITE["cnki"] or urlsplit(url).path.lower().rstrip("/") not in {
        "/kns8s/search",
        "/kns8/search",
    }:
        return False
    if snap.count("拖动下方拼图完成验证") != 1:
        return False
    if re.search(
        r"(?im)\buid=\d+_\d+\s+(?:alertdialog|dialog|slider|iframe|canvas)\b|"
        r"验证失败|请重试验证|请先完成验证|访问异常|访问过于频繁|请完成安全验证",
        snap,
    ):
        return False
    # Recognise only CNKI's empty footer: instruction, close icon, label,
    # refresh icon. Loaded puzzle media or any other control invalidates it.
    tail = snap.split("拖动下方拼图完成验证", 1)[1].splitlines()
    if len(tail) < 4:
        return False
    if not (
        re.search(r'\bimage "close"', tail[1])
        and re.search(r'"安全验证"', tail[2])
        and re.search(r'\bimage "refresh"', tail[3])
    ):
        return False
    if any(
        re.search(r"\buid=\d+_\d+\s+(?:image|button|iframe|canvas)\b", x, re.I)
        for x in tail[4:]
    ):
        return False
    return any(
        re.search(r"\b(?:textbox|searchbox|combobox)\b", line)
        and not re.search(r"\b(?:disabled|readonly)\b", line)
        and re.search(r"检索词|请输入|搜索|主题|检索", line)
        for line in snap.splitlines()
    ) or bool(candidates("cnki", snap, url))


def _visible_snapshot(tabs, tab, url, snap):
    """CNKI keeps its idle puzzle's label in Chrome's accessibility tree."""
    if not host(url).endswith(".cnki.net") or "拖动下方拼图" not in snap:
        return snap
    if problem(url) in USER_GATES:
        return snap
    if _idle_search_widget(url, snap):
        return snap.replace("拖动下方拼图完成验证", "")
    try:
        tabs.call(
            "wait_for", pageId=tab, text=["拖动下方拼图"], visible=True, timeout=650
        )
        visible = True
    except Unavailable as exc:
        if exc.code != "chrome_text_not_visible":
            raise
        visible = False
    if parse_pages(tabs.call("list_pages")).get(tab) != url:
        raise Unavailable("page_changed")
    if visible:
        return snap
    # Remove only this known inactive widget. Preserve other challenges,
    # including a real sign-in redirect or a second visible verification.
    return re.sub(r"拖动下方拼图(?:完成验证)?", "", snap)


def _read_snapshot(tabs, tab, url):
    return _visible_snapshot(tabs, tab, url, tabs.read(tab, url))


def verified_snapshot(tabs, tab, url):
    snap = _read_snapshot(tabs, tab, url)
    if _GATE.search(snap):
        return wait_for_user(
            tabs,
            tab,
            url,
            lambda u: u == url,
            challenge=_GATE,
            inspect_snapshot=_visible_snapshot,
        )
    return snap


def host(url):
    try:
        u = urlsplit(url)
        if (
            u.scheme == "https"
            and u.hostname == u.netloc
            and len(url) <= 8192
            and not re.search(r"[\s\\\x00-\x1f]", url)
        ):
            return u.netloc
    except ValueError:
        pass
    return ""


def entry(kind, url):
    if host(url) not in _SITE[kind]:
        return False
    path = urlsplit(url).path.lower()
    return (
        path.startswith("/wos/")
        if kind == "wos"
        else path.startswith(("/kns8s/", "/kns8/", "/kcms2/article/", "/kcms/detail/"))
    )


def article(kind, url):
    if not entry(kind, url):
        return False
    path = urlsplit(url).path.lower()
    return (
        "/full-record/" in path
        if kind == "wos"
        else path.startswith(("/kcms2/article/abstract", "/kcms/detail/"))
    )


def body_url(kind, url):
    h = host(url)
    if not h:
        return False
    path = urlsplit(url).path.lower()
    if kind == "wos":
        if h in ("www.proquest.com", "proquest.com"):
            return path.startswith("/docview/")
        if h == "www.nature.com":
            return path.startswith("/articles/")
        if h == "www.frontiersin.org":
            return path.endswith("/full")
        if h == "journals.plos.org":
            return "/article" in path
        if h in {
            "www.tandfonline.com",
            "tandfonline.com",
            "journals.sagepub.com",
            "onlinelibrary.wiley.com",
        }:
            return bool(re.fullmatch(r"/doi/(?:full/)?10\.\d{4,9}/[\w.()-]+/?", path))
        if h == "link.springer.com":
            return path.startswith("/article/")
        if h == "pmc.ncbi.nlm.nih.gov":
            return path.startswith("/articles/")
        if h in _SITE[kind] and path == "/api/gateway":
            dest = parse_qs(urlsplit(url).query).get("DestURL", [])
            return (
                len(dest) == 1
                and host(dest[0]) not in _SITE[kind]
                and body_url(kind, dest[0])
            )
    if kind == "cnki":
        if h == "bar.cnki.net" and path == "/bar/download/order":
            # Called only for a labelled HTML reader link, never a download or checkout.
            return set(parse_qs(urlsplit(url).query)) == {"id"}
        return h in {
            "kns.cnki.net",
            "kns8.cnki.net",
            "reader.cnki.net",
            "x.cnki.net",
            "html.rhhz.net",
            "cnki.net",
        } and any(
            part in path
            for part in (
                "/reader/",
                "/read/",
                "/html",
                "/reader",
                "/readhtml",
                "/kcms2/article/read",
            )
        )
    return False


def candidates(kind, text, url):
    """Extract record titles and associated reading links from a site snapshot."""
    if not entry(kind, url):
        return []
    results = []
    current = None
    if article(kind, url):
        headings = [
            s
            for s in _HEADING.findall(text)
            if normal(s) not in {"wostopheader", "webofscience", "中国知网"}
        ]
        root = re.search(r'RootWebArea "([^"]+)"', text)
        if headings:
            title = next(
                (s for s in headings if root and normal(s) in normal(root[1])),
                headings[0],
            )
            current = {"title": title, "url": url, "links": []}
            results.append(current)
    for line in text.splitlines():
        if len(line) > 18000:
            continue
        match = _LINK.search(line)
        if not match:
            continue
        label, link = match[1].strip(), html.unescape(match[2])
        if article(kind, link) and len(normal(label)) >= 6 and len(label) <= 500:
            if article(kind, url):
                continue
            current = {"title": label, "url": link, "links": []}
            results.append(current)
        elif (
            current
            and public_url(link)
            and re.search(r"\b(?:pdf|full text|open access)\b|全文|原文", label, re.I)
        ):
            current.setdefault("public", []).append(link)
        if current and body_url(kind, link):
            if kind == "wos" and not re.search(
                r"full text|full article|全文|原文", label, re.I
            ):
                continue
            if kind == "cnki" and not re.fullmatch(
                r"HTML\s*(?:全文)?阅读|在线阅读|阅读原文", label, re.I
            ):
                continue
            if link not in current["links"]:
                current["links"].append(link)
    return results


def _record_doi(snapshot, title):
    """Read the selected WoS record's own DOI, never identifiers from its references."""
    from thesis_research.openalex import identifier

    header = re.split(
        r'(?im)^.*?\b(?:heading|button|StaticText) "(?:Cited References|References|参考文献|引用的参考文献)\b',
        snapshot[:48000],
        maxsplit=1,
    )[0]
    name = normal(title)
    root = re.search(r'RootWebArea "([^"]+)"', header)
    if len(name) < 8 or not (
        any(normal(h) == name for h in _HEADING.findall(header))
        or (root and normal(root[1]).startswith(name))
    ):
        return ""
    found = set()
    previous = ""
    for line in header.splitlines():
        label = re.search(
            r'\b(?:StaticText|link|heading|paragraph) "([^"]{1,320})"', line
        )
        if not label:
            continue
        value = label[1].strip()
        link = _LINK.search(line)
        if link and re.fullmatch(
            r"https://(?:dx\.)?doi\.org/10\.\d{4,9}/[A-Za-z0-9_./()-]{1,180}",
            link[2],
            re.I,
        ):
            found.add(identifier(link[2]))
        doi = re.fullmatch(
            r"(doi\s*[:：]?\s*|https?://(?:dx\.)?doi\.org/)?(10\.\d{4,9}/[A-Za-z0-9_./()-]{1,180})",
            value,
            re.I,
        )
        if doi and (doi[1] or previous.lower().rstrip(" :：") == "doi"):
            found.add(identifier(doi[2]))
        previous = value
    found.discard("")
    return found.pop() if len(found) == 1 else ""


def paper_text(title, snap):
    if _GATE.search(snap):
        return ""
    lines = []
    for line in snap.splitlines():
        value = _UI.search(line.strip())
        if not value:
            continue
        s = value[1].strip()
        if not s or any(
            x in s for x in ("https://", "http://", "@", "登录", "退出", "我的账户")
        ):
            continue
        if not lines or lines[-1] != s:
            lines.append(s)
    identity = normal(title)
    if not identity or identity not in normal(snap[:9000]):
        return ""
    data = unicodedata.normalize("NFKC", "\n".join(lines))
    # Some readers flatten all the paragraphs in a Chinese PDF into one
    # accessibility node for each page, including the numbered headings.
    data = re.sub(
        r"(?<=\s)([1-9][.、]?\s+(?:引言|绪论|结语|讨论|研究方法|研究结果|结论|参考文献))(?=\s)",
        r"\n\1",
        data,
    )
    start = re.search(
        r"(?im)^(?:\d+[.、]?\s*)?(?:introduction|background|引言|绪论|前言|研究背景|一[、. ]|正文)",
        data,
    )
    if start:
        data = data[start.start() :]
    markers = re.findall(
        r"(?im)^(?:[0-9.]+\s*)?(?:materials and methods|methodology|methods|results|discussion|conclusions?|references|limitations|引言|绪论|结论|结语|讨论|研究结果|研究方法|参考文献|[一二三四五六七八九][、. ])",
        data,
    )
    if (
        len(data) < 1800
        or len(set(markers)) < 2
        or len(data) > 500000
        or not re.search(
            r"(?i)conclusion|discussion|references|总结|局限|结语|结论|参考文献", data
        )
    ):
        return ""
    return data


def related(query, title):
    if not query:
        return False
    words = re.findall(r"[a-z0-9à-ž]{3,}|[\u3400-\u9fff]{2,}", query.lower())
    return any(
        (
            word in title.lower()
            or (
                ord(word[0]) >= 0x3400
                and any(word[i : i + 2] in title for i in range(len(word) - 1))
            )
        )
        for word in words
    )


class Site:
    site_only: bool

    def __init__(self, kind, check, event):
        self.kind = kind
        self.check = check
        self.event = event
        self.tried = set()
        self.rows = []
        self.query = ""
        self.clock = SearchClock()
        self.current_paper = None
        self.empty_queries = set()
        self.wos_key = None
        self.checked_dois = set()
        self.page = TaskPage(event)
        self.wos_records = set()
        self.public_records = {}
        self.browser_detached = False

    def close(self):
        self.page.close()
        self.rows.clear()
        self.wos_records.clear()
        self.public_records.clear()

    def alive(self):
        self.check()

    def search(self, query):
        self.alive()
        query = " ".join(query.split())
        if not _QUERY.fullmatch(query) or re.search(
            r"(?i)(?:token|password|[a-z0-9]{32})", query
        ):
            raise Unavailable("public_keywords_required")
        if query.casefold() in self.empty_queries:
            return dict(status="change_query", records=[], reason="zero_results")
        if not self.query:
            self.query = query
            with chrome.lease(self.alive, self.event) as tabs:
                self.page.bind(tabs)
                tabs.verification_clock = self.clock
                found = {}
                old = [url for url in tabs.original.values() if entry(self.kind, url)]

                def collect(data, url):
                    for row in candidates(self.kind, data, url):
                        key = normal(row["title"])
                        if key not in found or len(row["links"]) > len(
                            found[key]["links"]
                        ):
                            found[key] = row

                for tab, url in [(i, u) for i, u in tabs.original.items() if u in old][
                    -4:
                ]:
                    try:
                        snap = _read_snapshot(tabs, tab, url)
                    except Unavailable:
                        continue
                    if _GATE.search(snap):
                        continue
                    collect(snap, url)
                if not any(related(query, v["title"]) for v in found.values()):
                    found.clear()
                    if self._search_new(tabs, collect) == "confirmed_zero":
                        self.empty_queries.add(self.query.casefold())
                        self.query = ""
                        if len(self.empty_queries) >= 2:
                            raise Unavailable("zero_results")
                        return dict(
                            status="change_query", records=[], reason="zero_results"
                        )
                rows = list(found.values())
                rows.sort(
                    key=lambda r: (
                        not related(query, r["title"]),
                        not (r.get("public") or r["links"]),
                    )
                )
                self.rows = rows
                if self.kind == "wos":
                    self.wos_records = {
                        (r["title"], r["url"]) for r in rows if article("wos", r["url"])
                    }
            if not self.rows:
                raise Unavailable("no_readable_site_results")
            self.event("AGY 站内题录", site=self.kind, count=len(self.rows))
        return self.catalogue(1)

    def catalogue(self, page):
        self.alive()
        start = (page - 1) * 20
        if not 0 <= start < len(self.rows):
            raise Unavailable("unknown_site_page")
        return dict(
            status="choose_index",
            site=self.kind,
            page=page,
            next_page=page + 1 if start + 20 < len(self.rows) else None,
            tried=[n - start for n in sorted(self.tried) if start < n <= start + 20],
            records=[
                dict(
                    index=n,
                    title=row["title"],
                    reading_link=bool(row.get("public") or row["links"]),
                )
                for n, row in enumerate(self.rows[start : start + 20], 1)
            ],
        )

    def _search_new(self, tabs, collect):
        home = _HOME[self.kind]
        with tabs.background(home, lambda u: entry(self.kind, u)) as (tab, url):
            for attempt in range(4):
                self.alive()
                if attempt:
                    time.sleep(0.45)
                snap = verified_snapshot(tabs, tab, url)
                boxes = [
                    l
                    for l in snap.splitlines()
                    if re.search(r"\b(?:textbox|searchbox|combobox)\b", l)
                    and re.search(
                        "search|检索词|请输入|搜索|topic|主题|documents|关键词", l, re.I
                    )
                    and not re.search(
                        "filter|login|sign.in|password|email|机构|账号|订阅", l, re.I
                    )
                ]
                if boxes:
                    break
            if not boxes:
                raise Unavailable("site_search_unavailable")
            uid = re.search(r"\buid=(\d+_\d+)", boxes[0])
            if not uid:
                raise Unavailable("site_search_unavailable")
            tabs.call("fill", pageId=tab, uid=uid[1], value=self.query)
            tabs.call("press_key", pageId=tab, key="Enter")
            last_zero = None
            for _ in range(6):
                time.sleep(0.65)
                actual = parse_pages(tabs.call("list_pages")).get(tab, "")
                if problem(actual) in USER_GATES:
                    tabs.owned[tab] = actual
                    actual = wait_for_user(
                        tabs, tab, actual, lambda u: entry(self.kind, u)
                    )
                if problem(actual):
                    tabs.owned[tab] = actual
                    raise Unavailable(problem(actual))
                if not entry(self.kind, actual):
                    raise Unavailable("site_sign_in_required")
                tabs.owned[tab] = actual
                snap = verified_snapshot(tabs, tab, actual)
                if candidates(self.kind, snap, actual):
                    collect(snap, actual)
                    return
                if self.kind == "wos":
                    title = re.search(r'RootWebArea "([^"]+)"', snap)
                    tab_info = dict(url=actual, title=title[1] if title else "")
                    if _count(tab_info, self.query) == 0:
                        if last_zero == actual:
                            return "confirmed_zero"
                        last_zero = actual
                    else:
                        last_zero = None

    def read(self, index):
        if not 1 <= index <= len(self.rows):
            raise Unavailable("unknown_site_index")
        self.alive()
        if index in self.tried:
            return None
        self.tried.add(index)
        self.current_paper = normal(self.rows[index - 1]["title"])
        try:
            self.alive()
            row = self.rows[index - 1]
            can_check = (
                self.kind == "wos"
                and not getattr(self, "site_only", False)
                and callable(self.wos_key)
                and (row["title"], row.get("url")) in self.wos_records
            )
            try:
                body = (
                    self._indexed_record(row, index, set())
                    if self.browser_detached
                    else self._read(index)
                )
            except Unavailable as exc:
                if exc.code != "page_changed" or not can_check:
                    raise
                # Never navigate or close a page the user may now own. The
                # already confirmed catalogue is enough for a public lookup.
                self.browser_detached = True
                self.page.close()
                self.alive()
                self.event("AGY 已停止操作变更页面", rank=index)
                body = self._indexed_record(row, index, set())
            self.alive()
            if body or len(self.tried) == len(self.rows):
                self.page.close()
            return body
        except Exception:
            self.page.close()
            raise
        finally:
            self.current_paper = None

    def _indexed_record(self, row, index, excluded, record_doi=""):
        """Resolve a DOI from an inspected detail, or a confirmed catalogue title."""
        from thesis_research.openalex import OpenAlex, IndexUnavailable, identifier
        from thesis_research.tinyfish import _identity
        from .public_pdf import read

        title = row["title"]
        if (
            self.kind != "wos"
            or getattr(self, "site_only", False)
            or not callable(self.wos_key)
            or (not record_doi and (title, row["url"]) not in self.wos_records)
            or (record_doi and record_doi in self.checked_dois)
            or len(normal(title)) < (8 if record_doi else 18)
            or len(title) > 300
            or re.search(
                r"(?i)https?:|@|\\|[\x00-\x1f]|(?:token|password)\s*[=:]", title
            )
        ):
            return None
        self.alive()
        service = OpenAlex(self.alive, self.wos_key())
        service.remaining = 1
        service.request_timeout = 3
        try:
            # resolve(title) demands one exact hit. No partial or fuzzy match.
            item = service.resolve(record_doi or title)
        except IndexUnavailable:
            self.event("AGY 核对 WoS 题名", rank=index, matched=False)
            return None
        self.alive()
        doi = identifier(item.get("doi") or "")
        if (
            item.get("is_retracted")
            or not doi.startswith("https://doi.org/")
            or (record_doi and doi != record_doi)
            or _identity(title) != _identity(item.get("title") or "")
        ):
            self.event("AGY 核对 WoS 题名", rank=index, matched=False)
            return None
        url = public_url(item.get("pdf_url"), indexed=True)
        self.event("AGY 核对 WoS 题名", rank=index, matched=True, pdf=bool(url))
        self.public_records[index] = dict(
            title=title,
            authors=item.get("authors") or [],
            source=f"WoS {index}",
            doi=doi.removeprefix("https://doi.org/"),
        )
        if doi in self.checked_dois:
            return None
        self.checked_dois.add(doi)
        if not url or url in excluded:
            return None
        hit = read(url, title, self.alive, indexed=True)
        self.alive()
        self.event("AGY 核对 WoS 公开全文", rank=index, found=bool(hit))
        if hit:
            actual, sections = hit
            return dict(
                title=title,
                url=actual,
                rank=index,
                site=self.kind,
                pages=len(sections),
                doi=doi.removeprefix("https://doi.org/"),
                text="\n\n".join(s["title"] + "\n" + s["text"] for s in sections),
            )
        return None

    def _read(self, index):
        row = self.rows[index - 1]
        title = row["title"]

        public = list(row.get("public", ()))
        blocked = set()
        doi = ""
        lookup = (
            self.kind == "wos"
            and not getattr(self, "site_only", False)
            and callable(self.wos_key)
        )

        def result(snap):
            if re.search(
                r"snapshot (?:is )?truncated|subscribe to read|preview of subscription content",
                snap,
                re.I,
            ):
                return None
            text = paper_text(title, snap)
            if text:
                return dict(title=title, rank=index, text=text, site=self.kind)

        def allowed(url):
            return body_url(self.kind, url) and (
                not getattr(self, "site_only", False)
                or self.kind == "cnki"
                and host(url).endswith(".cnki.net")
            )

        with chrome.lease(self.alive, self.event) as tabs:
            self.page.bind(tabs)
            tabs.verification_clock = self.clock
            for n, u in [(i, u) for i, u in tabs.original.items() if allowed(u)][-4:]:
                try:
                    if body := result(_read_snapshot(tabs, n, u)):
                        return body
                except Unavailable:
                    continue
            links = list(row["links"])
            if not links:
                try:
                    with tabs.background(
                        row["url"], lambda u: article(self.kind, u)
                    ) as (n, u):
                        snap = verified_snapshot(tabs, n, u)
                        if lookup:
                            # A single-page app can initially expose only its shell.
                            for attempt in range(4):
                                doi = _record_doi(snap, title)
                                if (
                                    doi
                                    or attempt == 3
                                    or (normal(title) in normal(snap) and "DOI" in snap)
                                ):
                                    break
                                self.alive()
                                time.sleep(0.45)
                                snap = verified_snapshot(tabs, n, u)
                            self.event("AGY 核对 WoS 标识", rank=index, found=bool(doi))
                        for r in candidates(self.kind, snap, u):
                            if normal(r["title"]) == normal(title):
                                public.extend(r.get("public", ()))
                                links.extend(r["links"])
                except Unavailable as exc:
                    if exc.code in {
                        *USER_GATES,
                        VERIFY_LOST,
                        "page_changed",
                        "unconfirmed_tab",
                        "site_time_budget",
                        "chrome_permission_unavailable",
                        "chrome_transport_unavailable",
                        "chrome_no_session",
                    }:
                        raise
            for link in dict.fromkeys(links):
                if not allowed(link):
                    continue
                self.alive()
                try:
                    with tabs.background(link, allowed) as (n, u):
                        for attempt in range(3):
                            if attempt:
                                time.sleep(0.5)
                            snap = verified_snapshot(tabs, n, u)
                            if body := result(snap):
                                return body
                except Unavailable as exc:
                    if exc.code in {
                        *USER_GATES,
                        VERIFY_LOST,
                        "page_changed",
                        "unconfirmed_tab",
                        "site_time_budget",
                        "chrome_permission_unavailable",
                        "chrome_transport_unavailable",
                        "chrome_no_session",
                    }:
                        raise
                    blocked.add(link)

        # AGY's session stays inside its own Chrome. No credentials or
        # browser state accompany these independently public links.
        if not getattr(self, "site_only", False):
            for url in dict.fromkeys(public):
                self.alive()
                if url not in blocked and (body := text_copy(url, title, self.alive)):
                    return dict(body, rank=index, site=self.kind)
            if lookup:
                return self._indexed_record(row, index, blocked | set(public), doi)
        return None
