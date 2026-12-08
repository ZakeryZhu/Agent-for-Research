"""Locate one article inside a fetched issue/collection before excerpt budgets apply."""

import re
import unicodedata


VERSION = 2
_ABSTRACT = re.compile(
    r"(?im)^\s*(?:>[ \t]*)?(?:#{1,6}\s*)?(?:\*\*)?(?:abstract|摘\s*要)\b[^\S\n]*[:：]?(?:\*\*)?"
)
_INTRO = re.compile(
    r"(?im)^\s*(?:#{1,6}\s*)?(?:1[.．]?\s*)?(?:introduction|引\s*言|绪\s*论)\b"
)
_BACK = re.compile(
    r"(?im)^\s*(?:#{1,6}\s*)?(?:references|bibliography|参考文献)\s*[:：]?\s*$"
)


def identity(value):
    return "".join(
        c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum()
    )


def _indexed(text):
    chars, offsets = [], []
    for offset, char in enumerate(text):
        for normalized in unicodedata.normalize("NFKC", char).casefold():
            if normalized.isalnum():
                chars.append(normalized)
                offsets.append(offset)
    return "".join(chars), offsets


def _end(text, start, title_end):
    """Stop at this article's back matter or the next article's abstract block."""
    back = _BACK.search(text, title_end)
    end = back.start() if back else len(text)
    abstracts = list(_ABSTRACT.finditer(text, title_end, end))
    # A second abstract in a different language may still belong to this paper.
    # A new abstract after the introduction/body belongs to the next article.
    intro = _INTRO.search(text, title_end, end)
    for abstract in abstracts:
        if not intro or abstract.start() < intro.end() + 300:
            continue
        prefix = text[max(start, abstract.start() - 1600) : abstract.start()]
        headings = list(re.finditer(r"(?m)^#{1,2}\s+[^\n]+", prefix))
        if headings:
            end = min(end, max(start, abstract.start() - 1600) + headings[-1].start())
        else:
            blocks = list(re.finditer(r"\S[\s\S]*?(?=\n\s*\n|\Z)", prefix))
            # The short title/author blocks immediately preceding the next abstract.
            short = []
            for block in reversed(blocks):
                if len(block[0]) > 350 or len(short) == 3:
                    break
                short.append(block)
            end = min(
                end,
                max(start, abstract.start() - 1600)
                + (short[-1].start() if short else len(prefix)),
            )
        break
    return max(title_end, end)


def locate(paper, record, choice=0):
    """Return source offsets plus bounded ambiguity hints; never fabricate text."""
    text = record.get("text", "").replace("\r\n", "\n").replace("\r", "\n")
    title = str(paper.get("title", ""))
    # Search indexes sometimes append a repository's download/version suffix.
    title = re.sub(
        r"[_ ]\d{4}\s*\((?:final proofs?|accepted manuscript)\)\s*$",
        "",
        title,
        flags=re.I,
    )
    wanted = identity(title)
    if not wanted or not text.strip():
        return {"status": "no_text_returned", "candidates": []}
    normalized, offsets = _indexed(text)
    matches, cursor = [], 0
    while (position := normalized.find(wanted, cursor)) >= 0:
        cursor = position + len(wanted)
        start, stop = offsets[position], offsets[cursor - 1] + 1
        line = text.rfind("\n", 0, start) + 1
        if re.fullmatch(r"\s*\d{1,4}\s*", text[line:start]):
            continue  # Issue contents can prefix rather than suffix the printed page.
        prefix = text[line:start].strip(" #*_[（(0123456789.．\t")
        prefix = re.sub(r"(?i)^(?:title|题名)\s*[:：]\s*$", "", prefix)
        suffix = text[
            stop : text.find("\n", stop) if "\n" in text[stop:] else len(text)
        ].strip()
        if prefix or re.match(r"^(?:\.{2,}|[.…·\s]*\d{1,4}\s*$)", suffix):
            continue  # A citation/prose mention or a table-of-contents page number.
        tail = text[stop : stop + 6500]
        abstract, intro = _ABSTRACT.search(tail), _INTRO.search(tail)
        near_abstract = bool(abstract and abstract.start() < 2500)
        near_intro = bool(intro and intro.start() < 6000)
        lead_end = (
            abstract.start()
            if near_abstract and abstract
            else min(intro.start(), 1600)
            if near_intro and intro
            else 1000
        )
        lead = identity(tail[:lead_end])
        surnames = [
            identity(str(author).split()[-1])
            for author in paper.get("authors", [])
            if str(author).split()
        ]
        author_match = any(len(name) > 2 and name in lead for name in surnames)
        intervening = re.search(r"(?m)^#{1,2}\s+[^\n]+", tail[:lead_end])
        if intervening and not re.match(
            r"(?i)^#{1,2}\s*(?:abstract|摘要)", intervening[0]
        ):
            continue
        if not (
            near_abstract
            or near_intro
            or (line < 1400 and wanted in identity(record.get("title", "")))
        ):
            continue
        score = 4 * author_match + 3 * near_abstract + 2 * near_intro
        matches.append(
            {
                "start": line,
                "title_end": stop,
                "score": score,
                "preview": " ".join(text[line : stop + 400].split())[:600],
            }
        )
    if not matches:
        # Single-article landing pages may expose the title only as metadata.
        first_heading = re.search(r"(?m)^#\s+([^\n]+)", text[:2000])
        other_title = bool(
            first_heading
            and identity(first_heading[1]) != wanted
            and not re.match(
                r"(?i)^(?:abstract|introduction|摘要|引言)\b", first_heading[1]
            )
        )
        if (
            wanted in identity(record.get("title", ""))
            and len(text) < 80000
            and not other_title
        ):
            return {
                "status": "located",
                "text": text,
                "start": 0,
                "end": len(text),
                "method": "page_title",
            }
        return {"status": "paper_identity_not_confirmed", "candidates": []}
    matches.sort(key=lambda item: (-item["score"], item["start"]))
    candidates = [
        {"location": n + 1, "offset": m["start"], "preview": m["preview"]}
        for n, m in enumerate(matches[:5])
    ]
    if choice:
        if not 1 <= choice <= len(candidates):
            raise ValueError("请使用该来源返回的 location 编号。")
        selected = matches[choice - 1]
    elif len(matches) > 1 and matches[0]["score"] == matches[1]["score"]:
        return {"status": "article_location_ambiguous", "candidates": candidates}
    else:
        selected = matches[0]
    end = _end(text, selected["start"], selected["title_end"])
    return {
        "status": "located",
        "text": text[selected["start"] : end],
        "start": selected["start"],
        "end": end,
        "method": "full_document_title",
        "candidates": candidates,
    }
