"""Bounded DOI-only fallback for a selected paper's incoming citations.

These services report directed citation edges. Title search and a paper's
own bibliography cannot establish that edge. Never pass provider credentials.
"""

import asyncio
import json
import re
import time
from urllib.parse import quote

import httpx

from .cancellable_io import run_async
from .openalex import clean, identifier
from .tinyfish import _identity, _public_link

PREFIX = "https://doi.org/"


def doi_of(value):
    value = identifier(clean(value))
    return value[len(PREFIX) :] if value.startswith(PREFIX) else ""


def item(doi, title, year, count=None, pdf="", authors=()):
    return dict(
        doi=doi,
        title=clean(title, 500),
        year=str(year or "")[:4],
        authors=[clean(a, 100) for a in authors if clean(a, 100)][:12],
        venue="",
        url=PREFIX + doi,
        openalex_id="",
        pdf_url=_public_link(pdf),
        alternate_urls=[],
        is_retracted=False,
        cited_by_count=count if type(count) is int and count >= 0 else None,
    )


def scholar(doi, get):
    page = get(
        "https://api.semanticscholar.org/graph/v1/paper/DOI:"
        + quote(doi, safe="/")
        + "/citations",
        limit=100,
        fields="title,year,externalIds,authors,citationCount,openAccessPdf",
    )
    for edge in page["data"]:
        paper = edge.get("citingPaper") or {}
        yield item(
            doi_of((paper.get("externalIds") or {}).get("DOI")),
            paper.get("title"),
            paper.get("year"),
            paper.get("citationCount"),
            (paper.get("openAccessPdf") or {}).get("url") or "",
            [
                a.get("name")
                for a in (paper.get("authors") or [])
                if isinstance(a, dict)
            ],
        )


def _edge_doi(ids):
    return next(
        (doi_of(s) for s in clean(ids, 1200).split() if s.startswith("doi:")), ""
    )


def opencitations(doi, get):
    edges = get(
        "https://api.opencitations.net/index/v2/citations/doi:" + quote(doi, safe="/")
    )
    ids = {}
    for edge in edges:
        if not isinstance(edge, dict) or _edge_doi(edge.get("cited")) != doi:
            continue
        citing = _edge_doi(edge.get("citing"))
        if citing and citing != doi and "," not in citing:
            ids[citing] = True
            if len(ids) >= 10:
                break
    if not ids:
        return
    # Only use metadata for previously verified edges. A metadata request
    # is part of the same round, not another citation discovery attempt.
    try:
        meta = get(
            "https://api.crossref.org/works",
            filter=",".join("doi:" + d for d in ids),
            rows=len(ids),
            select="DOI,title,issued,is-referenced-by-count",
        )
    except (httpx.HTTPError, TimeoutError, ValueError):
        identifiers = "__".join(
            "doi:" + quote(d, safe="/") for d in ids if "__" not in d
        )
        if identifiers:
            for row in get(
                "https://api.opencitations.net/meta/v1/metadata/" + identifiers
            ):
                d = _edge_doi(row.get("id"))
                if d in ids:
                    yield item(d, row.get("title"), row.get("pub_date"))
        return
    for row in meta["message"]["items"]:
        d = doi_of(row.get("DOI"))
        if d in ids and row.get("title"):
            dates = (row.get("issued") or {}).get("date-parts") or [[None]]
            yield item(
                d, row["title"][0], dates[0][0], row.get("is-referenced-by-count")
            )


def europe(doi, get):
    if not re.fullmatch(r"[a-z0-9./_()-]+", doi):
        return
    base = "https://www.ebi.ac.uk/europepmc/webservices/rest/"
    matches = get(base + "search", query='DOI:"' + doi + '"', format="json", pageSize=5)
    for row in matches["resultList"]["result"]:
        if (
            doi_of(row.get("doi")) != doi
            or row.get("source") != "MED"
            or not re.fullmatch(r"\d+", str(row.get("id")))
        ):
            continue
        page = get(
            base + "MED/" + str(row["id"]) + "/citations", format="json", pageSize=100
        )
        for r in page["citationList"]["citation"]:
            yield item(
                doi_of(r.get("doi")),
                r.get("title"),
                r.get("pubYear"),
                r.get("citedByCount"),
            )
        break


SOURCES = (
    ("Semantic Scholar", scholar),
    ("OpenCitations", opencitations),
    ("Europe PMC", europe),
)


def request(check, deadline, url, **params):
    async def fetch():
        remaining = min(7, deadline - time.monotonic())
        if remaining <= 0:
            raise TimeoutError
        async with (
            asyncio.timeout(remaining),
            httpx.AsyncClient(
                trust_env=False, follow_redirects=False, timeout=remaining
            ) as client,
        ):
            async with client.stream(
                "GET", url, params=params, headers={"Accept": "application/json"}
            ) as response:
                response.raise_for_status()
                buf = bytearray()
                async for block in response.aiter_bytes(65536):
                    buf.extend(block)
                    if len(buf) > 4_000_000:
                        raise ValueError("oversize")
                return json.loads(buf)

    return run_async(fetch(), check=check)


def fallback(root, limit, check, deadline, notify):
    """One round is one independent directed-index query, not one paper or URL."""
    doi = doi_of(root.get("doi"))
    if not doi:
        return []
    titles = {_identity(root.get("title", ""))}
    papers = {}
    empty = 0

    def get(url, **params):
        return request(check, deadline, url, **params)

    for name, source in SOURCES:
        check()
        if empty >= 3 or len(papers) >= limit or time.monotonic() >= deadline:
            break
        before = len(papers)
        failed = False
        try:
            rows = list(source(doi, get))
            # Only compare counts within a single service's returned sample.
            for p in sorted(rows, key=lambda r: r["cited_by_count"] or 0, reverse=True):
                d = p["doi"]
                title = _identity(p["title"])
                if d and d != doi and d not in papers and title and title not in titles:
                    titles.add(title)
                    papers[d] = dict(p, citation_index=name)
                    if len(papers) == limit:
                        break
        except (
            httpx.HTTPError,
            ValueError,
            TimeoutError,
            KeyError,
            AttributeError,
            IndexError,
            TypeError,
        ):
            failed = True
        check()
        added = len(papers) - before
        empty = 0 if added else empty + 1
        notify(
            "核对施引关系",
            dict(index=name, new=added, without_new=empty, failed=failed),
        )
    return list(papers.values())
