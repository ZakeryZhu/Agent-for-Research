"""Conservative, evidence-backed front-matter metadata. No model calls."""

import re
import unicodedata
from typing import Any

VERSION = 5
YEAR = r"(?:18|19|20)\d{2}"
THESIS = re.compile(
    r"学位论文|學位論文|學士學位課程|学士学位课程|doctoral dissertation|dissertation for|thesis\s+submitted|submitted[^\n]{0,100}(?:degree|doctor of philosophy)|\bPh\.?D\b",
    re.I,
)


def _page_text(value):
    text = (
        unicodedata.normalize("NFKC", value).replace("\r\n", "\n").replace("\r", "\n")
    )
    # Publication access badges sometimes sit between the title and subtitle.
    # Remove the standalone badge, preserving line positions for byline lookup.
    text = re.sub(r"(?im)(?<!\w)OSID[ \t]*$", "", text)
    return re.sub(r"(?<=[\u3400-\u9fff])[ \t]+(?=[\u3400-\u9fff])", "", text)


def _title_end(lines, hint):
    """Locate a complete front-matter title, including wrapped title lines."""
    for start in range(min(100, len(lines))):
        for end in range(start + 1, min(start + 5, len(lines)) + 1):
            if _title_key("".join(lines[start:end])) == hint:
                return end
    return None


def _byline_names(value):
    """Read a bounded byline, retaining author separators before OCR cleanup."""
    value = re.sub(r"^[□■●◆◎※\s]+", "", value)
    value = re.split(r"[（(]", value, 1)[0]
    value = re.split(
        r"\s{2,}(?=[\u3400-\u9fff]{2,15}(?:大学|學院|学院|研究))", value, 1
    )[0]
    value = re.sub(r"[\d⁰¹²³⁴⁵⁶⁷⁸⁹*†‡]+(?:\s*,\s*\d+)*", ";", value)
    result = []
    for part in re.split(r"[,，、;；]", value):
        words = part.split()
        if not words:
            continue
        # "张 艳 朱晓玲" retains the two authors; do not join two complete names.
        pending = ""
        pieces = []
        for word in words:
            if re.search(r"大学|学院|學院|研究所|研究院", word):
                break
            if len(word) == 1:
                pending += word
            else:
                if pending:
                    pieces.append(pending)
                    pending = ""
                pieces.append(word)
        if pending:
            pieces.append(pending)
        for piece in pieces:
            names = _names(piece)
            if not names:
                return ()
            result.extend(names)
    return tuple(result)


def _english_name(value):
    words = value.split()
    if not 2 <= len(words) <= 7 or re.search(
        r"\b(?:university|department|school|thesis|faculty|degree|philosophy|abstract|submitted|copyright)\b",
        value,
        re.I,
    ):
        return None
    if all(
        re.fullmatch(r"[A-ZÀ-Þ][\wÀ-ÿ’'\-.]*|(?:de|van|von|da|del|der|la|le)", word)
        for word in words
    ):
        return value
    return None


def _thesis_page(text, hint):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    end = _title_end(lines, hint)
    # A thesis title mentioned inside an abstract or a reference does not turn
    # that page into a degree cover. Degree identification belongs to the header.
    front = re.split(
        r"(?im)^\s*(?:abstract|摘\s*要|提要|参考文献|參考文獻)\s*[:：]?", text, 1
    )[0]
    return end is not None and bool(THESIS.search(front))


def _title_key(value):
    return "".join(
        c
        for c in unicodedata.normalize("NFKC", value).casefold()
        if not c.isspace() and not unicodedata.category(c).startswith("P")
    )


def _names(value):
    value = re.sub(r"^\s*[（(\[][^()（）\[\]]{1,8}[）)\]]\s*", "", value).strip()
    names = [n.strip() for n in re.split(r"[,，、;；]", value)]
    if names and all(
        re.fullmatch(r"[\u3400-\u9fff]{2,4}|[\u3400-\u9fff]+[·‧][\u3400-\u9fff·‧]+", n)
        for n in names
    ):
        return tuple(names)
    return ()


