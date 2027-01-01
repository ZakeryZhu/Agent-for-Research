"""Opt-in paper and public web discovery through the TinyFish Search API."""

import json
import copy
from ipaddress import ip_address
import re
import time
import threading
import unicodedata
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode, unquote, urljoin
from html.parser import HTMLParser
from urllib.request import getproxies, proxy_bypass

import httpx
from httpx import ConnectTimeout
from contextlib import contextmanager
from .online_locator import locate, VERSION as EXTRACTOR_VERSION


SEARCH_URL = "https://api.search.tinyfish.ai"
FETCH_URL = "https://api.fetch.tinyfish.ai"
MAX_QUERY_CHARS = 600
MAX_FETCH_PAPERS = 4
MAX_EXPLICIT_LINKS = 2
MAX_ABSTRACT_CHARS = 1800
MAX_SOURCE_CHARS = 80000
# A delivery page is a batching preference, not a per-task reading allowance.
# Actual delivery is also checked against the caller's remaining input capacity.
PAGE_TOKENS = 1600
CATALOGUE_ABSTRACT_TOKENS = 260
ONLINE_READ_TOOL = "read_online_paper"
ONLINE_SEARCH_TOOL = "search_online_papers"
ONLINE_OPEN_TOOL = "open_online_source"
ONLINE_TOOLS = {
    ONLINE_READ_TOOL,
    ONLINE_SEARCH_TOOL,
    ONLINE_OPEN_TOOL,
    "trace_citations",
    "read_citation_context",
    "assess_citation",
}
_ROUTE_CACHE = {}
_ROUTE_LOCK = threading.Lock()


def _connection_routes(url):
    """Recover a failing local proxy without changing global/network settings.

    HTTPX also inherits the Windows registry proxy, even without proxy env vars.
    Only a loopback proxy gets a direct fallback. Remote/enterprise proxies and
    explicit no-proxy rules retain the normal HTTPX routing behavior.
    """
    target = urlsplit(url)
    proxies = getproxies()
    proxy = proxies.get(target.scheme) or proxies.get("all")
    if not proxy or proxy_bypass(target.hostname):
        return [True], None
    host = urlsplit(proxy if "://" in proxy else "http://" + proxy).hostname
    try:
        local = host == "localhost" or ip_address(host or "").is_loopback
    except ValueError:
        local = False
    if not local:
        return [True], None
    identity = (target.hostname, proxy)
    with _ROUTE_LOCK:
        saved = _ROUTE_CACHE.get(identity)
    preferred = saved[0] if saved and time.monotonic() - saved[1] < 300 else True
    return [preferred, not preferred], identity


_URL = re.compile(r"https?://[^\s<>\]\[，。；、（）“”]+", re.I)
_HEADING_PREFIX = r"^[ \t]*(?:>[ \t]*)?(?:#{1,6}[ \t]*)?(?:[*_]{1,2}|[【〔\[])?[ \t]*"
_HEADING_NUMBER = r"(?:\d+(?:[.．]\d+)*[ \t]+)?"
_ABSTRACT = re.compile(
    _HEADING_PREFIX
    + r"(?:摘\s*要|abstract\b)(?:[*_]{1,2}|[】〕\]])?[ \t]*(?:[:：][ \t]*|(?=\n|$))",
    re.I | re.M,
)
_ABSTRACT_END = re.compile(
    _HEADING_PREFIX
    + r"(?:关\s*键\s*词|key\s*words?\b|中图分类号|文献标识码|doi[ \t]*[:：])",
    re.I | re.M,
)
_BODY = re.compile(
    _HEADING_PREFIX
    + r"(?:"
    + _HEADING_NUMBER
    + r"(?:引\s*言|绪\s*论|前\s*言|introduction)[ \t]*(?=[:：\n]|$)|[一二三四五六七八九十]+[、．]|[1-9]\d?[.．][ \t]*[^\d\s])",
    re.I | re.M,
)
# Match standalone back matter headings. A PDF can wrap a sentence before
# a citation such as "Appendix B." or "References to earlier experiments".
_BODY_END = re.compile(
    _HEADING_PREFIX
    + r"(?:参[ \t]*考[ \t]*文[ \t]*献|references(?: and notes)?|notes(?: and references)?|bibliography|kaynakça|kaynaklar|致[ \t]*谢|"
    r"acknowledg(?:e)?ments?(?:[ \t]+and[ \t]+disclosure[ \t]+of[ \t]+funding)?|"
    r"author information|authors? and affiliations|rights and permissions|copyright information|"
    r"about this (?:article|chapter)|cite this (?:article|chapter)|download citation|"
    r"peer review|conflict of interest|funding(?: statement)?|submission history|access paper|full-text links|"
    r"hakem değerlendirmesi|çıkar çatışması|finansal destek|"
    r"附[ \t]*录(?:[ \t]*[A-Z0-9]+)?|appendix(?:[ \t]+[A-Z0-9]+)?)"
    r"(?:[ \t]*\(\d+\))?(?:[*_]{1,2}|[】〕\]])?[ \t]*[:：]?[ \t]*$|^[ \t]*责任编辑[ \t]*[:：]",
    re.I | re.M,
)
_CONCLUSION = r"(?:结\s*论|结\s*语|总\s*结|conclusions?|concluding remarks|discussion and conclusions?|sonuç)"
_SECTION = re.compile(
    _BODY.pattern
    + "|"
    + _HEADING_PREFIX
    + _HEADING_NUMBER
    + r"(?:方法|研究方法|结果|讨论|methods|results|discussion)(?=[ \t]*[:：\n]|$)|"
    + _HEADING_PREFIX
    + _HEADING_NUMBER
    + _CONCLUSION
    + r"(?:[ \t]*(?:与展望|及展望|与讨论|与启示|与建议|与局限|and (?:discussion|future work|limitations)))?"
    r"(?:[ \t]*(?:\*{1,2}|[】〕\]]))?(?=[ \t]*[:：\n]|$)",
    re.I | re.M,
)
_WORDS = re.compile(r"[a-z0-9]{2,}|[\u3400-\u9fff]+")
_ARTICLE_TITLE = re.compile(
    r"(?m)^\s*(?:#{1,2}[ \t]+([^\n]+)|([“「『][^”」』]{8,220}[”」』](?:[ \t]*综述)?)[ \t]*(?=\n))"
)
_MARKDOWN_SECTION = re.compile(r"^[ \t]*#{2,6}[ \t]+[^\n]+", re.M)
_AFFILIATION = re.compile(
    r"^(?:\d+[.)]?[ \t]+)?(?:department of|faculty of|university of|school of|institute of)\b[^\n]*,",
    re.I,
)
_NON_ARTICLE = re.compile(
    r"^(?:abstract|摘\s*要|key\s*words?|关键词|contents|table of contents|"
    r"access this (?:article|chapter)|access options|buy now|download pdf|"
    r"share this (?:article|chapter)|similar content|related (?:articles|content)|"
    r"about this (?:article|chapter)|author information|authors? and affiliations|"
    r"rights and permissions|copyright information|references(?: and notes)?|"
    r"bibliography|kaynakça|kaynaklar)(?:\s*\(\d+\))?\s*[:：]?$",
    re.I,
)


def _article_section(title, text=""):
    """Reject recognizable publisher widgets/back matter, not unfamiliar topics."""
    heading = title.strip().lstrip("#* ").strip()
    if (
        _NON_ARTICLE.search(heading)
        or _AFFILIATION.search(heading)
        or _BODY_END.fullmatch(heading)
    ):
        return False
    if not text:
        return True
    if _AFFILIATION.search(text.strip()) or re.search(
        r"view author publications|search author on[: ]", text, re.I
    ):
        return False
    return not (
        re.match(r"^\d+[.)]", heading)
        and re.search(
            r"Google Scholar(?:\s+Download references)?(?:\s+Authors)?\s*$", text
        )
    )


