"""Rank observed reading links without treating promotional PDFs as articles."""

import re


def reading_priority(link):
    label = str(link.get("text", "")).strip()
    if re.search(
        r"\bAI\b|AI阅读|参考文献|引用|查重|推荐|广告|related|reference|citation|purchase|购买|^Crossref$",
        label,
        re.I,
    ):
        return 0
    if re.search(
        r"HTML\s*阅读|全文阅读|阅读全文|full[ -]?text\s*HTML|read (?:the )?(?:full )?article",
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
