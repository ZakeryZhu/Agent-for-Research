"""Rank observed reading links without treating promotional PDFs as articles."""

import re
from urllib.parse import unquote, urlsplit


def direct_pdf_url(url):
    """Recognize file URLs, including repository download/content endpoints.

    This is only a transport hint. The browser still validates the response bytes.
    """
    parts = urlsplit(url)
    path = unquote(parts.path)
    return bool(re.search(r"\.pdf(?:/(?:content|download))?/?$", path, re.I)) or bool(
        parts.hostname in {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}
        and re.fullmatch(
            r"/pdf/(?:\d{4}\.\d{4,5}|[a-z.-]+/\d{7})(?:v\d+)?/?", path, re.I
        )
    )


def source_pdf_url(paper, url):
    """OpenAlex may return a download endpoint without a .pdf suffix.

    Only the exact indexed PDF address is a hint. The connected API reader
    still validates the URL, response bytes and article title.
    """
    return direct_pdf_url(url) or bool(
        paper.get("openalex_id") and url and url == paper.get("pdf_url")
    )


def reading_priority(link):
    label = str(link.get("text", "")).strip()
    if re.search(
        r"\bAI\b|AI阅读|参考文献|引用|查重|推荐|广告|related|reference|citation|purchase|购买|^Crossref$",
        label,
        re.I,
    ):
        return 0
    if re.search(r"supplement|appendix|附件|补充材料|目录下载|勘误", label, re.I):
        return 0
    if direct_pdf_url(str(link.get("url") or "")) or re.search(
        r"(?:^|\s)(?:open|read|free|full[ -]?text|download article as)\s+PDF\b|"
        r"^PDF\s*(?:全文|格式|在线|\(|（)|下载\s*PDF|获取\s*PDF",
        label,
        re.I,
    ):
        return 90
    if re.search(
        r"HTML\s*阅读|^HTML$|全文阅读|阅读全文|在线阅读|阅读原文|查看原文|full[ -]?text\s*HTML|read (?:the )?(?:full )?article",
        label,
        re.I,
    ):
        return 100
    if re.search(
        r"PDF\s*(?:下载|阅读)|download\s*(?:the\s*)?PDF|view\s*PDF|^PDF(?:\s*[•·]\s*\d[\d.,]*\s*[KMGT]?B)?$",
        label,
        re.I,
    ):
        return 90
    if re.search(
        r"电子馆藏：|全文|full[ -]?text|full article|view.*publisher|publisher.*(?:version|website)|原版阅读|(?:free |open )?published article from repository",
        label,
        re.I,
    ):
        return 70
    # DOI links are often the only route from a bibliographic index to a publisher.
    if re.search(r"^https://(?:dx\.)?doi\.org/", str(link.get("url", "")), re.I):
        return 60
    return 0


def ordered_links(links):
    return sorted(links, key=reading_priority, reverse=True)