def _collapsed_bibliography_start(text):
    """Recover a lost heading boundary only when actual bibliography follows.

    Legacy PDF caches collapsed all line breaks. A bare word such as References
    is insufficient: require an immediately following author/year entry and a
    second author/year entry nearby, both in bibliography punctuation form.
    """
    entry = re.compile(
        r"(?<!\w)([^\W\d_][\w .,;&’\'\-]{0,119})"
        r"\((?:1[5-9]\d{2}|20\d{2})[a-z]?\)\.[ \t]+\S",
        re.UNICODE,
    )
    for heading in re.finditer(
        r"(?<!\S)(?:references|bibliography|kaynakça|kaynaklar|参考文献)"
        r"[ \t]*[:：]?[ \t]+",
        text,
        re.I,
    ):
        tail = text[heading.end() : heading.end() + 1800]
        first = entry.match(tail)
        if not first or not first[1][0].isupper():
            continue
        following = [m for m in entry.finditer(tail, first.end()) if m[1][0].isupper()]
        if following:
            return heading.start()
    return None


def sanitize_cached_paper(paper):
    """Revalidate old cached sections without fetching or rewriting audit records."""
    if paper.get("source_kind") == "webpage":
        return False
    sections = paper.get("sections", [])
    # Physical PDF pages already have trusted boundaries. A References or
    # Appendix heading inside a page must not strip the rest of that page.
    if sections and all(re.fullmatch(r"PDF 第 \d+ 页", s["title"]) for s in sections):
        if any(
            s["title"] != f"PDF 第 {n} 页" or not s["text"].strip()
            for n, s in enumerate(sections, 1)
        ):
            paper["body_truncated"] = True
        return False
    clean = []
    for section in sections:
        # Cached passages have collapsed whitespace, but still retain Markdown
        # markers. Recover only those explicit boundaries; do not guess a cut.
        text = re.sub(r"\s+(?=#{1,6}\s)", "\n", section["text"])
        end = re.search(
            r"^[ \t]*#{1,6}[ \t]*(?:author information|authors? and affiliations|"
            r"editor information|editors? and affiliations|rights and permissions|copyright information|"
            r"about this (?:article|chapter)|cite this (?:article|chapter)|download citation)\b",
            text,
            re.I | re.M,
        )
        end = end or _BODY_END.search(text)
        bibliography = _collapsed_bibliography_start(text)
        stops = ([end.start()] if end else []) + (
            [bibliography] if bibliography is not None else []
        )
        if stops:
            text = text[: min(stops)].rstrip()
        if not _article_section(section["title"], text):
            continue
        if text:
            clean.append(section | {"text": " ".join(text.split())})
    if clean != sections:
        paper["sections"] = clean
        # The legacy automatic last-page read may have been publisher metadata.
        # Historical task receipts remain in SQLite, not asserted as new evidence.
        paper.pop("ending_read", None)
        if not clean:
            paper.pop("body_read", None)
            paper.pop("conclusion_read", None)
        return True
    return False


class TinyFishSearchError(RuntimeError):
    def __init__(self, message, *, code="request_failed", status=None, attempts=1):
        super().__init__(message)
        self.code, self.status, self.attempts = code, status, attempts

    def details(self):
        return {
            "provider": "tinyfish",
            "code": self.code,
            "attempts": self.attempts,
            "http_status": self.status,
        }


def _text(value, limit):
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _link(value):
    if (
        not isinstance(value, str)
        or len(value) > 2000
        or any(c.isspace() or ord(c) < 32 or c in "<>\\" for c in value)
    ):
        return ""
    try:
        url = urlsplit(value)
        if url.scheme in ("http", "https") and url.hostname and url.username is None:
            return value
    except ValueError:
        pass
    return ""


def _public_link(value):
    value = _link(value)
    if not value:
        return ""
    parsed = urlsplit(value)
    try:
        if parsed.port not in (None, 80, 443):
            return ""
    except ValueError:
        return ""
    host = (parsed.hostname or "").rstrip(".").lower()
    try:
        return value if ip_address(host).is_global else ""
    except ValueError:
        if "." not in host or host.endswith((".local", ".localhost", ".internal")):
            return ""
        return (
            value
            if not re.fullmatch(
                r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+))*", host
            )
            else ""
        )


def split_question(question):
    """Separate explicitly pasted public sources from the search terms."""
    urls = []

    def take(match):
        link = _public_link(match[0].rstrip(".,;!?)"))
        if link and link not in urls and len(urls) < MAX_EXPLICIT_LINKS:
            urls.append(link)
        return " "

    return _URL.sub(take, question).strip(), urls


def _retry_wait(seconds, check):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        check()
        time.sleep(min(0.1, max(0, deadline - time.monotonic())))
    check()


@contextmanager
def _response(method, url, key, check, *, max_bytes, timeout, trust_env, **kwargs):
    from .streaming import active_turn

    if active_turn.get() is None:
        with httpx.Client(
            timeout=timeout, follow_redirects=False, trust_env=trust_env
        ) as client:
            with client.stream(
                method, url, headers={"X-API-Key": key}, **kwargs
            ) as response:
                yield response
        return
    from .cancellable_io import run_async

    async def fetch():
        async with httpx.AsyncClient(
            timeout=timeout, follow_redirects=False, trust_env=trust_env
        ) as client:
            async with client.stream(
                method, url, headers={"X-API-Key": key}, **kwargs
            ) as response:
                body = bytearray()
                if response.status_code == 200:
                    async for chunk in response.aiter_bytes(chunk_size=16384):
                        if len(body) + len(chunk) > max_bytes:
                            raise TinyFishSearchError(
                                "TinyFish 响应过大", code="response_too_large"
                            )
                        body.extend(chunk)
                # Detached bytes are bounded. Closing the async context releases
                # the real socket even when stopped before headers/body arrive.
                headers = {
                    k: v
                    for k, v in response.headers.items()
                    if k not in {"content-encoding", "content-length"}
                }
                return httpx.Response(
                    response.status_code, headers=headers, content=bytes(body)
                )

    yield run_async(fetch(), check=check)


def _request_json(method, url, key, check, *, operation, max_bytes, timeout, **kwargs):
    # Transport retries stay inside ONE logical tool call and share a deadline.
    # Never retry rejected credentials, permissions, quota or invalid payloads.
    deadline = time.monotonic() + timeout * 2 + 3
    error = None
    routes, route_identity = _connection_routes(url)
    route_index = 0
    for attempt in range(1, 4):
        check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        retry, delay = False, 0.5 * attempt
        try:
            with _response(
                method,
                url,
                key,
                check,
                max_bytes=max_bytes,
                timeout=min(timeout, remaining),
                trust_env=routes[route_index],
                **kwargs,
            ) as response:
                status = response.status_code
                if status != 200:
                    reason, code = {
                        401: ("API Key 未通过验证", "auth"),
                        402: ("额度不足", "quota"),
                        403: ("访问受限", "permission"),
                        429: ("请求过于频繁", "rate_limit"),
                    }.get(status, ("服务请求失败", "http"))
                    error = TinyFishSearchError(
                        f"TinyFish {operation}：{reason}（HTTP {status}）",
                        code=code,
                        status=status,
                        attempts=attempt,
                    )
                    retry = status in {408, 429, 500, 502, 503, 504}
                    retry_after = response.headers.get("Retry-After")
                    if retry_after:
                        try:
                            delay = max(delay, float(retry_after))
                            retry = retry and delay <= 5
                        except ValueError:
                            # A server-specified date may exceed this task's
                            # retry window; don't retry before that time.
                            retry = False
                else:
                    body = bytearray()
                    for chunk in response.iter_bytes(chunk_size=16384):
                        check()
                        if len(body) + len(chunk) > max_bytes:
                            raise TinyFishSearchError(
                                f"TinyFish {operation}响应过大",
                                code="response_too_large",
                                attempts=attempt,
                            )
                        if time.monotonic() >= deadline:
                            raise TinyFishSearchError(
                                f"TinyFish {operation}响应超时",
                                code="timeout",
                                attempts=attempt,
                            )
                        body.extend(chunk)
                    payload = json.loads(body)
                    if not isinstance(payload, dict) or not isinstance(
                        payload.get("results"), list
                    ):
                        raise TinyFishSearchError(
                            f"TinyFish {operation}结果格式有误",
                            code="response_format",
                            attempts=attempt,
                        )
                    check()
                    if route_identity:
                        with _ROUTE_LOCK:
                            if len(_ROUTE_CACHE) > 8:
                                _ROUTE_CACHE.clear()
                            _ROUTE_CACHE[route_identity] = (
                                routes[route_index],
                                time.monotonic(),
                            )
                    payload["_zra_transport"] = {
                        "route": "system" if routes[route_index] else "direct",
                        "attempts": attempt,
                    }
                    return payload
        except httpx.TimeoutException as exc:
            error = TinyFishSearchError(
                f"TinyFish {operation}连接超时（尚未收到服务响应）"
                if isinstance(exc, ConnectTimeout)
                else f"TinyFish {operation}网络连接或响应超时",
                code="timeout",
                attempts=attempt,
            )
            retry = True
        except httpx.RequestError:
            error = TinyFishSearchError(
                f"TinyFish {operation}网络连接失败（包括 TLS 或连接中断）",
                code="connection",
                attempts=attempt,
            )
            retry = True
        except (UnicodeError, json.JSONDecodeError):
            error = TinyFishSearchError(
                f"TinyFish {operation}返回了无效 JSON",
                code="response_format",
                attempts=attempt,
            )
        if not retry or attempt == 3 or time.monotonic() + delay >= deadline:
            break
        if error.code in {"timeout", "connection"} or error.status in {502, 503, 504}:
            route_index = (route_index + 1) % len(routes)
        _retry_wait(delay, check)
    check()
    if error is None:
        error = TinyFishSearchError(f"TinyFish {operation}网络请求超时", code="timeout")
    if error.attempts > 1:
        error.args = (f"{error}（已自动尝试 {error.attempts} 次）",)
    raise error from None


