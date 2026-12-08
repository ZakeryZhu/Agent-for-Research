"""Attribute a cited page inside a journal issue to its actual article.

Only explicit contents entries corroborated by an article's title page qualify.
The issue editor, bibliography authors and a filename year are never used.
"""

import re
from typing import Any
from .bibliography import YEAR, _page_text, _title_key, _names, _english_name


def issue_articles(pages: list[dict[str, Any]]):
    pages = [dict(p, text=_page_text(p.get("text") or "")) for p in pages]
    front = [p for p in pages if p["page"] <= 4]
    years = set()
    for p in front:
        for line in p["text"].splitlines():
            m = re.fullmatch(
                r"\s*(?:No\.|Issue|Volume|Vol\.)\s*\d+\s*[,]?\s*(?:[A-Za-z]+\s+)?("
                + YEAR
                + r")\s*",
                line,
                re.I,
            )
            if m:
                years.add(m[1])
    if len(years) != 1:
        return []
    entries, starts = [], set()
    for p in front:
        if not re.search(r"(?im)^\s*(?:Contents|目\s*[录錄])\s*$", p["text"]):
            continue
        lines = [l.strip() for l in p["text"].splitlines() if l.strip()]
        for i, line in enumerate(lines):
            m = re.match(r"^(\d{1,3})\s*([^\d].{6,})$", line)
            if not m or int(m[1]) < 1:
                continue
            starts.add(int(m[1]))
            title_lines = [m[2]]
            names = ()
            for j in range(i + 1, min(i + 5, len(lines))):
                value = lines[j]
                if re.match(r"^\d", value):
                    break
                candidates = _names(value)
                if not candidates:
                    people = [
                        v.strip()
                        for v in re.split(r"\s*[,;；]\s*|\s+(?:and|&)\s+", value)
                    ]
                    if people and all(_english_name(n) for n in people):
                        candidates = tuple(people)
                if candidates:
                    names = candidates
                    break
                title_lines.append(value)
            title = " ".join(title_lines)
            if not names or not 8 <= len(_title_key(title)) <= 350:
                continue
            # Contents alone are discovery metadata. Confirm the full title
            # AND all byline names on a body page, using the printed-page label
            # to establish the physical/printed page offset.
            matches = []
            for body in pages:
                if body["page"] <= p["page"]:
                    continue
                body_lines = [l.strip() for l in body["text"].splitlines() if l.strip()]
                header = _title_key("\n".join(body_lines[:18]))
                footer = (
                    re.search(r"(?:^|[\x00-\x1f])(\d{1,4})$", body_lines[-1])
                    if body_lines
                    else None
                )
                if (
                    _title_key(title) in header
                    and all(_title_key(n) in header for n in names)
                    and footer
                    and int(footer[1]) == int(m[1])
                ):
                    matches.append(body)
            if len(matches) == 1:
                body = matches[0]
                entries.append(
                    dict(
                        title=title,
                        authors=list(names),
                        year=next(iter(years)),
                        physical_start=body["page"],
                        printed_start=int(m[1]),
                        evidence=dict(
                            contents_page=p["page"],
                            title_page=body["page"],
                            title_quote="\n".join(body["text"].splitlines()[:18]),
                        ),
                    )
                )
    # Require several corroborated articles. An ordinary book's contents or a
    # bibliography must not turn the book into a collection of unrelated works.
    unique = {r["physical_start"]: r for r in entries}
    if len(unique) < 2:
        return []
    ordered = sorted(unique.values(), key=lambda r: r["physical_start"])
    for entry in ordered:
        # Every contents boundary counts, including an article whose byline
        # could not be parsed. Never stretch the preceding author's ownership
        # across that unrecognized article.
        following = sorted(n for n in starts if n > entry["printed_start"])
        entry["printed_end"] = following[0] - 1 if following else entry["printed_start"]
        entry["physical_end"] = (
            entry["physical_start"] + entry["printed_end"] - entry["printed_start"]
        )
    return ordered