def clean_title(title, *, attachment=False, authors=()):
    """Remove recognizable filename packaging, never use it to guess authors."""
    title = str(title or "").strip()
    packaged = bool(re.search(r"\.pdf$|z-lib(?:rary)?\.|1lib\.", title, re.I))
    if not (attachment or packaged):
        return title
    title = re.sub(r"\.pdf$", "", title, flags=re.I)
    # Only site-only download suffixes, not arbitrary parenthetical subtitles.
    title = re.sub(
        r"\s*[（(](?:\s*(?:z-library|z-lib|1lib)\.[\w.-]+\s*[,，]?)+[）)]",
        "",
        title,
        flags=re.I,
    )
    names = (
        [a for a in authors if isinstance(a, str)] if isinstance(authors, list) else []
    )

    def strip_package(match):
        value = match[1]
        if re.search(
            r"\bauthor\b|[\u3400-\u9fff](?:编著|著|编)(?:\s*[,，]|\s*$)", value, re.I
        ):
            return ""
        if value.strip() in names or _names(value) and list(_names(value)) == names:
            return ""
        return match[0]

    title = re.sub(r"\s*[（(]([^()（）]*)[）)]\s*$", strip_package, title)
    title = re.sub(r"_[\u3400-\u9fff]{2,4}$", "", title)
    return title.strip() or "题名未记录"


def _repository_record(pages):
    """Read a labelled repository cover, independently of the download filename.

    A degree category, title/byline and explicit award field must coexist on
    the first two pages. Download/copyright/acceptance dates are not award years.
    This is a document-local record, not a lookup by a loosely matching title.
    """
    records = []
    for page in pages:
        if page["page"] > 2:
            continue
        text = page["text"]
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        for i, line in enumerate(lines):
            if not re.fullmatch(
                r"(?:doctoral|master[’\']?s?|bachelor[’\']?s?)\s+(?:thesis|dissertation)",
                line,
                re.I,
            ):
                continue
            end = next(
                (
                    j
                    for j in range(i + 2, min(i + 9, len(lines)))
                    if re.match(r"^Date of Award\s*:", lines[j], re.I)
                ),
                None,
            )
            if end is None:
                continue
            names = _names(lines[end - 1]) or (
                (_english_name(lines[end - 1]),)
                if _english_name(lines[end - 1])
                else ()
            )
            title = " ".join(lines[i + 1 : end - 1])
            date = " ".join(lines[end : min(end + 2, len(lines))])
            years = set(re.findall(r"(?<!\d)" + YEAR + r"(?!\d)", date))
            if names and 8 <= len(_title_key(title)) <= 400 and len(years) == 1:
                records.append(
                    dict(
                        title=title,
                        authors=names,
                        year=next(iter(years)),
                        page=page,
                        quote="\n".join(lines[i : end + 2]),
                    )
                )
    return records


def _recommended_citation(pages):
    """A publisher-supplied citation cover may differ from the PDF filename.

    Require the quoted article title on the following body page too, so a
    citation example or a cited book cannot become this article's metadata.
    """
    records = []
    for page in pages:
        if page["page"] > 2:
            continue
        text = page["text"]
        m = re.search(
            r"To cite this article\s*:\s*([^\n]+?)\.\s*[“\"](.+?)[”\"]\s*(.+)",
            text,
            re.I | re.S,
        )
        if not m:
            continue
        name, title, tail = m[1].strip(), " ".join(m[2].split()).rstrip("."), m[3]
        person = re.fullmatch(r"([^,]+),\s*([^,]+)", name)
        if not person or not _english_name(person[2] + " " + person[1]):
            continue
        year = re.search(
            r"\((?:[A-Za-z]+\s+)?(" + YEAR + r")\)\s*:\s*\d+\s*[-–—]\s*\d+", tail
        )
        if not year or not any(
            p["page"] == page["page"] + 1
            and _title_key(title) in _title_key(p["text"][:1200])
            for p in pages
        ):
            continue
        records.append(
            dict(
                title=title,
                authors=(person[2] + " " + person[1],),
                year=year[1],
                page=page,
                quote=m[0],
            )
        )
    return records