def test_connection(key):
    """Check both public services with synthetic input, without exposing the key."""
    results = {}
    for name, method, url, args in (
        (
            "search",
            "GET",
            SEARCH_URL,
            {"params": {"query": "rhetoric research", "domain_type": "research_paper"}},
        ),
        (
            "fetch",
            "POST",
            FETCH_URL,
            {"json": {"urls": ["https://www.tinyfish.ai/"], "format": "markdown"}},
        ),
    ):
        started = time.monotonic()
        try:
            value = _request_json(
                method,
                url,
                key,
                lambda: None,
                operation=name.title(),
                max_bytes=2 * 1024 * 1024,
                timeout=10,
                **args,
            )
            result = {"ok": True, **value["_zra_transport"]}
        except TinyFishSearchError as exc:
            result = {
                "ok": False,
                "error": str(exc),
                "code": exc.code,
                "http_status": exc.status,
                "attempts": exc.attempts,
            }
        results[name] = {**result, "seconds": round(time.monotonic() - started, 2)}
    return {"ok": all(row["ok"] for row in results.values()), "services": results}


def search_domains(domains):
    if len(domains) > 5:
        raise ValueError("一次联网检索最多指定 5 个公开域名。")
    result = []
    for domain in domains:
        value = domain.strip().rstrip(".").lower()
        try:
            value = value.encode("idna").decode("ascii")
        except UnicodeError:
            raise ValueError("请提供有效的公开站点域名。") from None
        if not re.fullmatch(
            r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*", value
        ) or not _public_link("https://" + value):
            raise ValueError("请只提供公开站点的域名，如 example.org。")
        result.append(value)
    return sorted(set(result))


def search_papers(key, query, check, domains=(), *, domain_type="research_paper"):
    """Send one search expression and any domain restrictions."""
    query = query.strip()
    if not 0 < len(query) <= MAX_QUERY_CHARS:
        raise TinyFishSearchError(f"请输入 1–{MAX_QUERY_CHARS} 字的联网检索词")
    if domain_type not in ("research_paper", "web"):
        raise ValueError("domain_type 只能为 web 或 research_paper。")
    params = {"query": query, "domain_type": domain_type}
    if domains:
        params["include_domains"] = ",".join(domains)
    payload = _request_json(
        "GET",
        SEARCH_URL,
        key,
        check,
        operation="检索",
        max_bytes=256 * 1024,
        timeout=10,
        params=params,
    )
    papers, urls = [], set()
    for row in payload["results"]:
        if not isinstance(row, dict):
            continue
        title, url = _text(row.get("title"), 240), _public_link(row.get("url"))
        if not title or not url or url in urls:
            continue
        if domains:
            try:
                host = (
                    (urlsplit(url).hostname or "")
                    .rstrip(".")
                    .lower()
                    .encode("idna")
                    .decode("ascii")
                )
            except UnicodeError:
                continue
            if not any(
                host == domain or host.endswith("." + domain) for domain in domains
            ):
                continue
        urls.add(url)
        authors = row.get("authors")
        year = row.get("year")
        papers.append(
            {
                "source": f"〔网{len(papers) + 1}〕",
                "title": title,
                "url": url,
                "source_kind": "webpage" if domain_type == "web" else "paper",
                "authors": [
                    _text(name, 80) for name in authors[:8] if isinstance(name, str)
                ]
                if isinstance(authors, list)
                else [],
                "year": year if type(year) is int and 0 < year <= 9999 else None,
                "venue": _text(row.get("venue"), 120),
                "snippet": _text(row.get("snippet"), 400),
                "doi": _text(row.get("doi"), 200),
                "pdf_url": _public_link(row.get("pdf_url")),
            }
        )
        if len(papers) == 8:
            break
    check()
    return papers


def _identity(value):
    return "".join(
        c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum()
    )


def _canonical_url(value):
    value = _public_link(value)
    if not value:
        return ""
    parsed = urlsplit(value)
    query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in {"fbclid", "gclid"}
    ]
    return urlunsplit(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            parsed.path.rstrip("/"),
            urlencode(query),
            "",
        )
    )


def _doi(paper):
    for value in [paper.get("doi", ""), *_source_urls(paper)]:
        match = re.search(r"10\.\d{4,9}/[^\s?#<>]+", unquote(str(value)), re.I)
        if match:
            return match[0].rstrip(".,;").casefold()
    return ""


def same_paper(left, right):
    """Deduplicate stable identities, without merging merely similar titles."""
    a, b = _doi(left), _doi(right)
    if a and b:
        return a == b
    shared = {_canonical_url(u) for u in _source_urls(left)} & {
        _canonical_url(u) for u in _source_urls(right)
    }
    if left.get("source_kind") == "webpage" or right.get("source_kind") == "webpage":
        # Do not reuse a paper-only extraction when the same URL is requested as
        # a webpage: that older extraction may have discarded its definition.
        return bool(shared) and left.get("source_kind") == right.get("source_kind")
    if shared and not (
        any(".pdf" in urlsplit(u).path.lower() for u in shared)
        and _identity(left.get("title", "")) != _identity(right.get("title", ""))
    ):
        return True  # Different articles in the same issue PDF are different papers.
    title = _identity(left.get("title", ""))
    if not title or title != _identity(right.get("title", "")):
        return False
    if left.get("year") and right.get("year") and left["year"] != right["year"]:
        return False
    la = {_identity(a) for a in left.get("authors", [])}
    ra = {_identity(a) for a in right.get("authors", [])}
    return not la or not ra or bool(la & ra)


def _merge_location(existing, candidate):
    """Keep the original source ID and text while retaining another public copy."""
    urls = list(dict.fromkeys([*_source_urls(existing), *_source_urls(candidate)]))
    new = [u for u in urls if u not in _source_urls(existing)]
    existing["alternate_urls"] = [
        u for u in urls if u not in (existing.get("url"), existing.get("pdf_url"))
    ]
    for field in ("doi", "authors", "year", "venue", "pdf_url"):
        if not existing.get(field) and candidate.get(field):
            existing[field] = candidate[field]
    if new and not existing.get("sections"):
        existing["fetch_checked"] = False
    return bool(new)


def _excerpt(value, limit):
    normalized = " ".join(value.split())
    return normalized[:limit], len(normalized) > limit


def _section_title(text):
    lines = text.strip().splitlines()
    title = lines[0].lstrip("#* ").strip()
    # PDF extraction can wrap a short numbered Chinese heading across lines.
    if re.fullmatch(r"[一二三四五六七八九十]+、.{0,3}", title) and len(lines) > 1:
        continuation = lines[1].strip()
        if 2 <= len(continuation) <= 24 and not re.search(r"[。！？：]", continuation):
            title += continuation
            if (
                title.count("“") > title.count("”")
                and len(lines) > 2
                and "”" in lines[2]
            ):
                title += lines[2].strip()
    return title[:95]


