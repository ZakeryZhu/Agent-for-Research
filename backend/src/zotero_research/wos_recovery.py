"""Recover an already committed search using only the leased browser tab."""

import re
import time
from urllib.parse import urlsplit

from thesis_research.paper_hunt import HaltAcquisition

_WOS_HOSTS = {"www.webofscience.com", "webofscience.com"}
# WoS Core Collection also uses a search ID followed by a distinct result-set ID.
_SUMMARY = re.compile(r"/wos/[\w-]+/summary/(?:[\w-][\w.-]*/){1,2}[\w.-]+/(\d+)/?")
_WOS_PAGE_CHANGED = {
    "检索页在读取期间发生变化，请重新检索；未混入其他结果",
    "The search page changed while being read. Search again; unrelated results have not been mixed in.",
}
_WOS_PENDING = _WOS_PAGE_CHANGED | {
    "检索结果尚未载入完成或仍显示旧检索；未将页面外壳当作空结果，请稍后重试",
    "Results are still loading or show an earlier search. Try again shortly; this has not been treated as an empty result.",
}


def _wos_record(url):
    record = urlsplit(url)
    return (
        record.scheme == "https"
        and record.netloc in _WOS_HOSTS
        and re.fullmatch(r"/wos/[^/]+/full-record/WOS:[\d]+/?", record.path)
    )


def _same_wos_search(page, query):
    """Use a committed breadcrumb/title, never the editable search box."""
    url = urlsplit(page.get("url") or "")
    shown = " ".join((page.get("query") or "").split()).casefold()
    expected = " ".join(query.split()).casefold()
    return (
        url.scheme == "https"
        and url.netloc in _WOS_HOSTS
        and (matched := _SUMMARY.fullmatch(url.path))
        and matched[1] == "1"
        and page.get("page") in (None, 1)
        and not page.get("status")
        and not page.get("error")
        and expected
        and shown in {expected, expected + " (topic)", expected + " (all fields)"}
    )


_TITLE = re.compile(r"(.+?)\s+[–—-]\s+([\d,]+)\s+[–—-]\s+Web of Science(?:\s.*)?", re.I)


def _count(tab, query):
    match = _TITLE.fullmatch(tab.get("title", "").strip())
    if not match or not _same_wos_search(
        dict(url=tab.get("url"), query=match[1]), query
    ):
        return None
    digits = match[2].replace(",", "")
    return int(digits) if digits else None


def request_page(reader, action, args):
    binding = reader.binding
    # Let the store extension finish collecting WoS records. A title can
    # change long before the rows arrive, including a transient zero count.
    # reader.check still handles cancellation and the overall task deadline.
    if (
        not getattr(reader, "hunt", None)
        or action == "search"
        or (action == "next" and urlsplit(binding.tab["url"]).hostname in _WOS_HOSTS)
    ):
        return binding.request(action, reader.check, **args)
    start = time.monotonic()

    def poll():
        reader.check()
        now = time.monotonic()
        # A stalled link must not consume a whole paper's allowance. The bridge
        # cancels this one outstanding command when its check raises.
        limit = {"open": 16, "snapshot": 5, "next": 20}.get(action)
        if action == "open" and _SUMMARY.fullmatch(urlsplit(args.get("url", "")).path):
            limit = 24
        if getattr(reader, "hunt", None) and limit and now - start >= limit:
            raise HaltAcquisition("link_timeout")

    return binding.request(action, poll, **args)


def _verified(page, query):
    if not _same_wos_search(page, query):
        return False
    return (
        page.get("kind") == "results"
        and not page.get("loading")
        and page.get("candidates")
        and all(_wos_record(row.get("url", "")) for row in page["candidates"])
    )


def late_results(reader, query):
    identity = None
    current = getattr(reader.binding, "current_tab", None)
    for attempt, delay in enumerate((0, 1, 1, 1, 1, 1)):
        reader.check()
        if delay:
            time.sleep(0.5)
            reader.check()
        try:
            page = reader._request("snapshot")
        except ValueError as exc:
            if not attempt and str(exc) in _WOS_PAGE_CHANGED:
                continue
            raise
        if not _same_wos_search(page, query):
            return None
        if identity and page["url"] != identity:
            return None
        identity = page["url"]
        if _verified(page, query):
            return page
        if page.get("candidates") and not page.get("loading"):
            return None
        if page.get("kind") not in {"navigation", "results"}:
            return None
        tab = current() if current else {}
        if (
            tab.get("url") == identity
            and not page.get("loading")
            and not page.get("candidates")
        ):
            if _count(tab, query) == 0:
                return dict(
                    page,
                    kind="results",
                    candidates=[],
                    no_results=True,
                    has_next=False,
                    message="本次检索为 0 条，请改用更短的主题词。",
                )
        if page.get("no_results"):
            return None
    # The store extension can open the same *results* URL in its own background
    # reading tab. Never navigate to an arbitrary URL or repeat the search.
    if current and identity:
        tab = current()
        if tab.get("url") == identity and (_count(tab, query) or 0) > 0:
            reader.notify("正在后台重新读取当前 WoS 结果页。")
            page = reader._request("open", url=identity, expected_body=False)
            if page.get("url") == identity and _verified(page, query):
                return page
    return None