def extract_frontmatter(pages: list[dict[str, Any]], title):
    """Return only explicit author/year evidence associated with this work.

    Pages contain physical page numbers and native/OCR text. Edition information
    takes precedence over CIP; a printing date and a date in prose never qualify.
    Conflicting equally ranked dates remain unresolved for later verification.
    """
    dates, authors, titles = [], [], []
    hint = _title_key(title)
    pages = sorted(
        (
            dict(
                p,
                text=_page_text(p["text"]),
                raw_text=re.sub(
                    r"(?im)(?<!\w)OSID[ \t]*$",
                    "",
                    unicodedata.normalize("NFKC", p["text"]).replace("\r", "\n"),
                ),
            )
            for p in pages
        ),
        key=lambda p: p["page"],
    )
    repository = _repository_record(pages) + _recommended_citation(pages)
    if repository and len({_title_key(r["title"]) for r in repository}) == 1:
        # A repository cover belongs to this exact PDF. It supplies its title
        # even when the attachment is an opaque identifier or a stale filename.
        title = repository[0]["title"]
        hint = _title_key(title)
    title_seen = bool(
        hint and len(hint) >= 4 and any(hint in _title_key(p["text"]) for p in pages)
    )
    if not title_seen:
        return {
            "fields": {},
            "evidence": {},
            "conflicts": {},
            "reason": "title_not_verified",
        }

    def candidate(target, value, page, quote, kind, priority=0):
        target.append(
            dict(
                value=value,
                page=page["page"],
                text=quote.strip(),
                method=page.get("method", "page_text"),
                kind=kind,
                priority=priority,
            )
        )

    for record in repository:
        candidate(
            titles,
            record["title"],
            record["page"],
            record["quote"],
            "repository_title",
            6,
        )
        candidate(
            authors,
            record["authors"],
            record["page"],
            record["quote"],
            "repository_author",
            6,
        )
        date_kind = (
            "repository_award_year"
            if "Date of Award" in record["quote"]
            else "publisher_recommended_citation"
        )
        candidate(dates, record["year"], record["page"], record["quote"], date_kind, 6)

    thesis_cover = any(p["page"] <= 4 and _thesis_page(p["text"], hint) for p in pages)
    for page in pages:
        text = page["text"]
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        raw_lines = [
            line.strip() for line in page["raw_text"].splitlines() if line.strip()
        ]
        same_title = hint in _title_key(text)
        thesis = same_title and page["page"] <= 4 and _thesis_page(text, hint)
        copyright_page = bool(
            re.search(r"图书在版编目|出版发行|ISBN|all rights reserved", text, re.I)
        )
        if thesis:
            for m in re.finditer(
                r"(?:学位申请人|學位申請人|作者姓名|研究生姓名|研究生|作者|學生|学生)\s*[:：]\s*([\u3400-\u9fff]{2,4})(?![\u3400-\u9fff])",
                text,
            ):
                candidate(authors, (m[1],), page, m[0], "thesis_author", 3)
            for m in re.finditer(
                rf"(?m)^\s*({YEAR})\s*年\s*\d{{1,2}}\s*月(?:\s*\d{{1,2}}\s*日)?\s*$",
                text,
            ):
                candidate(dates, m[1], page, m[0], "thesis_date", 4)
            for m in re.finditer(rf"({YEAR})\s*届[^\n]{{0,16}}学位论文", text):
                candidate(dates, m[1], page, m[0], "thesis_cohort", 2)
            # A bare year on an identified degree cover is a publication date;
            # a bare year in an abstract, bibliography or another page is not.
            for m in re.finditer(rf"(?m)^[ \t]*({YEAR})[ \t]*$", text):
                candidate(dates, m[1], page, m[0], "thesis_cover_year", 3)
            end = _title_end(lines, hint)
            if end is not None and end < len(lines):
                name = _english_name(lines[end])
                if name:
                    candidate(
                        authors, (name,), page, lines[end], "thesis_cover_author", 3
                    )
            for m in re.finditer(
                r"(?im)^\s*(?:submitted\s+by|by)[ \t]*:?[ \t]*(?:\n[ \t]*)?([^\n]+)",
                text,
            ):
                name = _english_name(m[1].strip())
                if name:
                    candidate(authors, (name,), page, m[0], "thesis_labelled_author", 3)
            for m in re.finditer(
                rf"(?im)^\s*(?:in\s+)?(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)[., ]+({YEAR})\s*$",
                text,
            ):
                candidate(dates, m[1], page, m[0], "thesis_month_year", 3)
        # Chinese degree covers may identify an academic year only. Do not
        # convert that range to a publication year: an explicit dated author
        # signature on nearby front matter supplies the actual submission year.
        if thesis_cover and page["page"] <= 8:
            known_authors = {name for item in authors for name in item["value"]}
            signed = any(
                re.search(
                    r"(?:學生|学生|作者)\s*[:：]\s*"
                    + re.escape(name)
                    + r"(?![\u3400-\u9fff])",
                    text,
                )
                for name in known_authors
            )
            if signed or thesis:
                for m in re.finditer(
                    rf"(?m)^[ \t]*(?:日期|提交日期|完成日期|Date)\s*[:：]\s*({YEAR})\s*年\s*\d{{1,2}}\s*月(?:\s*\d{{1,2}}\s*日)?[ \t]*$",
                    text,
                    re.I,
                ):
                    candidate(dates, m[1], page, m[0], "thesis_signed_date", 3)
            if thesis:
                numerals = str.maketrans("零〇一二三四五六七八九", "00123456789")
                for m in re.finditer(
                    r"(?m)^[ \t]*([二一][〇零一二三四五六七八九]{3})年[一二三四五六七八九十]{1,3}月(?:[一二三四五六七八九十]{1,3}日)?[ \t]*$",
                    text,
                ):
                    candidate(
                        dates,
                        m[1].translate(numerals),
                        page,
                        m[0],
                        "thesis_chinese_date",
                        3,
                    )
        if same_title and page["page"] <= 4:
            end = _title_end(lines, hint)
            if end is not None:
                following = lines[end : end + 5]
                # Only a journal-like title/byline/abstract layout qualifies;
                # arbitrary short prose immediately below a book title does not.
                article_layout = bool(
                    re.search(
                        r"摘\s*要|提要|Abstract|作者简介|作者簡介",
                        "\n".join(following[1:]),
                        re.I,
                    )
                )
                journal_layout = bool(
                    re.search(
                        r"文章编号|Journal|\b(?:19|20)\d{2}\s*年\s*第\s*\d+期|^[\u3400-\u9fff ]{2,20}\s+(?:19|20)\d{2}\.\d{1,2}\s*$",
                        text,
                        re.I | re.M,
                    )
                )
                if following and (article_layout or journal_layout):
                    byline = raw_lines[end]
                    # A coauthor may wrap onto a line starting with a separator.
                    if end + 1 < len(raw_lines) and re.match(
                        r"^[,，、;；]", raw_lines[end + 1]
                    ):
                        byline += raw_lines[end + 1]
                    names = _byline_names(byline)
                    if names:
                        candidate(
                            authors, names, page, byline, "article_title_byline", 3
                        )
                if following:
                    m = re.fullmatch(r"(?:文|撰文)\s*[/／:]\s*(.+)", following[0])
                    if m and _names(m[1]):
                        candidate(
                            authors,
                            _names(m[1]),
                            page,
                            following[0],
                            "article_labelled_byline",
                            4,
                        )
                    m = re.fullmatch(r"(.+?)\s*(?:著|撰)\s+(.+?)\s*译", raw_lines[end])
                    if m and _byline_names(m[1]):
                        candidate(
                            authors,
                            _byline_names(m[1]),
                            page,
                            raw_lines[end],
                            "translated_article_author",
                            4,
                        )
                # PDF extraction order can put the byline immediately before
                # the title. Require the complete title, not a short phrase.
                for start in range(end):
                    if _title_key("".join(lines[start:end])) == hint and start:
                        names = _byline_names(raw_lines[start - 1])
                        if (
                            names
                            and not any(v["page"] == page["page"] for v in authors)
                            and (
                                journal_layout
                                or re.search(r"期\s*$", "\n".join(lines[:3]))
                            )
                        ):
                            candidate(
                                authors,
                                names,
                                page,
                                raw_lines[start - 1],
                                "article_title_byline",
                                3,
                            )
                        break
            # Explicit author biographies survive layouts that extract the
            # title/byline after the abstract, or put affiliations on the byline.
            bio = re.search(
                r"(?:作者简介|作者簡介)\s*\]?\s*[:：]?\s*([^\n]+(?:\n[^\n]{1,100})?)",
                text,
            )
            if bio:
                names = []
                for part in re.split(r"[;；]", bio[1]):
                    m = re.match(r"\s*([\u3400-\u9fff]{2,4})\s*[,，(（]", part)
                    if m:
                        names.append(m[1])
                if names:
                    candidate(
                        authors,
                        tuple(names),
                        page,
                        bio[0],
                        "article_author_biography",
                        3,
                    )
            # A symbol-linked author biography can identify an otherwise
            # displaced byline, without treating arbitrary short prose as names.
            if page["page"] == 1:
                for m in re.finditer(
                    r"(?m)^[ \t]*([※*†‡])[ \t]*\n(?:[※*†‡][ \t]*\n)*([^\n]+)",
                    "\n".join(raw_lines[:8]),
                ):
                    names = _byline_names(m[2])
                    linked = any(
                        re.search(
                            r"(?:作者简介|作者簡介)\s*[:：]?\s*" + re.escape(m[1]),
                            p["text"],
                        )
                        for p in pages
                    )
                    if names and linked:
                        candidate(
                            authors, names, page, m[0], "linked_author_biography", 3
                        )
        if same_title and (copyright_page or page["page"] <= 4):
            for m in re.finditer(
                r"(?m)^\s*([\u3400-\u9fff](?:[ \t\r\n]*[\u3400-\u9fff]){1,3})\s*(?:著|编著)\s*$",
                text,
            ):
                candidate(
                    authors,
                    (re.sub(r"\s+", "", m[1]),),
                    page,
                    m[0],
                    "title_page_author",
                    3,
                )
            # CIP line: actual title / author 著. Do not read names from filenames.
            for m in re.finditer(
                re.escape(title) + r"\s*[/／]\s*([^\n.。]{2,40}?)(?:著|编著)", text
            ):
                if _names(m[1]):
                    candidate(authors, _names(m[1]), page, m[0], "cip_author", 4)
            for m in re.finditer(r"(?m)^作者\s*[:：]\s*([^\n]+)$", text):
                if _names(m[1]):
                    candidate(authors, _names(m[1]), page, m[0], "copyright_author", 4)
            for m in re.finditer(r"(?m)^书名\s*[:：]\s*([^\n]+)$", text):
                if _title_key(m[1]) == hint:
                    candidate(titles, m[1].strip(), page, m[0], "copyright_title", 4)
        # Journal headers identify publication years; received/accepted dates,
        # birthdays in author bios and dates in abstracts never match this path.
        if (
            same_title
            and page["page"] <= 2
            and re.search(r"学报|Journal|期刊", text[:500], re.I)
        ):
            for m in re.finditer(rf"({YEAR})\s*年第\s*\d+\s*期", text[:250]):
                candidate(dates, m[1], page, m[0], "journal_issue", 4)
        # Article title and publication masthead often occupy different pages.
        # Inspect only short header lines in the first four physical pages and
        # require an issue/date masthead; never scan body years or citations.
        if page["page"] <= 4 and not thesis_cover:
            for line in dict.fromkeys(lines[:4] + lines[-8:]):
                is_header = line in lines[:4]
                line = re.sub(r"\s+DOI\s*[:：].*$", "", line, flags=re.I)
                if len(line) > 130 or re.search(
                    r"参考文献|參考文獻|收稿|接受|修订|修訂|引用|参见|參見|转引|轉引|http|doi|\[\d+\]",
                    line,
                    re.I,
                ):
                    continue
                m = re.fullmatch(
                    rf"[^。!?！？;；:：]{{0,60}}?\b({YEAR})\s*年\s*(?:第\s*)?\d+\s*期(?:\s*[^。!?！？;；:：]{{0,40}})?",
                    line,
                )
                journal = re.sub(
                    rf"{YEAR}\s*年\s*(?:第\s*)?\d+\s*期|总第\s*\d+\s*期", "", line
                )
                if m and (
                    is_header or re.search(r"[\u3400-\u9fffA-Za-z]{2,}", journal)
                ):
                    candidate(dates, m[1], page, line, "journal_masthead", 4)
                m = re.fullmatch(
                    rf"({YEAR})/(?:0?[1-9]|1[0-2])[·•][\u3400-\u9fff]{{2,16}}(?:[·•][\u3400-\u9fff]{{2,12}})?",
                    line,
                )
                if m:
                    candidate(dates, m[1], page, line, "journal_footer", 4)
                m = re.fullmatch(r"([\u3400-\u9fff、,， ]{2,30})[·•](.+)", line)
                if m and _title_key(m[2]) == hint and _names(m[1]):
                    candidate(
                        authors, _names(m[1]), page, line, "journal_running_byline", 4
                    )
                m = re.fullmatch(
                    rf"[\u3400-\u9fffA-Za-z ]{{2,50}}\s+({YEAR})[.]\s*(?:0?[1-9]|1[0-2])",
                    line,
                )
                if m:
                    candidate(dates, m[1], page, line, "journal_masthead", 4)
                m = re.match(rf"^({YEAR})\s*年\s*\d{{1,2}}\s*月(?:\s|$)", line)
                if m and re.search(
                    r"学报|學報|Journal|Vol\.|No\.", "\n".join(lines[:7]), re.I
                ):
                    candidate(dates, m[1], page, line, "journal_month_header", 4)
                m = re.fullmatch(
                    rf"({YEAR})[./-](?:0?[1-9]|1[0-2])\s*[|｜]\s*[A-Za-z][A-Za-z &-]{{3,65}}(?:\s+\d+)?",
                    line,
                )
                if m:
                    candidate(dates, m[1], page, line, "journal_masthead", 4)
            if same_title:
                # Chinese journal article identifiers explicitly encode the
                # publication year after ISSN. They are not DOI-year guesses.
                for m in re.finditer(
                    rf"文章编号\s*[\]:：]?\s*\d{{4}}\s*[-—]\s*[\dXx]{{4}}\s*[-—]?\s*\(\s*({YEAR})\s*\)\s*\d{{1,2}}\s*[-—]",
                    text[:7000],
                ):
                    candidate(dates, m[1], page, m[0], "journal_article_identifier", 4)
        if same_title and page["page"] <= 4:
            for m in re.finditer(
                r"(?m)^第\s*\d+\s*期[ \t]*([^:\n]{2,40}):\s*([^\n]+)$", text
            ):
                if _title_key(m[2]) == hint and _names(m[1]):
                    candidate(authors, _names(m[1]), page, m[0], "journal_byline", 4)
                    candidate(titles, m[2].strip(), page, m[0], "journal_title", 4)
        if copyright_page:
            for m in re.finditer(
                rf"({YEAR})\s*年\s*\d{{1,2}}\s*月\s*第\s*([一二三四五六七八九十\d]+)\s*版",
                text,
            ):
                before = text[max(0, text.rfind("\n", 0, m.start()) + 1) : m.start()]
                if re.search(r"原版|原著|原书", before):
                    continue
                candidate(dates, m[1], page, m[0], "edition_date", 4)
            for m in re.finditer(rf"出版社\s*[,，:]\s*({YEAR})(?!\d)", text):
                if same_title and "在版编目" in text:
                    candidate(dates, m[1], page, m[0], "cip_publication", 2)
            for m in re.finditer(
                rf"(?im)^\s*((?:this edition|first|originally)?\s*published[^\n]{{0,100}}?\b({YEAR})\b[^\n]*)$",
                text,
            ):
                if re.search(r"originally|original edition|reprint", m[1], re.I):
                    continue
                candidate(
                    dates,
                    m[2],
                    page,
                    m[1],
                    "publication_statement",
                    4 if "this edition" in m[1].lower() else 3,
                )

    fields, evidence, conflicts = {}, {}, {}
    for name, values in [("year", dates), ("authors", authors), ("title", titles)]:
        if not values:
            continue
        best = max(v["priority"] for v in values)
        top = [v for v in values if v["priority"] == best]
        unique = {v["value"] for v in top}
        if name == "authors" and len(unique) > 1:
            # An author biography may be truncated after the first coauthor.
            # Only an actual complete byline can resolve this subset conflict.
            complete = [
                v
                for v in top
                if v["kind"] == "article_title_byline"
                and all(set(other["value"]) <= set(v["value"]) for other in top)
            ]
            if complete:
                top, unique = complete, {v["value"] for v in complete}
        if len(unique) == 1:
            fields[name] = (
                list(top[0]["value"]) if name == "authors" else top[0]["value"]
            )
            evidence[name] = top
        else:
            conflicts[name] = top
    for collection in (evidence, conflicts):
        for values in collection.values():
            for value in values:
                if isinstance(value["value"], tuple):
                    value["value"] = list(value["value"])
    return {
        "fields": fields,
        "evidence": evidence,
        "conflicts": conflicts,
        "reason": "verified_frontmatter" if fields else "no_unambiguous_fields",
    }