def _read_web_record(record):
    """Keep a fetched webpage's lead and headings, without inventing an abstract.

    Fetch supplies extracted Markdown. Its original paragraphs are evidence only
    after read/accept; search snippets and navigation previews never enter here.
    Unlike paper extraction, a webpage need not have an academic title/abstract
    or a conclusion. In particular, an encyclopedia's definition precedes its
    first subsection and must not be dropped.
    """
    text = record.get("text")
    if not isinstance(text, str) or not text.strip():
        return {}
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    # A main heading separates any preceding site navigation from the page.
    main = re.search(r"(?m)^#[ \t]+[^\n]+", text)
    start = main.start() if main else 0
    end = min(len(text), start + MAX_SOURCE_CHARS)
    headings = list(re.finditer(r"(?m)^#{1,6}[ \t]+[^\n]+", text[start:end]))
    starts = sorted({start, *(start + match.start() for match in headings)})
    sections = []
    for a, b in zip(starts, [*starts[1:], end]):
        passage = text[a:b].strip()
        # Empty headings are navigation structure, not delivered evidence.
        body = re.sub(r"^#{1,6}[ \t]+[^\n]*(?:\n|$)", "", passage).strip()
        if body:
            heading = (
                _section_title(passage)
                if passage.startswith("#")
                else "网页正文（原文未标章节）"
            )
            sections.append({"title": heading, "text": passage})
    return (
        {
            "sections": sections,
            "body_truncated": end < len(text),
            "body_structure": "webpage",
        }
        if sections
        else {}
    )


def _locate_reading(paper, record, choice=0):
    if paper.get("source_kind") == "webpage":
        text = record.get("text", "")
        located = {
            "status": "located",
            "text": text,
            "start": 0,
            "end": len(text),
            "method": "fetched_webpage",
        }
        return located, _read_web_record(record)
    located = locate(paper, record, choice=choice)
    reading = (
        _read_record(record | {"text": located["text"]})
        if located["status"] == "located"
        else {}
    )
    return located, reading


def _read_record(record):
    """Extract labeled original passages. Do not infer an abstract from a snippet."""
    text = record.get("text")
    if not isinstance(text, str) or not text.strip():
        return {}
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    abstract = _ABSTRACT.search(text, 0, min(len(text), 3500))
    keywords = (
        _ABSTRACT_END.search(
            text, abstract.end(), min(len(text), abstract.end() + 3200)
        )
        if abstract
        else None
    )
    body_start = keywords.end() if keywords else abstract.end() if abstract else 0
    ending = _BODY_END.search(text, body_start)
    source_end = ending.start() if ending else len(text)
    # Publisher references and author affiliations are not article sections.
    # Looking for a numbered heading before recognizing that boundary caused
    # numbered references/affiliations to masquerade as full text.
    headings = sorted(
        {
            m.start(): m
            for pattern in (_SECTION, _MARKDOWN_SECTION)
            for m in pattern.finditer(text, body_start, source_end)
            if _article_section(
                _section_title(
                    text[
                        m.start() : text.find("\n", m.start())
                        if "\n" in text[m.start() :]
                        else source_end
                    ]
                )
            )
        }.values(),
        key=lambda m: m.start(),
    )
    body = next((m for m in headings if m.start() < 8000), None)
    result = {}
    if abstract:
        stops = [match.start() for match in (keywords, body) if match]
        # An abstract-only landing page may have no keywords or subsequent heading.
        tail = text[abstract.end() :].strip()
        first, separator, _ = tail.partition("\n\n")
        abstract_text = text[abstract.end() : min(stops)] if stops else first
        if ending:
            abstract_text = abstract_text[: max(0, ending.start() - abstract.end())]
        excerpt, cut = _excerpt(abstract_text, MAX_ABSTRACT_CHARS)
        if len(excerpt) >= 20:
            result["abstract"] = excerpt
            result["abstract_truncated"] = cut or bool(not stops and separator)
    if body:
        body_end = min(source_end, body.start() + MAX_SOURCE_CHARS)
        headings = [m for m in headings if body.start() <= m.start() < body_end]
        sections = []
        for heading, stop in zip(
            headings, [*(h.start() for h in headings[1:]), body_end]
        ):
            section_text = text[heading.start() : stop]
            passage = " ".join(section_text.split())
            if passage:
                sections.append(
                    {"title": _section_title(section_text), "text": passage}
                )
        if sum(len(section["text"]) for section in sections) >= 100:
            result["sections"] = sections
            result["body_truncated"] = body_end < source_end
    elif source_end > body_start:
        # Some article/PDF bodies have no recognized headings. Preserve long,
        # continuous prose as explicitly unsectioned text, without inventing
        # section names or treating an abstract/search snippet as the body.
        start = body_start
        if abstract:
            tail_start = abstract.end()
            boundary = re.search(r"\n[ \t]*\n", text[tail_start:].lstrip())
            stripped = len(text[tail_start:]) - len(text[tail_start:].lstrip())
            start = tail_start + stripped + boundary.end() if boundary else source_end
            if keywords:
                line_end = text.find("\n", keywords.end())
                start = line_end + 1 if line_end >= 0 else source_end
        blocks = list(
            re.finditer(r"\S[\s\S]*?(?=\n[ \t]*\n|\Z)", text[start:source_end])
        )
        prose = [
            m
            for m in blocks
            if len(m[0]) >= 200
            and len(re.findall(r"[.!?](?:\s|$)|[。！？]", m[0])) >= 2
            and not re.match(r"[#*>\d]", m[0])
            and len(_URL.findall(m[0])) < 3
            and not re.search(
                r"purchase access|access through your institution|sign in to access|all rights reserved",
                m[0],
                re.I,
            )
        ]
        if len(prose) >= 2 and sum(len(m[0]) for m in prose) >= 800:
            first = start + prose[0].start()
            last = min(start + prose[-1].end(), first + MAX_SOURCE_CHARS)
            result["sections"] = [
                {
                    "title": "正文段落（原文未标章节）",
                    "text": " ".join(text[first:last].split()),
                }
            ]
            result["body_truncated"] = last < start + prose[-1].end()
            result["body_structure"] = "unsectioned_prose"
    return result


def _source_urls(paper):
    return list(
        dict.fromkeys(
            url
            for value in [
                paper.get("pdf_url"),
                paper.get("url"),
                *paper.get("alternate_urls", []),
            ]
            if (url := _public_link(value))
        )
    )


def _record_title(record):
    if title := _text(record.get("title"), 240):
        return title
    prefix = _ABSTRACT.split(record["text"][:1200], maxsplit=1)[0]
    if match := _ARTICLE_TITLE.search(prefix):
        title = match[1] or match[2]
        title = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", title)
        return _text(title, 240)
    return "用户提供的在线文献"


def _read_for_paper(paper, records, explicit_urls):
    title = _identity(paper["title"])
    if not title:
        return None
    candidates = []
    for url in dict.fromkeys(_source_urls(paper) + explicit_urls):
        record = records.get(url)
        if record is None:
            continue
        located, reading = _locate_reading(paper, record)
        if located["status"] != "located":
            continue
        if reading:
            candidates.append(
                reading
                | {
                    "read_url": record["final_url"],
                    "requested_url": url,
                    "article_location": {
                        k: located[k] for k in ("start", "end", "method")
                    },
                }
            )
    return max(
        candidates,
        key=lambda item: (
            bool(item.get("abstract")) + bool(item.get("sections")),
            bool(item.get("sections")),
        ),
        default=None,
    )


def _fetch_diagnostics(paper, records, rows):
    diagnostics = []
    for url in _source_urls(paper):
        record, row = records.get(url), rows.get(url, {})
        item = {"url": url, "text_chars": len(record.get("text", "")) if record else 0}
        status = row.get("status_code")
        if isinstance(status, int):
            item["http_status"] = status
        if not record or not record.get("text", "").strip():
            item["reason"] = "no_text_returned"
        else:
            located, reading = _locate_reading(paper, record)
            item["reason"] = (
                "article_body"
                if reading.get("sections")
                else "original_abstract_only"
                if reading.get("abstract")
                else "no_article_text_recognized"
                if located["status"] == "located"
                else located["status"]
            )
            if located.get("candidates") and located["status"] != "located":
                item["locations"] = located["candidates"]
        diagnostics.append(item)
    return diagnostics


