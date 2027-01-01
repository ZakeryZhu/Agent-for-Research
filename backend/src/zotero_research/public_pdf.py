"""Public article files only. No browser bridge, cookies, login, or arbitrary URL proxy."""

from dataclasses import dataclass
from html.parser import HTMLParser
import re
import time
from urllib.parse import urljoin, urlsplit

import httpx

from .public_repository import _REPOS, get, normal, repository
from .browser_pdf import _extract_pdf
from .fulltext_links import direct_pdf_url


def site_limits(question):
    """A discovery site may supply publisher links unless the user limits reading too."""
    from .browser_sites import requested_domains

    if not re.search(
        r"只(?:在|用|能|允许|限)|仅(?:在|用|限|允许)|不(?:去|要|允许|得).{0,6}站外|"
        r"\bonly (?:on|from|at|via|use)|\b(?:site|domain) only\b",
        question,
        re.I,
    ):
        return ()
    sites = requested_domains(question)
    for name, domain in (
        ("researchgate", "researchgate.net"),
        ("arxiv", "arxiv.org"),
        ("springer", "springer.com"),
        ("acl anthology", "aclanthology.org"),
    ):
        if name in question.casefold():
            sites.append(domain)
    return tuple(dict.fromkeys(sites))


def permitted(url, limits):
    host = urlsplit(url).hostname or ""
    return not limits or any(host == d or host.endswith("." + d) for d in limits)


# For a URL supplied by a client, accept only fixed academic origins. The
# broader institutional repository rule applies to indexed links only.
_LANDING = {
    "periodicos.ufmg.br": r"/index\.php/[\w.-]+/article/view/\d+/?",
    "www.tandfonline.com": r"/doi/(?:full|abs)/10\.\d{4,9}/[\w.-]+/?",
    "tandfonline.com": r"/doi/(?:full|abs)/10\.\d{4,9}/[\w.-]+/?",
    "www.researchgate.net": r"/publication/\d+[\w.-]*",
    "researchgate.net": r"/publication/\d+[\w.-]*",
    "link.springer.com": r"/article/10\.\d{4,9}/[\w.-]+",
    "www.nature.com": r"/articles/[\w.-]+",
    "journals.sagepub.com": r"/doi/(?:full/|abs/)?10\.\d{4,9}/[\w.-]+",
    "onlinelibrary.wiley.com": r"/doi/(?:full/|abs/)?10\.\d{4,9}/[\w.-]+",
    "www.frontiersin.org": r"/(?:journals/[\w-]+/)?articles/10\.\d{4,9}/[\w.-]+/full",
}


def public_url(url, *, indexed=False):
    if not repository(url):
        return ""
    x = urlsplit(url)
    # Repository file names can contain spaces, brackets and ampersands.
    # Accept only those specific escapes for indexed PDF paths. No encoded
    # separators, traversal, control characters, credentials or double decoding.
    path = x.path
    if indexed and path.lower().endswith(".pdf"):
        path = re.sub(r"%(?:20|26|5[BbDd])", "_", path)
    if (
        x.scheme != "https"
        or x.query
        or x.fragment
        or "%" in path
        or ".." in path
        or not re.fullmatch(r"/[-./~()+_a-zA-Z0-9]+", path)
        or (not indexed and x.netloc not in _REPOS)
    ):
        return ""
    if x.netloc in ("arxiv.org", "export.arxiv.org", "www.arxiv.org"):
        match = re.fullmatch(
            r"/(?:abs|html|pdf)/((?:\d{4}\.\d{4,5}|[a-z.-]+/\d{7})(?:v\d+)?)(?:\.pdf)?/?",
            x.path,
            re.I,
        )
        if match:
            return "https://arxiv.org/pdf/" + match[1]
        return ""
    if x.netloc == "aclanthology.org" and re.fullmatch(
        r"/(?:\d{4}\.[\w.-]+|[A-Za-z]\d\d-\d{4})/?", x.path
    ):
        return url.rstrip("/").removesuffix(".pdf") + ".pdf"
    # OJS serves its public files at extensionless, numeric download routes.
    # Keep the same host, scope, PDF signature and title checks as .pdf links.
    if re.fullmatch(
        r"/(?:index\.php/)?[\w.-]+/article/download/\d+/\d+(?:/\d+)?/?", x.path
    ):
        return url
    if direct_pdf_url(url) or re.fullmatch(
        r"/doi/(?:pdf|epdf)/10\.\d{4,9}/[\w.-]+", x.path
    ):
        return url
    if x.netloc in _LANDING and re.fullmatch(_LANDING[x.netloc], x.path):
        return url
    return ""


