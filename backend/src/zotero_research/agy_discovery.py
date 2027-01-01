"""Verify AGY's public search results against this turn's citing papers.

No authenticated browser, ambient credentials, general page text or file writes.
"""

from html.parser import HTMLParser
from ipaddress import ip_address
import re
import socket
import time
from urllib.parse import urljoin, urlsplit

import httpx

from .agy_public import normal
from .browser_pdf import _extract_pdf
from .client_actions import _UNSAFE, _public_url


def canonical_link(url):
    # Older faculty indexes still cite http:// and percent-encoded home folders.
    # Upgrade before validation. Never connect over cleartext or downgrade on redirect.
    url = re.sub(r"^http://", "https://", url.strip().split("#", 1)[0], flags=re.I)
    return re.sub("%7[eE]", "~", url)


def safe_link(url):
    """Accept plain public document paths only, including on every redirect."""
    if not isinstance(url, str) or len(url) > 1024 or not _public_url(url):
        return False
    parts = urlsplit(url)
    return not parts.query and not _UNSAFE.search(parts.path)


def fetch(url, check, until, clients):
    """Pin the validated public IP while keeping TLS verification for the host."""
    if not safe_link(url):
        return None
    parts = urlsplit(url)
    host = parts.hostname
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    ips = [ip_address(row[4][0]) for row in addresses]
    if not ips or any(not ip.is_global or ip.is_multicast for ip in ips):
        return None
    ip = min(ips, key=lambda addr: addr.version)
    check()
    remaining = until - time.monotonic()
    if remaining <= 0:
        return None
    # Keep TLS connections only within this lookup and only for one origin.
    # Never mix different virtual hosts on an IP or replay a site's cookies.
    if host not in clients:
        clients[host] = httpx.Client(trust_env=False)
    client = clients[host]
    client.cookies.clear()
    with client.stream(
        "GET",
        httpx.URL(url).copy_with(host=str(ip)),
        headers={"Host": host, "Accept-Encoding": "identity"},
        extensions={"sni_hostname": host},
        timeout=httpx.Timeout(min(6, remaining)),
        follow_redirects=False,
    ) as response:
        if response.is_redirect:
            return urljoin(url, response.headers.get("location", ""))
        if response.status_code != 200:
            return None
        data = bytearray()
        for block in response.iter_raw(65536):
            check()
            data.extend(block)
            cap = 24 * 1024 * 1024 if data.startswith(b"%PDF-") else 1024 * 1024
            if len(data) > cap or time.monotonic() >= until:
                return None
        return bytes(data)


class PublicationPage(HTMLParser):
    """Only retain publication links. Never deliver a search snippet as the paper."""

    def __init__(self, url, titles):
        super().__init__()
        self.url = url
        self.titles = titles
        self.authors = {
            normal(name)
            for p in titles.values()
            for name in p.get("authors") or []
            if name
        }
        self.documents = []
        self.hubs = []
        self.href = ""
        self.label = ""
        self.context = ""

    def handle_starttag(self, tag, attrs):
        info = dict(attrs)
        if tag == "meta" and (info.get("name") or "").lower() == "citation_pdf_url":
            self.documents.append(info.get("content") or "")
        if tag == "a":
            self.href = info.get("href") or ""
            self.label = ""
        if tag in ("li", "tr", "p"):
            self.context = ""

    def handle_data(self, data):
        self.context = (self.context + data)[-600:]
        if self.href:
            self.label = (self.label + data)[:500]

    def handle_endtag(self, tag):
        if tag != "a" or not self.href:
            return
        href, self.href = self.href.split("#", 1)[0], ""
        if not href:
            return
        label = normal(self.label)
        context = normal(self.context)
        if any(t in label for t in self.titles) and href.lower().endswith(".pdf"):
            self.documents.insert(0, href)
        elif any(t in context for t in self.titles) and (
            "pdf" in label or href.lower().endswith(".pdf")
        ):
            self.documents.append(href)
        elif label in self.authors:
            self.hubs.insert(0, href)
        elif re.fullmatch(
            r"(?:selected|all|my)?(?:publications?|papers|bibliography|论文|发表论文|出版物)",
            label,
        ):
            self.hubs.insert(0, href)
        elif label in ("citations", "howtocite"):
            self.hubs.append(href)

    def links(self, allow_hub):
        for href in self.documents:
            if href:
                yield urljoin(self.url, href)
        if allow_hub:
            for href in self.hubs:
                page = urljoin(self.url, href)
                if urlsplit(page).hostname == urlsplit(self.url).hostname:
                    yield page