def source_links(record):
    """Only links actually present in fetched markup/metadata; resolve relative URLs."""
    base = record.get("final_url") or record.get("url", "")
    found = []

    class Links(HTMLParser):
        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == "a" and attrs.get("href"):
                found.append((attrs.get("title", ""), attrs["href"]))
            elif (
                tag == "meta"
                and (attrs.get("name") or "").lower() == "citation_pdf_url"
            ):
                found.append(("PDF", attrs.get("content", "")))

    text = record.get("text", "")
    parser = Links(convert_charrefs=True)
    try:
        parser.feed(text)
    except ValueError:
        pass
    for match in re.finditer(
        r'\[([^\]\n]{0,240})\]\(\s*(<[^>]+>|[^\s)]+)(?:\s+["\'][^\n]*?["\'])?\s*\)',
        text,
    ):
        found.append((match[1], match[2].strip("<>")))
    refs = dict(re.findall(r"(?m)^\s*\[([^\]]+)\]:\s*(\S+)", text))
    for label, ref in re.findall(r"\[([^\]\n]+)\]\[([^\]\n]*)\]", text):
        if refs.get(ref or label):
            found.append((label, refs[ref or label]))
    found.extend(("", value.rstrip(").,;")) for value in _URL.findall(text))
    for item in (
        record.get("links", []) if isinstance(record.get("links"), list) else []
    ):
        if isinstance(item, str):
            found.append(("", item))
        elif isinstance(item, dict):
            found.append(
                (
                    item.get("text") or item.get("title", ""),
                    item.get("url") or item.get("href", ""),
                )
            )
    result, seen = [], set()
    for label, value in found:
        if not isinstance(value, str) or not value or value.startswith("#"):
            continue
        url = _public_link(urljoin(base, value))
        if not url or url in seen or _canonical_url(url) == _canonical_url(base):
            continue
        seen.add(url)
        result.append(
            {
                "label": _text(str(label), 160)
                or urlsplit(url).path.rsplit("/", 1)[-1]
                or urlsplit(url).hostname,
                "url": url,
            }
        )
    return sorted(
        result,
        key=lambda item: (
            not bool(
                re.search(
                    r"pdf|download|full.?text|全文|下载",
                    item["label"] + " " + item["url"],
                    re.I,
                )
            )
        ),
    )


def fetch_records(key, urls, check, cache=None):
    cache = cache if cache is not None else {}
    pending = {}
    for url in urls:
        if _canonical_url(url) not in cache:
            pending.setdefault(_canonical_url(url), url)
    missing = list(pending.values())
    if missing:
        payload = _request_json(
            "POST",
            FETCH_URL,
            key,
            check,
            operation="读取",
            max_bytes=2 * 1024 * 1024,
            timeout=18,
            json={"urls": missing, "format": "markdown", "links": True},
        )
        rows = {}
        for row in payload["results"]:
            if not isinstance(row, dict) or row.get("url") not in missing:
                continue
            final_url = _public_link(row.get("final_url") or row["url"])
            if not final_url:
                continue
            clean = {
                k: row[k]
                for k in ("url", "title", "text", "status_code", "links")
                if k in row
            }
            clean["final_url"] = final_url
            rows[row["url"]] = clean
            if (
                isinstance(clean.get("text"), str)
                and clean["text"].strip()
                and int(clean.get("status_code") or 200) < 400
            ):
                cache[_canonical_url(row["url"])] = clean
    else:
        rows = {}
    resolved = {url: cache.get(_canonical_url(url), rows.get(url, {})) for url in urls}
    records = {
        url: row
        for url, row in resolved.items()
        if isinstance(row.get("text"), str) and int(row.get("status_code") or 200) < 400
    }
    return records, resolved, len(missing)


def fetch_papers(key, papers, explicit_urls, check, *, cache=None):
    """Fetch top search results and explicitly supplied links in a bounded batch."""
    selected = papers[:MAX_FETCH_PAPERS]
    urls = list(
        dict.fromkeys(
            explicit_urls + [url for paper in selected for url in _source_urls(paper)]
        )
    )
    if not urls:
        return papers, 0
    records, rows, fetched_count = fetch_records(key, urls, check, cache)

    used_urls = set()
    enriched = []
    for paper in papers:
        check()
        if paper in selected:
            reading = _read_for_paper(paper, records, explicit_urls) or {}
            if reading:
                used_urls.add(reading.pop("requested_url"))
            paper = (
                paper
                | reading
                | {
                    "fetch_checked": True,
                    "extractor_version": EXTRACTOR_VERSION,
                    "source_links": list(
                        {
                            link["url"]: link
                            for url in _source_urls(paper)
                            for link in source_links(records.get(url, {}))
                        }.values()
                    ),
                    "fetch_diagnostics": _fetch_diagnostics(paper, records, rows),
                }
            )
        enriched.append(paper)

    known_urls = {url for paper in papers for url in _source_urls(paper)}
    for url in explicit_urls:
        if url in used_urls or url in known_urls or url not in records:
            continue
        record = records[url]
        if reading := _read_record(record):
            enriched.append(
                {
                    "source": f"〔网{len(enriched) + 1}〕",
                    "title": _record_title(record),
                    "url": url,
                    "authors": [],
                    "year": None,
                    "venue": "",
                    "snippet": "",
                    "pdf_url": "",
                    "read_url": record["final_url"],
                    "fetch_checked": True,
                    **reading,
                }
            )
    return enriched, fetched_count


def reading_label(paper):
    parts = []
    if paper.get("abstract_read"):
        parts.append("原始摘要节选" if paper.get("abstract_truncated") else "原始摘要")
    if paper.get("conclusion_read"):
        parts.append("结论片段")
    if paper.get("ending_read"):
        parts.append("文末正文片段（无明确结论标题）")
    if paper.get("body_read"):
        parts.append(
            "其他正文片段"
            if len(parts) > int(bool(paper.get("abstract_read")))
            else "正文片段"
        )
    if parts:
        return "已读" + "、".join(parts)
    return "仅检索片段" if paper.get("snippet") else "仅题录"


def _terms(text):
    terms = set()
    for word in _WORDS.findall(unicodedata.normalize("NFKC", text).lower()):
        if word.isascii() or len(word) < 2:
            terms.add(word)
        else:
            terms.update(word[i : i + 2] for i in range(len(word) - 1))
    return terms


def _conclusion_heading(title):
    title = unicodedata.normalize("NFKC", title).strip(" #*【〔[［")
    title = re.sub(
        r"^(?:\d+(?:\.\d+)*[.、)]?|[一二三四五六七八九十]+[、.]|\([一二三四五六七八九十]+\))\s*",
        "",
        title,
    )
    return bool(re.match(_CONCLUSION + r"(?=$|[\s:：与及兼和【(\]])", title, re.I))