class _Metadata(HTMLParser):
    def __init__(self):
        super().__init__()
        self.pdf = ""

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "meta" and (fields.get("name") or "").lower() == "citation_pdf_url":
            self.pdf = fields.get("content") or ""


def files(paper, extra=(), *, indexed=False):
    """Resolve observed links, preserving preprint versions and source identity."""
    urls = [paper.get("pdf_url"), *extra, paper.get("url")]
    urls.extend(paper.get("alternate_urls", []))
    indexed = indexed or bool(paper.get("openalex_id"))
    return list(
        dict.fromkeys(
            resolved for url in urls if (resolved := public_url(url, indexed=indexed))
        )
    )


def _download(url, check):
    """Allow one short network retry. Never retry access or verification responses."""
    start = time.monotonic()
    try:
        return get(url, check)
    except (httpx.ConnectTimeout, httpx.ReadTimeout, httpx.RemoteProtocolError):
        check()
        if time.monotonic() - start > 6:
            raise
        return get(url, check)


def read(url, title, check, *, indexed=False):
    """Return a verified complete text layer, or let the caller try its normal route."""
    import pypdfium2 as pdfium

    url = public_url(url, indexed=indexed)
    if not url or len(normal(title)) < 8:
        return None
    check()
    try:
        data = _download(url, check)
        if not data.startswith(b"%PDF-"):
            # Use the publisher's declared public PDF, never an arbitrary
            # link or a redirect. Login/verification pages are not evidence.
            host = urlsplit(url).netloc
            if host not in _LANDING or not re.fullmatch(
                _LANDING[host], urlsplit(url).path
            ):
                return None
            metadata = _Metadata()
            metadata.feed(data[: 256 * 1024].decode("utf-8", "replace"))
            target = public_url(urljoin(url, metadata.pdf)) if metadata.pdf else ""
            if not target or target == url or urlsplit(target).netloc != host:
                return None
            url = target
            data = _download(url, check)
        if not data.startswith(b"%PDF-"):
            return None
        sections, cut = _extract_pdf(data, title, check, [], True)
    except (httpx.HTTPError, ValueError, OSError, pdfium.PdfiumError, IndexError):
        check()
        return None
    check()
    if cut or len(sections) < 2 or sum(len(s["text"]) for s in sections) < 1600:
        return None
    return url, sections


def text_copy(url, title, check):
    result = read(url, title, check)
    if result:
        actual, sections = result
        return dict(
            title=title,
            url=actual,
            pages=len(sections),
            text="\n\n".join(s["title"] + "\n" + s["text"] for s in sections),
        )


@dataclass
class CopyRequest:
    """Detached task inputs only. No reader, live session, or shared ledger."""

    title: str
    links: list[str]
    indexed: bool
    lookup: tuple | None
    tried: set[str]

    def __call__(self, check):
        for url in self.links:
            check()
            if hit := read(url, self.title, check, indexed=self.indexed):
                return hit
        if not self.lookup:
            return None
        from thesis_research.openalex import OpenAlex, IndexUnavailable, identifier
        from thesis_research.tinyfish import _identity

        doi, key = self.lookup
        check()
        index = OpenAlex(check, key)
        index.request_timeout = 3
        index.remaining = 1
        try:
            item = index.resolve(doi)
        except IndexUnavailable:
            return None
        if (
            item.get("is_retracted")
            or identifier(item.get("doi") or "") != doi
            or not _identity(self.title)
            or _identity(item.get("title") or "") != _identity(self.title)
        ):
            return None
        link = public_url(item.get("pdf_url"), indexed=True)
        if link and link not in self.links and link not in self.tried:
            check()
            return read(link, self.title, check, indexed=True)
        return None
