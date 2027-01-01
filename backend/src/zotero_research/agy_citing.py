"""Read an OpenAlex shortlist using AGY's Chrome connection after a public miss."""

import html
import re
import time
from contextlib import closing
from urllib.parse import quote, urlsplit

import httpx

from thesis_research.paper_hunt import SearchClock
from .agy_chrome import (
    USER_GATES,
    VERIFY_LOST,
    TaskPage,
    Unavailable,
    chrome,
    parse_pages,
)
from .agy_public import normal
from .agy_site import _HEADING, _LINK, host, paper_text, verified_snapshot
from .browser_pdf import _extract_pdf
from .public_pdf import permitted, text_copy

# Only article views, never a URL provided by the model, a checkout, a download
# action in the user's browser, or an arbitrary DOI redirect.
_DOI = r"10\.\d{4,9}/[a-zA-Z0-9_.()-]{2,170}"
_EPRINTS = {"doras.dcu.ie", "eprints.whiterose.ac.uk"}
_ROUTES = {
    **{domain: r"/(?:id/eprint/)?\d+" for domain in _EPRINTS},
    "link.springer.com": rf"/article/{_DOI}",
    "www.nature.com": r"/articles/[\w.-]+",
    "www.frontiersin.org": rf"/(?:journals/[\w-]+/)?articles/{_DOI}/full",
    "www.tandfonline.com": rf"/doi/(?:abs/|full/)?{_DOI}",
    "journals.sagepub.com": rf"/doi/(?:abs/|full/)?{_DOI}",
    "onlinelibrary.wiley.com": rf"/doi/(?:abs/|full/)?{_DOI}",
    "www.sciencedirect.com": r"/science/article/(?:abs/)?pii/[A-Za-z0-9]+",
    "academic.oup.com": r"/[\w-]+/article/[\w.-]+(?:/[\w.-]+){1,4}",
    "direct.mit.edu": r"/[\w-]+/article/[\w.-]+(?:/[\w.-]+){1,4}",
    "pmc.ncbi.nlm.nih.gov": r"/articles/PMC\d+",
    "www.mdpi.com": r"/[\dX-]+/\d+/\d+/\d+",
    "arxiv.org": r"/(?:abs|html)/\d{4}\.\d{4,5}(?:v\d+)?",
    "aclanthology.org": r"/[\w.-]+",
    "www.researchgate.net": r"/publication/\d+[\w.-]*",
    "www.semanticscholar.org": r"/paper/[\w.-]+/[a-f0-9]{40}",
}
_JOURNALS = {
    "www.etasr.com",
    "etasr.com",
    "sol.sbc.org.br",
    "revistas.usp.br",
    "periodicos.ufmg.br",
    "www.erudit.org",
    "ojs.aaai.org",
    "journals.openedition.org",
    "revistas.ufrj.br",
}
_OJS = re.compile(
    r"(/(?:index\.php/)?[\w-]+/article/)(view|download)/(\d+)(?:/(\d+))?/?"
)
_CONNECTION_ERRORS = {
    "chrome_transport_unavailable",
    "chrome_permission_unavailable",
    "chrome_no_session",
}


def article(url):
    if not isinstance(url, str) or not host(url) or len(url) > 800:
        return False
    parts = urlsplit(url)
    if parts.query or parts.fragment or ".." in url or "%" in url:
        return False
    if parts.netloc in _JOURNALS:
        m = _OJS.fullmatch(parts.path)
        return bool(m and m[2] == "view" and not m[4])
    pattern = _ROUTES.get(parts.netloc)
    return bool(pattern and re.fullmatch(pattern, parts.path.rstrip("/"), re.ASCII))