class OnlinePaperReader:
    """Keep fetched text in this turn and deliver only requested pages."""

    def __init__(self, key, papers, check, tokenizer):
        self.openalex_enabled = False
        self.openalex_key: str | None = None
        self.citation_plan: dict | None = None
        self.key = key
        self.papers = {paper["source"]: paper for paper in papers}
        self.startup_sources = set(self.papers)
        self.check = check
        self.tokenizer = tokenizer
        self.pages = {}
        self.issued = {}
        self.delivered = set()
        self.tokens_read = 0
        self.requests = 0
        self.catalogue_abstracts = set()
        self.searches = {}
        self.search_errors = []
        self.exposed = set()
        self.baseline_sources = set()
        self.task_exposed = set()
        self.task_reads = {}
        self.last_coverage_notice = None
        self.fetch_cache = {}
        self.saved_fetches = set()
        self.allowed_urls = set()
        self.open_requests = 0

    def _read_receipt(self, source, kind):
        self.task_exposed.add(source)
        self.task_reads.setdefault(source, set()).add(kind)

    def coverage(self):
        """Report delivered evidence, never count a fetch as a model reading."""
        read = self.task_reads
        original = {source for source, kinds in read.items() if kinds}
        body = {
            source
            for source, kinds in read.items()
            if kinds & {"conclusion", "ending", "body"}
        }
        return {
            "search_requests": len(self.searches),
            "read_requests": self.requests,
            "open_requests": self.open_requests,
            "candidates_delivered": len(self.task_exposed),
            "new_candidates": len(self.task_exposed - self.baseline_sources),
            "original_abstracts_read": sum(
                "abstract" in kinds for kinds in read.values()
            ),
            "conclusions_read": sum("conclusion" in kinds for kinds in read.values()),
            "body_papers_read": len(body),
            "new_papers_read": len(original - self.baseline_sources),
            "snippet_or_metadata_only": len(self.task_exposed - original),
            "body_tokens_delivered": self.tokens_read,
        }

    def coverage_notice(self, *, require_online=False, pending=(), remember=True):
        """An append-only advisory; no quota, blocking gate or extra model call."""
        if not require_online:
            return ""
        if pending or (
            not remember and (self.startup_sources & self.exposed) - self.task_exposed
        ):
            # Project only already-fitted ToolMessages that this request will
            # actually include. A failed request must not commit read receipts
            # or consume the notice signature; accept() still confirms delivery.
            preview = copy.copy(self)
            preview.papers = {key: dict(paper) for key, paper in self.papers.items()}
            preview.exposed = set(self.exposed)
            preview.task_exposed = set(self.task_exposed)
            preview.task_reads = {
                key: set(kinds) for key, kinds in self.task_reads.items()
            }
            preview.delivered = set(self.delivered)
            preview.accept_catalogue()
            for name, payload in pending:
                if name in {ONLINE_SEARCH_TOOL, ONLINE_OPEN_TOOL, "trace_citations"}:
                    preview.accept_search(payload)
                elif name in {ONLINE_READ_TOOL, "read_citation_context"}:
                    for part in payload.get("full_reading", [payload]):
                        preview.accept(part)
            return preview.coverage_notice(require_online=True, remember=False)
        state = self.coverage()
        signature = json.dumps(state, sort_keys=True)
        if signature == self.last_coverage_notice:
            return ""
        if remember:
            self.last_coverage_notice = signature
        text = (
            f"在线材料进度（本任务当前输入可见，含本批工具结果）：候选 {state['candidates_delivered']} 篇，"
            f"新增候选 {state['new_candidates']} 篇；原始摘要 {state['original_abstracts_read']} 篇，"
            f"结论或正文 {state['body_papers_read']} 篇，其中结论 {state['conclusions_read']} 篇。"
        )
        if not self.task_exposed:
            return text + " 用户要求补充联网材料；请按当前研究缺口选择检索方向。"
        if not self.task_reads:
            return (
                text
                + " 目前只有题录或检索片段，尚未交付原始摘要或正文；请按问题选择论文核查，不能将候选数量当成已读数量。"
            )
        if not state["body_papers_read"]:
            return (
                text
                + " 尚未读取在线正文；涉及具体论证、引语或细节时，请按缺口选读结论或相关章节。摘要已足以支持的内容可直接使用。"
            )
        return text

    def _tokens(self, text):
        return self.tokenizer.encode(text, disallowed_special=())

    def _take(self, text, budget):
        tokens = self._tokens(text)
        if len(tokens) <= budget:
            return text
        # Decode at a Unicode character boundary so subsequent pages preserve the text.
        prefix = self.tokenizer.decode_bytes(tokens[:budget]).decode(
            "utf-8", errors="ignore"
        )
        while len(self._tokens(prefix)) > budget:
            prefix = prefix[:-1]
        return prefix

    def _catalogue_entries(self, papers):
        entries = []
        for paper in papers:
            item = {
                k: paper[k]
                for k in ("source", "title", "authors", "year", "venue", "source_kind")
                if paper.get(k)
            }
            item["url"] = paper.get("url", "")
            if paper.get("pdf_url"):
                item["pdf_url"] = paper["pdf_url"]
            if paper.get("abstract"):
                excerpt = self._take(paper["abstract"], CATALOGUE_ABSTRACT_TOKENS)
                paper["abstract_truncated"] = (
                    paper.get("abstract_truncated") or excerpt != paper["abstract"]
                )
                item["abstract"] = excerpt
            elif paper.get("snippet"):
                item["snippet"] = paper["snippet"]
            item["reading"] = (
                ("原始摘要节选" if paper.get("abstract_truncated") else "原始摘要")
                if "abstract" in item
                else reading_label(paper)
            )
            if paper.get("fetch_checked"):
                item["body_available"] = bool(paper.get("sections"))
                if paper.get("body_truncated"):
                    item["body_truncated"] = True
            entries.append(item)
        return entries

    def catalogue(self):
        entries = self._catalogue_entries(
            p for k, p in self.papers.items() if k in self.startup_sources
        )
        self.exposed.update(entry["source"] for entry in entries)
        self.catalogue_abstracts = {
            entry["source"] for entry in entries if entry.get("abstract")
        }
        if not entries:
            return ""
        return "\n\n本轮用户指定的在线文献目录（外部资料）：\n" + json.dumps(
            entries, ensure_ascii=False
        )

    def accept_catalogue(self):
        self.task_exposed.update(self.startup_sources & self.exposed)
        for source in self.catalogue_abstracts:
            self.papers[source]["abstract_read"] = True
            self._read_receipt(source, "abstract")

    def search(self, query, domains=(), *, domain_type="research_paper"):
        self.check()
        if not 0 < len(query.strip()) <= MAX_QUERY_CHARS:
            raise ValueError(f"请输入 1–{MAX_QUERY_CHARS} 字的联网检索词。")
        domains = search_domains(domains)
        normalized = " ".join(unicodedata.normalize("NFKC", query).casefold().split())
        if domain_type not in ("research_paper", "web"):
            raise ValueError("domain_type 只能为 web 或 research_paper。")
        # Retain the persisted two-part cache format used by older tasks and by
        # browser-page keys. A web query must not reuse a paper-only empty result.
        key = (
            normalized,
            (*domains, "search-type:web") if domain_type == "web" else tuple(domains),
        )
        if key in self.searches:
            pending = [
                self.papers[source]
                for source in self.searches[key]
                if source not in self.exposed
            ]
            return {
                "candidates": self._catalogue_entries(pending),
                "status": "这组检索词已使用，优先复用本轮候选。",
            }
        self.searches[key] = []
        try:
            candidates = search_papers(
                self.key, query, self.check, domains, domain_type=domain_type
            )
        except TinyFishSearchError as exc:
            self.search_errors.append(str(exc))
            # A failed request is not a successful empty search. Keep its cause
            # machine-readable for another authorized transport and allow retry.
            self.searches.pop(key, None)
            return {
                "candidates": [],
                "status": str(exc),
                "search_error": exc.details(),
            }
        new = []
        matched = []
        updated = []
        for paper in candidates:
            existing = next(
                (p for p in [*self.papers.values(), *new] if same_paper(p, paper)), None
            )
            if existing:
                if (
                    _merge_location(existing, paper)
                    and existing["source"] in self.exposed
                ):
                    updated.append(
                        {
                            "source": existing["source"],
                            "status": "找到另一公开来源；若先前未取得正文，可再次按来源编号读取。",
                        }
                    )
                # An alternative public copy is discoverable under the original ID.
                # Do not return already exposed abstract/body text again.
                if (
                    existing["source"] not in self.exposed
                    and existing not in new
                    and existing not in matched
                ):
                    matched.append(existing)
                continue
            new.append(paper | {"source": f"〔网{len(self.papers) + len(new) + 1}〕"})
        status = ""
        fetch_error = None
        if new:
            try:
                new, _ = self._fetch_papers(new)
            except TinyFishSearchError as exc:
                status = "原文暂不可用，仍可查看检索结果：" + str(exc)
                self.search_errors.append(str(exc))
                fetch_error = exc.details()
            self.papers.update((paper["source"], paper) for paper in new)
        self.searches[key] = [paper["source"] for paper in [*new, *matched]]
        result = {
            "candidates": self._catalogue_entries([*new, *matched]),
            "domain_type": domain_type,
            "status": status
            or (
                (
                    "已返回网页；按来源编号读取原文，检索片段不代表已读正文。"
                    if domain_type == "web"
                    else "已返回新候选；选中后可按需读取摘要、结论与相关章节"
                )
                if new
                else "未找到新的在线来源，可调整主题、关键词或公开站点继续补查"
            ),
        }
        if updated:
            result["updated_sources"] = list(
                {item["source"]: item for item in updated}.values()
            )
        if fetch_error:
            result["fetch_error"] = fetch_error
        return result

    def _fetch_papers(self, papers):
        return fetch_papers(self.key, papers, [], self.check, cache=self.fetch_cache)

    def fit_search(self, result, remaining_input):
        if len(self._tokens(json.dumps(result, ensure_ascii=False))) <= remaining_input:
            return result
        # Under pressure, preserve candidate IDs and titles before their excerpts.
        brief = [
            {k: item[k] for k in ("source", "title") if k in item}
            for item in result.get("candidates", [])
        ]
        while (
            brief
            and len(self._tokens(json.dumps(brief, ensure_ascii=False)))
            > remaining_input - 80
        ):
            brief.pop()
        return {
            "candidates": brief,
            "status": "当前输入空间有限。可按来源编号读摘要和结论。",
        }

    def accept_search(self, result):
        for item in result.get("candidates", []):
            if item["source"] in self.papers:
                self.exposed.add(item["source"])
                self.task_exposed.add(item["source"])
                if item.get("abstract"):
                    self.papers[item["source"]]["abstract_read"] = True
                    self._read_receipt(item["source"], "abstract")

    def known_urls(self):
        """The same provenance allowlist for public and browser transports."""
        known = set(self.allowed_urls)
        for paper in self.papers.values():
            known.update(_source_urls(paper))
            known.update(link["url"] for link in paper.get("source_links", []))
        for record in self.fetch_cache.values():
            known.update(link["url"] for link in source_links(record))
            known.add(record.get("final_url", ""))
        return known

    def open_source(self, url, source="", location=0, link_page=1):
        """Follow observed source links; locating/fetching is not a body-read receipt."""
        self.check()
        url = _public_link(url)
        known = self.known_urls()
        if not url or _canonical_url(url) not in {
            _canonical_url(value) for value in known
        }:
            raise ValueError(
                "请打开用户提供、搜索结果或已打开页面中实际出现的公开网址。"
            )
        if source and source not in self.exposed:
            raise ValueError("source 请使用已经提供的〔网N〕编号。")
        if link_page < 1 or location < 0:
            raise ValueError("link_page 从 1 开始，location 使用返回的候选位置编号。")
        self.open_requests += 1
        try:
            records, rows, fetched = fetch_records(
                self.key, [url], self.check, self.fetch_cache
            )
        except TinyFishSearchError as exc:
            return {
                "candidates": [],
                "url": url,
                "availability": exc.code,
                "fetch_error": exc.details(),
                "status": str(exc),
                "next_action": "可打开其他已知来源；相同网址网络失败不代表论文不存在。",
            }
        record = records.get(url)
        if not record:
            return {
                "candidates": [],
                "url": url,
                "availability": "no_text_returned",
                "http_status": rows.get(url, {}).get("status_code"),
                "status": "此入口未返回可提取文字，可选择其他公开版本。",
            }
        links = source_links(record)
        result = {
            "url": url,
            "final_url": record["final_url"],
            "page_title": _record_title(record),
            "cached": not fetched,
            "links": links[(link_page - 1) * 12 : link_page * 12],
            "link_count": len(links),
            "next_link_page": link_page + 1 if len(links) > link_page * 12 else None,
            "candidates": [],
        }
        paper = self.papers.get(source)
        if paper is None:
            paper = next(
                (p for p in self.papers.values() if url in _source_urls(p)), None
            )
        target = paper or {
            "title": _record_title(record),
            "authors": [],
            "url": url,
            "source_kind": "webpage",
        }
        located, reading = _locate_reading(target, record, choice=location)
        if reading and (
            paper
            or target.get("source_kind") == "webpage"
            or (reading.get("abstract") and target["title"] != "用户提供的在线文献")
        ):
            if paper is None:
                source = f"〔网{len(self.papers) + 1}〕"
                paper = target | {
                    "source": source,
                    "year": None,
                    "venue": "",
                    "pdf_url": "",
                    "snippet": "",
                }
                self.papers[source] = paper
            source = paper["source"]
            if reading.get("sections") and reading["sections"] != paper.get("sections"):
                self.pages.pop(source, None)
                self.issued = {
                    key: value
                    for key, value in self.issued.items()
                    if value[0] != source
                }
                self.delivered = {key for key in self.delivered if key[0] != source}
            # An abstract-only alternate must not discard a previously obtained body.
            paper.update(reading)
            paper.update(
                {
                    "fetch_checked": True,
                    "extractor_version": EXTRACTOR_VERSION,
                    "read_url": record["final_url"],
                    "article_location": {
                        k: located[k] for k in ("start", "end", "method")
                    },
                }
            )
            paper["alternate_urls"] = list(
                dict.fromkeys([*paper.get("alternate_urls", []), url])
            )
            result["candidates"] = self._catalogue_entries([paper])
            result["availability"] = (
                (
                    "webpage_body"
                    if paper.get("source_kind") == "webpage"
                    else "article_body"
                )
                if reading.get("sections")
                else "original_abstract_only"
            )
            result["status"] = (
                "已取得原文；正文尚未交付。按来源编号读取或查看章节目录。"
            )
        else:
            result["availability"] = (
                located["status"]
                if located["status"] != "located"
                else "no_article_text_recognized"
            )
            result["locations"] = (
                located.get("candidates", [])
                if located["status"] == "article_location_ambiguous"
                else []
            )
            # Landing-page material is explicitly a navigation preview, not original evidence.
            result["page_preview"] = self._take(
                " ".join(record["text"][:4500].split()), 450
            )
            result["status"] = (
                "目标文章有多个可能位置，请核对 locations 后用同一网址及 location 编号选择。"
                if result["locations"]
                else "已打开页面，尚未取得可核验的目标文章。可沿 links 打开全文或机构库入口；页面预览不能作为论文结论。"
            )
        if paper is not None:
            paper["source_links"] = list(
                {
                    link["url"]: link
                    for link in [*paper.get("source_links", []), *links]
                }.values()
            )
        return result

    def fit_open(self, result, remaining_input):
        result = copy.deepcopy(result)
        size = lambda: len(self._tokens(json.dumps(result, ensure_ascii=False)))
        if size() <= remaining_input:
            return result
        result.pop("page_preview", None)
        result["status"] = (
            "当前输入空间有限，入口信息未完整交付；可再次打开同一网址，已取得文件将复用缓存。"
        )
        for item in result.get("candidates", []):
            item.pop("abstract", None)
        for key in ("links", "locations"):
            while result.get(key) and size() > remaining_input:
                result[key].pop()
        if size() > remaining_input:
            return {"candidates": [], "status": "当前输入空间不足，暂未交付来源页面。"}
        return result

    def _load(self, source):
        paper = self.papers.get(source)
        if paper is None:
            raise ValueError("请使用本轮在线目录里的实际〔网N〕编号。")
        if sanitize_cached_paper(paper):
            self.pages.pop(source, None)
            self.issued = {
                key: value for key, value in self.issued.items() if value[0] != source
            }
            # Page offsets belonged to the old layout; retaining them would
            # falsely mark a different remaining section as already delivered.
            self.delivered = {key for key in self.delivered if key[0] != source}
        if not paper.get("fetch_checked") or (
            not paper.get("sections")
            and paper.get("extractor_version", 0) < EXTRACTOR_VERSION
            and paper.get("fetch_diagnostics")
        ):
            fetched, _ = self._fetch_papers([paper])
            paper.update(fetched[0])
            self.pages.pop(source, None)
        if source not in self.pages:
            pages = []
            for index, section in enumerate(paper.get("sections", []), 1):
                text = section["text"]
                while text:
                    self.check()
                    passage = self._take(text, PAGE_TOKENS)
                    pages.append(
                        {"section": index, "heading": section["title"], "text": passage}
                    )
                    text = text[len(passage) :]
            self.pages[source] = pages
        return paper, self.pages[source]

    def _cursor(self, source, index):
        if index >= len(self.pages[source]):
            return None
        cursor = f"{source}:{index}"
        self.issued[cursor] = (source, index)
        return cursor

    def read(self, source, *, query="", section=0, cursor="", outline=False):
        self.check()
        self.requests += 1
        if sum(bool(value) for value in (query, section, cursor, outline)) > 1:
            raise ValueError("query、section、cursor、outline 一次只填一项。")
        if source not in self.exposed:
            raise ValueError("请使用本轮已经提供的〔网N〕编号。")
        if cursor and (cursor not in self.issued or self.issued[cursor][0] != source):
            raise ValueError("请使用这篇在线文献返回的续读游标。")
        try:
            paper, pages = self._load(source)
        except TinyFishSearchError as exc:
            return {"source": source, "status": str(exc)}
        result = {"source": source}
        if cursor and cursor not in self.issued:
            return result | {
                "status": "该旧游标对应的网页附属信息已排除，请重新查看章节目录。"
            }
        if paper.get("body_truncated"):
            result["body_truncated"] = True
        if paper.get("abstract") and not paper.get("abstract_read"):
            result["abstract"] = self._take(
                paper["abstract"], CATALOGUE_ABSTRACT_TOKENS
            )
        if not pages:
            return result | {
                "availability": list(
                    dict.fromkeys(
                        d["reason"] for d in paper.get("fetch_diagnostics", [])
                    )
                ),
                "links": paper.get("source_links", [])[:12],
                "url": paper.get("url"),
                "status": "未取得可按段阅读的正文；可用 open_online_source 打开此来源或返回的全文入口。若入口失败，再定向搜索其他公开版本；已提供的摘要仍可使用。",
            }
        conclusions = [
            i for i, page in enumerate(pages) if _conclusion_heading(page["heading"])
        ]
        overview = not (query or section or cursor or outline)
        webpage = paper.get("source_kind") == "webpage"
        if outline or (overview and not conclusions and not webpage):
            headings = {page["section"]: page["heading"] for page in pages}
            outline = []
            for number, heading in headings.items():
                entry = {"section": number, "heading": heading}
                if (
                    len(self._tokens(json.dumps([*outline, entry], ensure_ascii=False)))
                    > PAGE_TOKENS
                ):
                    break
                outline.append(entry)
            response = result | {
                "sections": outline,
                "section_count": len(headings),
                "outline_truncated": len(outline) < len(headings),
            }
            if overview:
                response["status"] = (
                    (
                        "当前取得的正文不完整，未定位到明确结论。"
                        if paper.get("body_truncated")
                        else "未定位到明确结论标题。"
                    )
                    + "已返回章节目录；若摘要不足以回答，请选与当前缺口有关的 section 并说明 purpose；不要把网页尾部当作结论。"
                )
            return response
        if cursor:
            _, index = self.issued[cursor]
        elif section:
            index = next(
                (
                    i
                    for i, page in enumerate(pages)
                    if page["section"] == section and (source, i) not in self.delivered
                ),
                None,
            )
            if index is None:
                return {
                    "source": source,
                    "status": "该章节无未读正文；可换章节或按关键词定位。",
                }
        elif query:
            words = _terms(query[:180])
            ranked = [
                (
                    2 * len(words & _terms(page["heading"]))
                    + len(words & _terms(page["text"])),
                    -i,
                )
                for i, page in enumerate(pages)
                if (source, i) not in self.delivered
            ]
            score, negative = max(ranked, default=(0, 0))
            if score == 0:
                return {
                    "source": source,
                    "status": "未找到匹配的未读片段；可换关键词或查看章节目录。",
                }
            index = -negative
        else:
            index = 0 if webpage else conclusions[0]
            if (source, index) in self.delivered:
                return result | {
                    "status": "已提供网页开头。证据足够时请作答；有具体缺口时才继续读。"
                    if webpage
                    else "已提供结论片段。证据足够时请作答；有具体缺口时才继续读。"
                }
        while (source, index) in self.delivered:
            index += 1
        if index == len(pages):
            return {"source": source, "status": "没有更多正文。"}
        page = pages[index]
        kind = (
            "网页正文"
            if webpage
            else "结论"
            if _conclusion_heading(page["heading"])
            else "正文"
        )
        return result | {
            "passage": page | {"kind": kind},
            "page_cursor": self._cursor(source, index),
            "next_cursor": self._cursor(source, index + 1),
        }

    def fit(self, result, remaining_input, batch):
        if "full_reading" in result:
            from .full_reading import fit

            return fit(self, result, remaining_input, batch)
        cursor = result.get("page_cursor")
        if not result.get("passage"):
            if (
                len(self._tokens(json.dumps(result, ensure_ascii=False)))
                <= remaining_input
            ):
                return result
            return {
                "source": result.get("source"),
                "status": "当前输入空间有限，请结合已经取得的材料。",
            }
        key = self.issued.get(cursor)
        if key is None:
            return {
                "source": result["source"],
                "status": "在线阅读游标已失效，请重新定位。",
            }
        if cursor in batch or key in self.delivered:
            return {
                "source": result["source"],
                "next_cursor": result["next_cursor"],
                "status": "这一页已提供，请用续读游标或换一节。",
            }
        cost = len(self._tokens(result["passage"]["text"]))
        if len(self._tokens(json.dumps(result, ensure_ascii=False))) > remaining_input:
            return {
                "source": result["source"],
                "next_cursor": cursor,
                "status": "当前输入空间不足，后续可用此游标读取这一页。",
            }
        batch[cursor] = cost
        return result

    def accept(self, result):
        if result.get("abstract") and result["source"] in self.papers:
            self.papers[result["source"]]["abstract_read"] = True
            self._read_receipt(result["source"], "abstract")
            if result["abstract"] != self.papers[result["source"]]["abstract"]:
                self.papers[result["source"]]["abstract_truncated"] = True
        key = self.issued.get(result.get("page_cursor"))
        if key is None or key in self.delivered or not result.get("passage"):
            return
        self.delivered.add(key)
        passage = result["passage"]
        kind = passage["kind"]
        flag = {
            "结论": "conclusion_read",
            "文末正文（无明确结论标题）": "ending_read",
        }.get(kind, "body_read")
        self.papers[key[0]][flag] = True
        self._read_receipt(
            key[0],
            {"conclusion_read": "conclusion", "ending_read": "ending"}.get(
                flag, "body"
            ),
        )
        cost = len(self._tokens(passage["text"]))
        self.tokens_read += cost
        return {
            "source": key[0],
            "section": passage["section"],
            "heading": passage["heading"],
            "kind": kind,
            "tokens": cost,
            "total_online_body_tokens": self.tokens_read,
        }


