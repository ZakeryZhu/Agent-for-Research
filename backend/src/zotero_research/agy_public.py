"""Public, title-checked open copies for a single AGY reading. No browser or shell."""

import concurrent.futures
import html
import json
import re
import threading
import time
from urllib.parse import quote, urlencode, urlsplit

import httpx

from .browser_pdf import _extract_pdf
from .public_repository import get, normal, repository


def extract(url, paper, check):
    title = paper["title"]
    from .public_pdf import public_url, read

    if public_url(url, indexed=True):
        hit = read(url, title, check, indexed=True)
        if not hit:
            return None
        actual, sections = hit
        return {
            "title": title,
            "url": actual,
            "text": "\n\n".join(s["title"] + "\n" + s["text"] for s in sections),
            "pages": len(sections),
            "doi": paper.get("doi", ""),
            "source": paper.get("source", ""),
        }
    data = get(url, check)
    if not data.startswith(b"%PDF-"):
        return None
    try:
        pages, cut = _extract_pdf(data, title, check, [], True)
    except (ValueError, RuntimeError, IndexError):
        return None
    text = "\n\n".join(p["title"] + "\n" + p["text"] for p in pages)
    if cut or len(text) < 1600 or len(pages) < 2:
        return None
    return {
        "title": title,
        "url": url,
        "text": text,
        "pages": len(pages),
        "doi": paper.get("doi", ""),
        "source": paper.get("source", ""),
    }


def archived(url, paper, check):
    # A stale public author link may now be HTML. Look for an archived PDF
    # of that same open copy, not a paywalled landing page or a guessed URL.
    x = urlsplit(url)
    if x.query or not x.path.lower().endswith(".pdf") or not repository(url):
        return None
    target = x.netloc + x.path
    if not re.fullmatch(r"[-./~_a-zA-Z0-9]+", target):
        return None
    params = urlencode(
        [
            ("url", target),
            ("output", "json"),
            ("filter", "statuscode:200"),
            ("filter", "mimetype:application/pdf"),
            ("limit", "1"),
        ],
        safe="/~:",
    )

    def cdx():
        index = json.loads(
            get("https://web.archive.org/cdx/search/cdx?" + params, check, 32768)
        )
        if not isinstance(index, list) or len(index) < 2:
            return ""
        item = dict(zip(index[0], index[1]))
        if (
            item.get("original") == url
            and item.get("mimetype") == "application/pdf"
            and item.get("statuscode") == "200"
        ):
            return item.get("timestamp", "")
        return ""

    def near_publication():
        y = str(paper.get("year", ""))
        if not re.fullmatch(r"(?:19|20)\d{2}", y):
            return ""
        q = urlencode(dict(url=url, timestamp=y + "0101"))
        data = json.loads(
            get("https://archive.org/wayback/available?" + q, check, 32768)
        )
        item = data.get("archived_snapshots", {}).get("closest") or {}
        if (
            data.get("url") == url
            and item.get("available") is True
            and item.get("status") == "200"
        ):
            return item.get("timestamp", "")
        return ""

    # Independent index and availability lookups. A slow index must not
    # consume the whole turn. Always rebuild the URL from the verified origin.
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=2)
    seen = set()
    try:
        pending = [pool.submit(fn) for fn in (cdx, near_publication)]
        for task in concurrent.futures.as_completed(pending):
            check()
            try:
                stamp = task.result()
                if not re.fullmatch(r"\d{14}", stamp) or stamp in seen:
                    continue
                result = extract(
                    "https://web.archive.org/web/" + stamp + "id_/" + url, paper, check
                )
                seen.add(stamp)
                if result:
                    return result
            except (
                ValueError,
                TypeError,
                KeyError,
                AttributeError,
                httpx.HTTPError,
                OSError,
            ):
                continue
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return None


