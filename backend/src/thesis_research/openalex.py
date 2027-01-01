"""Read-only OpenAlex adapter. Only work identifiers or a single title leave the device."""

import json
import re
from urllib.parse import quote, unquote

import httpx
import time

from .tinyfish import _identity, _public_link


class IndexUnavailable(ValueError):
    """A bounded, credential-free explanation for the research agent."""


WORK = re.compile(r"W[1-9]\d{1,14}", re.I)
DOI = re.compile(r"10\.\d{4,9}/[^\s?#<>\x00-\x1f]{1,190}", re.I)
ARXIV = re.compile(r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z-]+)?/\d{7})(?:v\d+)?", re.I)
FIELDS = "id,title,doi,publication_year,authorships,cited_by_count,primary_location,best_oa_location,is_retracted"


def identifier(value):
    value = unquote(value.strip())
    value = re.sub(
        r"^https?://(?:(?:dx\.)?doi\.org/|openalex\.org/|arxiv\.org/(?:abs|pdf)/)",
        "",
        value,
        flags=re.I,
    )
    value = re.sub(r"^(?:doi|arxiv)(?:\s*[:：]\s*|\s+)", "", value, flags=re.I)
    if WORK.fullmatch(value):
        return value.upper()
    if (
        DOI.fullmatch(value)
        and not set(value.split("/")) & {".", ".."}
        and "\\" not in value
    ):
        return "https://doi.org/" + value.lower()
    if ARXIV.fullmatch(value.removesuffix(".pdf")):
        return "https://doi.org/10.48550/arxiv." + re.sub(
            r"v\d+$", "", value.removesuffix(".pdf"), flags=re.I
        )
    if m := re.fullmatch(r"PMID\s*:\s*(\d{1,10})", value, re.I):
        return "pmid:" + m[1]
    return ""


def clean(value, limit=300):
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def normalize(row):
    if not isinstance(row, dict):
        return None
    wid = clean(row.get("id")).split("/")[-1].upper()
    title = clean(row.get("title"), 500)
    if not WORK.fullmatch(wid) or not title:
        return None
    location = row.get("primary_location") or {}
    oa = row.get("best_oa_location") or {}
    if not isinstance(oa, dict) or not isinstance(location, dict):
        return None
    authors = row.get("authorships")
    if not isinstance(authors, list):
        authors = []
    journal = location.get("source")
    doi = identifier(clean(row.get("doi")))
    doi = (
        doi.removeprefix("https://doi.org/")
        if doi.startswith("https://doi.org/")
        else ""
    )
    landing = _public_link(
        clean(oa.get("landing_page_url") or location.get("landing_page_url"), 1100)
    )
    pdf = _public_link(clean(oa.get("pdf_url"), 1100))
    if doi.startswith("10.48550/arxiv.") and ARXIV.fullmatch(
        doi.removeprefix("10.48550/arxiv.")
    ):
        pdf = "https://arxiv.org/pdf/" + doi.removeprefix("10.48550/arxiv.")
    if m := re.fullmatch(r"10\.18653/v1/([a-z]\d\d-\d{4}|\d{4}\.[a-z0-9._-]+)", doi):
        acl = m[1]
        pdf = f"https://aclanthology.org/{acl[0].upper() + acl[1:] if acl[0].isalpha() else acl}.pdf"
    urls = list(
        dict.fromkeys(
            url
            for url in (pdf, landing, "https://doi.org/" + doi if doi else "")
            if url.startswith("https://")
        )
    )
    return {
        "openalex_id": wid,
        "title": title,
        "year": str(row.get("publication_year") or "")[:4],
        "authors": [
            name
            for a in authors[:12]
            if isinstance(a, dict)
            and isinstance(a.get("author"), dict)
            and (name := clean(a["author"].get("display_name"), 100))
        ],
        "venue": clean(journal.get("display_name"), 180)
        if isinstance(journal, dict)
        else "",
        "doi": doi,
        "url": urls[0] if urls else "https://openalex.org/" + wid,
        "pdf_url": pdf if pdf.startswith("https://") else "",
        "alternate_urls": urls[1:],
        "is_retracted": bool(row.get("is_retracted")),
        "cited_by_count": row.get("cited_by_count", 0),
    }


