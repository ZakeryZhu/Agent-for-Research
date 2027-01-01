"""Read one verified citing paper. No general web searches or client tools."""

import re
from contextlib import contextmanager
from urllib.parse import urlsplit
import httpx

from thesis_research.paper_hunt import SearchClock, HaltAcquisition
from thesis_research.tinyfish import (
    EXTRACTOR_VERSION,
    OnlinePaperReader,
    TinyFishSearchError,
    sanitize_cached_paper,
)
from . import public_pdf
from .public_race import PublicRace


def public_links(paper):
    doi = (paper.get("doi") or "").casefold()
    if hit := re.fullmatch(r"10\.18653/v1/([a-z]\d\d-\d{4}|\d{4}\.[a-z0-9._-]+)", doi):
        ident = hit[1]
        yield "https://aclanthology.org/" + ident[:1].upper() + ident[1:] + ".pdf"
    if re.fullmatch(r"10\.48550/arxiv\.\d{4}\.\d{4,5}", doi):
        yield "https://arxiv.org/pdf/" + doi.split("arxiv.", 1)[1]
    yield from public_pdf.files(paper, indexed=True)


def open_copy(paper, url, check):
    result = public_pdf.read(url, paper["title"], check, indexed=True)
    if result:
        actual, sections = result
        paper.update(
            sections=sections,
            body_truncated=False,
            fetch_checked=True,
            extractor_version=EXTRACTOR_VERSION,
            read_url=actual,
            transport="open_pdf",
        )


@contextmanager
def attempt(reader, clock):
    previous = getattr(reader, "_shortlist_clock", None)
    reader._shortlist_clock = clock
    try:
        reader.check()
        yield
    finally:
        reader._shortlist_clock = previous


def complete(paper):
    if paper.get("body_truncated") or not paper.get("sections"):
        return False
    sanitize_cached_paper(paper)
    return (
        not paper.get("body_truncated")
        and bool(paper.get("sections"))
        and sum(len(s["text"]) for s in paper["sections"]) >= 1600
    )


def read_one(reader, sources, notify, *, public_only=False):
    """Check distinct candidates in scope until a complete article is available."""
    clock = SearchClock()
    try:
        return _choose(reader, sources, notify, clock, public_only=public_only)
    except HaltAcquisition as exc:
        notify("查找施引论文全文已结束", dict(reason=str(exc)))
        return None


def _first_public(reader, papers, limits, notify, clock):
    """Start another paper only while the first public read is still pending."""

    check = reader.check

    seen = set()

    def jobs():
        for paper in papers:
            urls = []
            for url in public_links(paper):
                if url not in seen and public_pdf.permitted(url, limits):
                    seen.add(url)
                    urls.append(url)
            if urls:
                yield paper, urls

    def fetch(check_file, original, urls):
        for url in urls:
            check_file()
            candidate = dict(original)
            try:
                open_copy(candidate, url, check_file)
            except (ValueError, httpx.HTTPError, OSError):
                continue
            if complete(candidate) and public_pdf.permitted(
                candidate.get("read_url") or url, limits
            ):
                return candidate

    todo = iter(jobs())
    job = next(todo, None)
    with PublicRace() as race:
        while job or race.pending:
            check()
            if job and len(race.pending) < 2:
                paper, urls = job
                source = paper["source"]
                if hasattr(reader, "_public_attempts"):
                    reader._public_attempts.update((source, u) for u in urls)
                notify(
                    "核对公开全文", dict(source=source, site=urlsplit(urls[0]).hostname)
                )
                race.submit(
                    source,
                    lambda poll, p=dict(paper), links=urls: fetch(poll, p, links),
                )
                job = next(todo, None)
            # A quick hit should not issue a second request. Slow links can
            # overlap, and a late worker cannot update the catalogue.
            if hit := race.take(check, timeout=0.08):
                source, candidate = hit
                reader.papers[source].update(candidate)
                reader.pages.pop(source, None)
                return source
    return None


def _file_results(page, title):
    """Use only HTTPS file links returned by this search. Check the PDF title separately."""
    from .browser_bridge import safe_url
    from .fulltext_links import direct_pdf_url
    from .public_repository import normal

    seen = set()
    for item in page.get("candidates") or ():
        if not isinstance(item, dict):
            continue
        try:
            url = safe_url(item.get("url"))
        except ValueError:
            continue
        if url in seen or not direct_pdf_url(url):
            continue
        # Search titles can be filenames. Require the bibliographic title
        # in this hit, then verify it in the PDF rather than trusting the label.
        label = normal(str(item.get("title") or ""))
        snippet = normal(str(item.get("snippet") or ""))
        if normal(title) not in label and normal(title) not in snippet:
            continue
        seen.add(url)
        yield url


