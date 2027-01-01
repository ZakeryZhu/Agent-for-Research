"""OpenAlex tools run inside the client's stdio MCP process, without a web reader."""

from io import BytesIO
from typing import Literal
import re

import httpx
from pydantic import Field
from .tool_contracts import Arguments, Tool


class Search(Arguments):
    query: str = ""
    filter: str = Field(
        default="",
        description="OpenAlex works filter, e.g. cites:W123 or has_content.pdf:true",
    )
    sort: str = ""
    page: int = Field(default=1, ge=1)
    per_page: int = Field(default=10, ge=1, le=100)


class Work(Arguments):
    work_id: str = Field(description="OpenAlex work ID (W...) or DOI")


class Content(Work):
    format: Literal["grobid-xml", "pdf"] = "grobid-xml"
    offset: int = Field(default=0, ge=0)
    length: int = Field(default=16000, ge=1, le=60000)


TOOLS = {
    t.name: t
    for t in (
        Tool(
            "openalex_search",
            "Search OpenAlex works and citation links. Supports OpenAlex filters, including cites:W… and related_to:W….",
            Search,
            True,
        ),
        Tool(
            "openalex_work",
            "Get a work by ID or DOI, with referenced works, citation count, open access links and OpenAlex content URLs.",
            Work,
            True,
        ),
        Tool(
            "openalex_fulltext",
            "Read text from the OpenAlex TEI XML or PDF by work ID or DOI. Returns next_offset for longer papers. Requires an OpenAlex key.",
            Content,
            True,
        ),
    )
}


def identity(value):
    name = re.sub(
        r"^https?://(?:openalex.org/|(?:dx\.)?doi.org/)", "", value.strip(), flags=re.I
    )
    if re.fullmatch(r"[Ww]\d+", name):
        return name.upper()
    if re.fullmatch(r"10\.\d{4,9}/\S+", name):
        return "https://doi.org/" + name
    raise ValueError("OpenAlex requires a work ID or DOI")


def record(w, detail=False):
    result = {
        k: w.get(k)
        for k in (
            "id",
            "doi",
            "title",
            "publication_year",
            "cited_by_count",
            "has_content",
            "content_urls",
            "open_access",
        )
    }
    result["authors"] = [
        (a.get("author") or {}).get("display_name") for a in w.get("authorships", [])
    ]
    loc = w.get("best_oa_location") or w.get("primary_location") or {}
    result["pdf_url"] = loc.get("pdf_url")
    result["url"] = loc.get("landing_page_url")
    result["source"] = (loc.get("source") or {}).get("display_name")
    if detail:
        result["referenced_works"] = w.get("referenced_works")
        result["related_works"] = w.get("related_works")
        words = w.get("abstract_inverted_index") or {}
        result["abstract"] = " ".join(
            token for _, token in sorted((i, k) for k, v in words.items() for i in v)
        )
    return result


def extract(data, fmt):
    if fmt == "pdf":
        from pypdf import PdfReader

        return "\n\n".join(
            p.extract_text() or "" for p in PdfReader(BytesIO(data)).pages
        )
    from defusedxml.ElementTree import fromstring

    xml = fromstring(data)
    # A paragraph can itself contain a title or row. Include its text only once.
    parents = {child: parent for parent in xml.iter() for child in parent}

    def ancestors(node):
        while node in parents:
            node = parents[node]
            yield node

    return "\n".join(
        " ".join("".join(e.itertext()).split())
        for e in xml.iter()
        if e.tag.rsplit("}", 1)[-1] in {"head", "p", "title", "figDesc", "row"}
        and not any(
            x.tag.rsplit("}", 1)[-1] in {"p", "figDesc", "row"} for x in ancestors(e)
        )
    )


async def run(name, arguments, namespace, *, transport=None, key=None):
    from urllib.parse import quote

    params = TOOLS[name].arguments.model_validate(arguments)
    if key is None:
        from .vault import Vault

        key = Vault(namespace + ":openalex").get("index")
    auth = {"api_key": key} if key else {}
    async with httpx.AsyncClient(timeout=60, transport=transport) as http:

        async def get(url, **query):
            try:
                response = await http.get(
                    url, params={**query, **auth}, follow_redirects=True
                )
            except httpx.HTTPError:
                raise ValueError("OpenAlex connection failed") from None
            if response.status_code in (401, 403):
                raise ValueError(
                    "OpenAlex requires a valid API key for this request. Check OpenAlex settings."
                )
            if response.status_code != 200:
                raise ValueError(f"OpenAlex HTTP {response.status_code}")
            return response

        base = "https://api.openalex.org/works"
        if isinstance(params, Search):
            query = params.model_dump()
            query["search"] = query.pop("query")
            r = await get(base, **{k: v for k, v in query.items() if v})
            data = r.json()
            return {
                "meta": data["meta"],
                "results": [record(w) for w in data["results"]],
            }
        assert isinstance(params, Work)
        wid = identity(params.work_id)
        if not isinstance(params, Content) or not wid.startswith("W"):
            w = (await get(base + "/" + quote(wid, safe=":/"))).json()
            if not isinstance(params, Content):
                return record(w, True)
            wid = identity(w["id"])
        url = f"https://content.openalex.org/works/{wid}.{params.format}"
        body = (await get(url)).content
        try:
            text = extract(body, params.format)
            if not text.strip():
                raise ValueError()
        except Exception:
            raise ValueError(
                "OpenAlex content contains no extractable text in this format."
            ) from None
        end = params.offset + params.length
        return {
            "id": wid,
            "url": url,
            "offset": params.offset,
            "text": text[params.offset : end],
            "next_offset": end if end < len(text) else None,
            "total": len(text),
        }