class OpenAlex:
    """One short-lived client per research turn, bounded even across repeated tool calls."""

    request_timeout: float

    def __init__(self, check, key=None):
        self.check = check
        self._key = key
        self.cache = {}
        self.remaining = 12
        self.blocked = ""

    def request(self, path, **params):
        self.check()
        key = (path, tuple(sorted(params.items())))
        if key in self.cache:
            return self.cache[key]
        if self.blocked or not self.remaining:
            raise IndexUnavailable(
                self.blocked or "已达到本轮 OpenAlex 请求上限，请缩小范围。"
            )
        for attempt in range(2):
            self.check()
            self.remaining -= 1
            try:
                obj = self._get(path, params)
            except (httpx.HTTPError, json.JSONDecodeError, UnicodeError) as exc:
                transient = isinstance(exc, httpx.TransportError) or (
                    isinstance(exc, httpx.HTTPStatusError)
                    and exc.response.status_code in (502, 503, 504)
                )
                if attempt == 0 and transient and self.remaining:
                    for _ in range(6):
                        self.check()
                        time.sleep(0.15)
                    continue
                if isinstance(exc, httpx.TransportError):
                    raise IndexUnavailable(
                        "与 OpenAlex 的网络连接中断，请稍后重试。"
                    ) from None
                raise IndexUnavailable(
                    "OpenAlex 暂时无法返回有效记录，请稍后再试。"
                ) from None
            self.cache[key] = obj
            return obj
        raise IndexUnavailable("OpenAlex 查询暂时不可用。")

    def _get(self, path, params):
        headers = {"Authorization": "Bearer " + self._key} if self._key else {}
        with httpx.stream(
            "GET",
            "https://api.openalex.org/works" + path,
            params={"select": FIELDS, **params},
            headers=headers,
            follow_redirects=False,
            timeout=getattr(self, "request_timeout", 10),
        ) as res:
            if res.status_code == 404:
                raise IndexUnavailable(
                    "OpenAlex 未收录该标识或当前无法匹配，不能据此认定没有引文。"
                )
            if res.status_code in (401, 403, 429):
                self.blocked = (
                    "OpenAlex 请求受限，请稍后再试或配置个人 Key。"
                    if res.status_code == 429
                    else "OpenAlex 拒绝访问，请检查 Key 或访问权限。"
                )
                raise IndexUnavailable(self.blocked)
            res.raise_for_status()
            body = bytearray()
            for block in res.iter_bytes(65536):
                self.check()
                body.extend(block)
                if len(body) > 4_000_000:
                    raise IndexUnavailable("OpenAlex 返回过大，建议减少候选数。")
            obj = json.loads(body)
            if not isinstance(obj, dict):
                raise IndexUnavailable("OpenAlex 响应格式无效。")
        return obj

    def resolve(self, seed):
        value = identifier(seed)
        if value:
            row = normalize(self.request("/" + quote(value, safe=":/")))
            if (
                row
                and (not WORK.fullmatch(value) or row["openalex_id"] == value)
                and (
                    not value.startswith("https://doi.org/")
                    or identifier(row["doi"]) == value
                )
            ):
                return row
            raise IndexUnavailable("OpenAlex 未返回可确认的记录。")
        if (
            len(_identity(seed)) < 2
            or len(seed) > 300
            or re.match(r"^(?:10\.\d+/|[a-z]:|file:|/)", seed, re.I)
            or any(c in seed for c in ("\n", "\r", "://", "@", "\\", "〔网"))
        ):
            raise IndexUnavailable(
                "请提供单篇题名、DOI、arXiv ID、PMID 或 OpenAlex W 编号。"
            )
        rows = self.request("", search=seed.strip(), per_page=6).get("results", [])
        if not isinstance(rows, list):
            raise IndexUnavailable("OpenAlex 未返回有效的题名列表。")
        records = [p for r in rows if (p := normalize(r))]
        hits = [p for p in records if _identity(p["title"]) == _identity(seed)]
        if len(hits) != 1:
            options = " / ".join(
                f"{p['openalex_id']} {p['title'][:90]} ({p['year']})" for p in hits[:3]
            )
            raise IndexUnavailable("题名未唯一匹配，核对后再按标识查询。" + options)
        return hits[0]

    def neighbors(self, wid, direction, limit):
        relation = {"citations": "cites", "references": "cited_by"}[direction]
        data = self.request(
            "", filter=relation + ":" + wid, sort="cited_by_count:desc", per_page=limit
        )
        if not isinstance(data.get("results"), list):
            raise IndexUnavailable("OpenAlex 未返回有效的引用列表。")
        meta = data.get("meta")
        rows = [p for r in data["results"][:limit] if (p := normalize(r))]
        if data["results"] and not rows:
            raise IndexUnavailable("OpenAlex 返回的记录缺少论文标识或题名。")
        return rows, meta.get("count") if isinstance(meta, dict) else None