def landing(paper):
    for url in (
        paper.get("url"),
        *paper.get("alternate_urls", []),
        paper.get("pdf_url"),
    ):
        if not isinstance(url, str) or not host(url):
            continue
        if article(url):
            yield url
            continue
        parts = urlsplit(url)
        if parts.query or parts.fragment:
            continue
        m = _OJS.fullmatch(parts.path)
        if m and parts.netloc in _JOURNALS:
            yield "https://" + parts.netloc + m[1] + "view/" + m[3]
        if parts.netloc in _EPRINTS and (
            record := re.fullmatch(
                r"(/(?:id/eprint/)?\d+/)\d+/[\w.-]+\.pdf", parts.path, re.I
            )
        ):
            yield "https://" + parts.netloc + record[1]
        if parts.netloc == "arxiv.org" and parts.path.startswith("/pdf/"):
            yield url.replace("/pdf/", "/html/").removesuffix(".pdf")
        if parts.netloc == "aclanthology.org" and parts.path.endswith(".pdf"):
            yield url[:-4] + "/"
    doi = paper.get("doi") or ""
    if not re.fullmatch(_DOI, doi, re.ASCII) or ".." in doi:
        return
    prefix, suffix = doi.split("/")
    if prefix in {"10.1007", "10.1186"}:
        yield "https://link.springer.com/article/" + doi
    elif prefix == "10.1038":
        yield "https://www.nature.com/articles/" + suffix
    elif prefix == "10.3389":
        yield "https://www.frontiersin.org/articles/" + doi + "/full"
    elif prefix in {"10.1080", "10.1177", "10.1002", "10.1111"}:
        site = {
            "10.1080": "www.tandfonline.com",
            "10.1177": "journals.sagepub.com",
        }.get(prefix, "onlinelibrary.wiley.com")
        yield f"https://{site}/doi/full/{doi}"


def journal_file(page, link, paper):
    """Only accept the exact indexed file confirmed on its live journal page."""
    if host(page) not in _JOURNALS or not article(page):
        return ""
    base = page.rstrip("/")
    if not link.startswith(base + "/") or not re.fullmatch(
        r"\d+", link[len(base) + 1 :]
    ):
        return ""
    download = link.replace("/article/view/", "/article/download/")
    return download if download == paper.get("pdf_url") else ""


def journal_pdf(url, page, paper, check):
    # A public, independently verified PDF link. Never forward browser state.
    import pypdfium2 as pdfium

    data = bytearray()
    try:
        with httpx.stream(
            "GET",
            url,
            trust_env=False,
            follow_redirects=False,
            headers={"Referer": page},
            timeout=httpx.Timeout(12, connect=5),
        ) as response:
            if response.status_code != 200:
                return
            for part in response.iter_bytes():
                check()
                if len(data) + len(part) > 24 * 1024 * 1024:
                    return
                data.extend(part)
        if not data.startswith(b"%PDF-"):
            return
        pages, cut = _extract_pdf(bytes(data), paper["title"], check, [], True)
    except (httpx.HTTPError, OSError, ValueError, IndexError, pdfium.PdfiumError):
        check()
        return
    if cut or len(pages) < 2:
        return
    text = "\n\n".join(p["title"] + "\n" + p["text"] for p in pages)
    if len(text) >= 1600:
        return dict(text=text, pages=len(pages))


def matches(snap, title):
    root = re.search(r'RootWebArea "([^"]+)"', snap[:2500])
    key = normal(title)
    return any(normal(h) == key for h in _HEADING.findall(snap)) or bool(
        root and key in normal(root[1])
    )


def document_panel(tabs, tab, url, snap, check):
    # EPrints may keep the file link behind a separate tab inside the
    # verified article. Never click a link on an existing user tab.
    if host(url) not in _EPRINTS or tab not in tabs.owned:
        return snap
    panel = re.search(r'\buid=(\d+_\d+) tab "Documents" selectable\b', snap)
    if not panel or any("PDF" in a for a, _ in _LINK.findall(snap)):
        return snap
    check()
    if parse_pages(tabs.call("list_pages")).get(tab) != url:
        raise Unavailable("page_changed")
    tabs.call("click", pageId=tab, uid=panel[1])
    for _ in range(3):
        check()
        time.sleep(0.25)
        snap = verified_snapshot(tabs, tab, url)
        if ".pdf" in snap.lower():
            break
    return snap