def _by_title(reader, paper, notify):
    """Look up one indexed title. Never add search hits to the verified citation set."""
    source = paper["source"]
    title = paper.get("title", "").strip()
    if (
        len(public_pdf.normal(title)) < 12
        or len(title) > 300
        or re.search(r"@|://|[\x00-\x1f]", title)
    ):
        return False
    query = '"' + title.replace('"', " ") + '" filetype:pdf'
    reader.notify("正在按论文题名查找公开全文…")
    reader.on_route(
        dict(
            transport="local_browser",
            purpose="citation_title",
            **reader.binding.describe(),
        )
    )
    page = reader._request("search", query=query)
    files = list(_file_results(page, title))
    notify(
        "按施引论文题名检索",
        dict(source=source, hits=len(page.get("candidates") or []), files=len(files)),
    )
    for url in files:
        reader.check()
        if not public_pdf.permitted(url, reader.read_limits):
            continue
        copy = dict(paper)
        if public_pdf.public_url(url, indexed=True):
            open_copy(copy, url, reader.check)
            if copy.get("transport") == "open_pdf" and complete(copy):
                paper.update(copy)
                reader.pages.pop(source, None)
                return True
        # The regular browser reader checks the title in the downloaded file.
        # Never make a search label or snippet the paper's identity.
        try:
            reader._read_pdf(source, dict(url=url, text="PDF"))
        except (ValueError, ConnectionError, TimeoutError, httpx.HTTPError):
            continue
        if complete(paper):
            return True
    return False


def find_copy(reader, source, notify):
    """One model-selected paper per call. Never reuse a pending DOI as the control tab."""
    paper = reader.papers[source]
    if paper.get("is_retracted") or reader.index_only or reader.read_limits:
        return False
    clock = SearchClock()
    reader.check()
    notify("模型选择施引论文", dict(source=source))
    try:
        with attempt(reader, clock):
            if source not in reader.source_bindings:
                try:
                    binding = reader.routes.public_search(reader.check)
                    reader.binding = binding
                    reader.source_bindings[source] = binding
                    if _by_title(reader, paper, notify):
                        return True
                except (
                    ValueError,
                    ConnectionError,
                    TimeoutError,
                    httpx.HTTPError,
                ) as exc:
                    notify(
                        "施引题名检索未完成",
                        dict(source=source, reason=type(exc).__name__),
                    )
                    reader.check()
            return _choose(reader, [source], notify, clock, skip_public=True) == source
    except HaltAcquisition as exc:
        notify("查找施引论文全文已结束", dict(reason=str(exc)))
        raise


def _choose(reader, sources, notify, clock, *, public_only=False, skip_public=False):
    papers = [
        reader.papers[s] for s in sources if not reader.papers[s].get("is_retracted")
    ]
    papers.sort(key=lambda p: not bool(p.get("pdf_url")))
    limits = getattr(reader, "read_limits", ())

    def within_scope(paper):
        return public_pdf.permitted(
            paper.get("read_url") or paper.get("url", ""), limits
        )

    for paper in papers:
        reader.check()
        if (
            paper.get("source_kind") != "webpage"
            and within_scope(paper)
            and complete(paper)
        ):
            return paper["source"]
    if not skip_public and (
        selected := _first_public(reader, papers, limits, notify, clock)
    ):
        return selected
    if public_only or getattr(reader, "index_only", False):
        return None
    # Use only the existing API reader. Never open a client, approve a challenge,
    # register a new browser or navigate a user's unrelated tab.
    for paper in papers:
        reader.check()
        source = paper["source"]
        notify("核对施引文献正文", dict(source=source))
        was_exposed = source in reader.exposed
        reader.exposed.add(source)
        original = paper["url"]
        try:
            # Reuse the normal navigation/title checks for each alternative.
            for url in dict.fromkeys([original, *paper.get("alternate_urls", [])]):
                if not public_pdf.permitted(url, limits):
                    continue
                try:
                    with attempt(reader, clock):
                        paper["url"] = url
                        paper["fetch_checked"] = False
                        reader._load(source)
                except (
                    ValueError,
                    ConnectionError,
                    TimeoutError,
                    TinyFishSearchError,
                    httpx.HTTPError,
                ) as exc:
                    notify(
                        "施引文献入口未读到正文",
                        dict(
                            source=source,
                            reason=type(exc).__name__,
                            pending="新网页尚未载入" in str(exc),
                            browser_error="showing error page" in str(exc),
                        ),
                    )
                    continue
                if within_scope(paper) and complete(paper):
                    return source
                notify(
                    "施引文献正文未通过核对",
                    dict(
                        source=source,
                        truncated=bool(paper.get("body_truncated")),
                        characters=sum(
                            len(s["text"]) for s in paper.get("sections", ())
                        ),
                        entries=len(paper.get("browser_fulltext_attempts", ())),
                    ),
                )
        finally:
            paper["url"] = original
            if not was_exposed:
                reader.exposed.discard(source)
    return None


def reading_pages(reader, source):
    """Use the normal cursor/receipt ledger; fetching itself never counts as reading."""
    reader.requests += 1
    paper = reader.papers[source]
    paper["fetch_checked"] = True
    _, pages = OnlinePaperReader._load(reader, source)
    return [
        dict(
            source=source,
            page_cursor=reader._cursor(source, i),
            passage=page
            | {"kind": "正文" if i < len(pages) - 1 else "文末正文（无明确结论标题）"},
        )
        for i, page in enumerate(pages)
    ]