def indexed_copy(paper, check):
    doi = paper.get("doi", "")
    if not re.fullmatch(r"10\.\d{4,9}/[a-zA-Z0-9_./()-]{2,180}", doi):
        return ""
    api = "https://api.semanticscholar.org/graph/v1/paper/DOI:" + quote(
        doi, safe="./()_-"
    )
    endpoint = api + "?fields=title,openAccessPdf"
    try:
        data = get(endpoint, check, 64000)
    except (httpx.TimeoutException, httpx.NetworkError):
        check()
        data = get(endpoint, check, 64000)
    meta = json.loads(data)
    if not isinstance(meta, dict) or normal(meta.get("title") or "") != normal(
        paper["title"]
    ):
        return ""
    loc = meta.get("openAccessPdf") or {}
    url = html.unescape(loc.get("url", "")) if isinstance(loc, dict) else ""
    return (
        url
        if isinstance(loc, dict) and loc.get("status") != "CLOSED" and repository(url)
        else ""
    )


class PublicCopies:
    """Small, in-memory collection of verified public copies for this profile."""

    def __init__(self):
        self.items = {}
        self.lock = threading.Lock()

    @staticmethod
    def key(paper):
        return (paper.get("source"), paper.get("doi"), normal(paper["title"]))

    def read(self, papers, check, *, limits=()):
        from .public_pdf import permitted

        check()
        now = time.monotonic()
        with self.lock:
            self.items = {k: v for k, v in self.items.items() if now - v[0] < 600}
            for paper in papers:
                item = self.items.get(self.key(paper))
                if (
                    item
                    and not paper.get("is_retracted")
                    and permitted(item[1].get("url", ""), limits)
                ):
                    return dict(item[1]), True
        body = (
            find_one(papers, check, limits=limits)
            if limits
            else find_one(papers, check)
        )
        check()
        if body and body.get("source"):
            with self.lock:
                if len(self.items) >= 4:
                    self.items.pop(next(iter(self.items)))
                self.items[self.key(body)] = (time.monotonic(), dict(body))
        return body, False


def find_one(candidates, check, budget=24, *, limits=()):
    """Race independent candidates in a bounded pool. Return the first verified paper."""
    stop = threading.Event()
    deadline = time.monotonic() + budget

    def tick():
        if stop.is_set() or time.monotonic() >= deadline:
            raise ValueError("end_of_public_lookup")

    def one(paper):
        if paper.get("is_retracted") or len(normal(paper["title"])) < 8:
            return None
        # Do not submit books or an unrelated chapter as a whole article.
        from .shortlist_reading import public_links
        from .public_pdf import permitted

        urls = list(dict.fromkeys([*public_links(paper), paper.get("pdf_url", "")]))
        attempted = set()
        fallback = None
        for i in range(len(urls) + (0 if limits else 1)):
            tick()
            try:
                url = urls[i] if i < len(urls) else indexed_copy(paper, tick)
                if not repository(url) or not permitted(url, limits):
                    continue
                if url in attempted:
                    if i == len(urls):
                        fallback = url
                    continue
                attempted.add(url)
                try:
                    body = extract("https://" + url.split("://", 1)[1], paper, tick)
                except (httpx.HTTPError, ValueError):
                    body = None
                if body:
                    return body
                if i == len(urls):
                    fallback = url
            except (
                ValueError,
                KeyError,
                TypeError,
                httpx.HTTPError,
                OSError,
                RuntimeError,
            ):
                continue
        if fallback:
            tick()
            try:
                return archived(fallback, paper, tick)
            except (ValueError, TypeError, OSError, httpx.HTTPError, RuntimeError):
                pass
        return None

    queue = sorted(candidates, key=lambda p: not bool(p.get("pdf_url")))
    pool = concurrent.futures.ThreadPoolExecutor(
        max_workers=3, thread_name_prefix="agy-oa"
    )
    try:
        check()
        pending = {pool.submit(one, p) for p in queue}
        while pending and time.monotonic() < deadline:
            check()
            ready, pending = concurrent.futures.wait(
                pending, timeout=0.12, return_when=concurrent.futures.FIRST_COMPLETED
            )
            for done in ready:
                try:
                    body = done.result()
                except (ValueError, TypeError, KeyError, RuntimeError):
                    continue
                if body:
                    check()
                    return body
        return None
    finally:
        stop.set()
        pool.shutdown(wait=False, cancel_futures=True)