def append_paper_sources(answer, papers, error):
    """Attach actual search links even when the model failed after retrieval."""
    allowed = {paper["source"] for paper in papers}
    answer = re.sub(
        r"〔网\d+〕",
        lambda match: match[0] if match[0] in allowed else "〔在线来源待核〕",
        answer,
    )
    if not papers:
        message = (
            f"联网检索未完成，{error}。"
            if error
            else "TinyFish 没有返回可用的论文候选。"
        )
        return answer + "\n\n" + message

    def escape(text):
        return re.sub(r"([\\\[\]_*<>!#\x60])", r"\\\1", text)

    lines = ["### 联网检索结果"]
    for paper in papers:
        meta = " · ".join(
            escape(v)
            for v in [
                ", ".join(paper["authors"]),
                str(paper["year"] or ""),
                paper["venue"],
            ]
            if v
        )
        link = f"[{escape(paper['title'])}](<{paper['url']}>)"
        pdf = f" · [PDF 链接](<{paper['pdf_url']}>)" if paper["pdf_url"] else ""
        actual = paper.get("read_url")
        read_link = (
            f" · [实际读取来源](<{actual}>)"
            if actual and actual != paper["url"]
            else ""
        )
        lines.append(
            f"- {paper['source']} {link}"
            + (" · " + meta if meta else "")
            + f" · **{reading_label(paper)}**"
            + pdf
            + read_link
        )
    if error:
        lines.append(f"联网处理提示：{error}。")
    return answer.rstrip() + "\n\n" + "\n\n".join(lines)