def read_page(tabs, url, paper, check) -> dict | None:
    title = paper["title"]
    with tabs.background(url, lambda u: article(u) and host(u) == host(url)) as (
        tab,
        actual,
    ):
        for attempt in range(2):
            check()
            snap = verified_snapshot(tabs, tab, actual)
            if matches(snap, title):
                break
            if attempt or len(snap) > 8000:
                return
            time.sleep(0.4)
        text = paper_text(title, snap)
        # A long abstract with references or a navigation menu is insufficient.
        if (
            text
            and re.search(
                r"(?im)^(?:[\d.]+\s*)?(?:introduction|background|引言|绪论)", text
            )
            and re.search(
                r"(?im)^(?:[\d.]+\s*)?(?:methods|results|discussion|conclusions?|结论|研究方法|结果|讨论)",
                text,
            )
            and not re.search(
                r"(?i)snapshot (?:is )?truncated|subscribe to read|preview of subscription content",
                snap,
            )
        ):
            return dict(text=text)
        snap = document_panel(tabs, tab, actual, snap, check)
        for label, link in _LINK.findall(snap):
            if not re.search(r"\bPDF\b|全文下载", label, re.I):
                continue
            link = html.unescape(link)
            if host(link) != host(actual):
                continue
            if file := journal_file(actual, link, paper):
                return journal_pdf(file, actual, paper, check)
            if host(actual) in _EPRINTS and link != paper.get("pdf_url"):
                continue
            if link != actual and link.lower().endswith(".pdf"):
                return text_copy(link, title, check)


def search(tabs, paper, check, limits):
    # Search only for the exact public title supplied by the citation index.
    title = paper["title"]
    if len(title) > 300 or re.search(r"@|://|[\x00-\x1f]", title):
        return
    url = "https://www.semanticscholar.org/search?q=" + quote(title, safe="")
    if not permitted(url, limits):
        return
    with tabs.background(url, lambda u: u == url) as (tab, actual):
        for i in range(3):
            check()
            snap = verified_snapshot(tabs, tab, actual)
            for label, link in _LINK.findall(snap):
                if (
                    normal(label) == normal(title)
                    and article(link)
                    and permitted(link, limits)
                ):
                    return link
            if i < 2:
                time.sleep(0.5)


def read_shortlist(papers, check, event, limits=(), budget=None, *, clock=None):
    """At most one lease per task. Use only public catalogue identifiers."""
    clock = clock or SearchClock()
    until = None if budget is None else time.monotonic() + budget - clock.waited
    seen = set()

    def alive():
        check()
        if (
            until is not None
            and not clock.waiting
            and time.monotonic() >= until + clock.waited
        ):
            raise Unavailable("site_time_budget")

    ranked, others, alternatives = [], [], []
    for index, paper in enumerate(papers, 1):
        if paper.get("is_retracted") or len(normal(paper["title"])) < 8:
            continue
        urls = list(
            dict.fromkeys(
                u for u in landing(paper) if article(u) and permitted(u, limits)
            )
        )
        if urls:
            ranked.append((index, paper, urls[0]))
            # Check every paper once before going back to another known copy.
            alternatives.extend((index, paper, u) for u in urls[1:3])
        elif permitted("https://www.semanticscholar.org/", limits):
            others.append((index, paper, ""))
    if not ranked and not others:
        return
    # Check known file records before abstract-only publisher pages, but
    # keep the original citation rank in both the result and the audit trail.
    ranked.sort(key=lambda row: host(row[2]) not in _EPRINTS | _JOURNALS)
    with chrome.lease(alive, event) as tabs, closing(TaskPage(event)) as page:
        page.bind(tabs)
        tabs.verification_clock = clock
        for rank, paper, url in ranked + others + alternatives:
            alive()
            domain = host(url) if url else "www.semanticscholar.org"
            event("AGY 浏览器核对施引论文", rank=rank, site=domain)
            try:
                if not url:
                    url = search(tabs, paper, alive, limits)
                if not url or url in seen:
                    continue
                seen.add(url)
                domain = host(url)
                body = read_page(tabs, url, paper, alive)
                alive()
                if body:
                    event(
                        "AGY 浏览器核实正文",
                        rank=rank,
                        site=domain,
                        pages=body.get("pages"),
                        characters=len(body["text"]),
                    )
                    return dict(
                        body,
                        title=paper["title"],
                        source=paper["source"],
                        doi=paper.get("doi", ""),
                        rank=rank,
                        via="agy_chrome",
                    )
            except Unavailable as error:
                if error.code in _CONNECTION_ERRORS or error.code in {
                    "site_time_budget",
                    *USER_GATES,
                    VERIFY_LOST,
                    "page_changed",
                    "unconfirmed_tab",
                }:
                    raise
                event("AGY 跳过不可读题录", rank=rank, reason=error.code)