def verified(data, papers, url, check):
    """Bind the PDF to its actual shortlist row, regardless of the model's guess."""
    import pypdfium2 as pdfium

    try:
        pages, cut = _extract_pdf(data, "", check, [], False)
    except (ValueError, IndexError, pdfium.PdfiumError):
        check()
        return None
    if cut or len(pages) < 2 or sum(len(p["text"]) for p in pages) < 1600:
        return None
    for title, paper in sorted(papers.items(), key=lambda item: -len(item[0])):
        for page in pages[:2]:
            head = normal(page["text"][:2400])
            start = head.find(title)
            if start < 0 or start > 650:
                continue
            names = [
                normal(a.split()[-1]) for a in paper.get("authors") or [] if a.strip()
            ]
            if names and not any(name in head for name in names if name):
                continue
            return dict(
                title=paper["title"],
                source=paper["source"],
                doi=paper.get("doi", ""),
                url=url,
                via="agy_search",
                pages=len(pages),
                text="\n\n".join(p["title"] + "\n" + p["text"] for p in pages),
            )


class Discovery:
    """Two brief search rounds for one task. No refresh of the citation graph."""

    def __init__(self):
        self.seen = set()
        self.rounds = 0

    def read(self, papers, links, check, event):
        self.rounds += 1
        clients = {}
        try:
            return self._scan(papers, links, check, event, clients)
        finally:
            for client in clients.values():
                client.close()

    def _scan(self, papers, links, check, event, clients):
        titles = {
            normal(p["title"]): p
            for p in papers
            if not p.get("is_retracted") and len(normal(p["title"])) >= 8
        }
        until = time.monotonic() + 16
        retried = False
        queue = [(u, 0, 0) for u in links[:3]]
        while titles and queue and len(self.seen) < 10 and time.monotonic() < until:
            check()
            url, depth, hops = queue.pop(0)
            url = canonical_link(url)
            if url in self.seen or not safe_link(url):
                continue
            self.seen.add(url)
            event("AGY 核对公开来源", site=urlsplit(url).hostname)
            try:
                try:
                    data = fetch(url, check, until, clients)
                except (
                    httpx.ConnectTimeout,
                    httpx.ReadTimeout,
                    httpx.RemoteProtocolError,
                ):
                    check()
                    if retried or until - time.monotonic() < 4:
                        continue
                    retried = True
                    data = fetch(url, check, until, clients)
                if isinstance(data, str) and hops < 2:
                    queue.insert(0, (data, depth, hops + 1))
                elif isinstance(data, bytes) and data.startswith(b"%PDF-"):
                    hit = verified(data, titles, url, check)
                    check()
                    if hit:
                        return hit
                elif isinstance(data, bytes) and depth < 3:
                    page = PublicationPage(url, titles)
                    try:
                        page.feed(data.decode("utf-8", errors="replace"))
                    except (
                        AssertionError
                    ):  # HTMLParser can reject malformed marked sections.
                        continue
                    found = dict.fromkeys(page.links(allow_hub=depth < 2))
                    queue[:0] = [(u, depth + 1, 0) for u in list(found)[:3]]
            except (OSError, httpx.HTTPError, httpx.InvalidURL, ValueError):
                check()
        return None
