"""Document-level citation presentation; never changes stored research messages.

Numbers identify publications. Chunk/page receipts remain separate locators, and
online candidates become references only when the answer actually cites them.
"""

from dataclasses import dataclass
import html as html_lib
import re
from urllib.parse import urlsplit
from .bibliography import clean_title
from .answer_style import readable_body

CHUNK_TOKEN = r"(?:(?:doc_[0-9a-f]{16}_)?chunk_\d{4,})"
TOKEN = re.compile(
    rf"(?P<wrapped>〔{CHUNK_TOKEN}〕|\[{CHUNK_TOKEN}\]|【{CHUNK_TOKEN}】)|(?<![A-Za-z0-9_]){CHUNK_TOKEN}(?![A-Za-z0-9_])|〔网\d+〕|\[未核实 Chunk ID\]|〔(?:来源待核对|在线来源待核)〕"
)
SOURCE_LINE = re.compile(r"(?im)^[ \t]*(?:\*\*)?SOURCES[ \t]*:.*$")
BIBLIOGRAPHY_HEADING = re.compile(
    r"(?im)^(?:(?P<marks>#{1,6})[ \t]+)?(?:\*\*)?(?:参考文献|參考文獻|文献(?:清单|目录|列表)|"
    r"references|bibliography)(?:\*\*)?(?:[ \t]*[（(:：].*)?[ \t]*$"
)


def bibliography_ranges(text):
    """Locate an explicit bibliography or a standalone list of book/article entries.

    Preserve all model-written entries and their order. These ranges only hide
    machine locators; they never replace an existing list with retrieved hits.
    """
    ranges = []
    for heading in BIBLIOGRAPHY_HEADING.finditer(text):
        boundary = re.search(
            r"(?m)^#{1," + str(len(heading["marks"] or "#")) + r"}[ \t]+",
            text[heading.end() :],
        )
        end = heading.end() + boundary.start() if boundary else len(text)
        ranges.append((heading.start(), end))
    if ranges:
        return ranges
    # A bibliography-only reply often has no heading (the user requested none).
    # Require multiple bibliographic entries, not an arbitrary numbered argument.
    entries = list(re.finditer(r"(?m)^[ \t]*(?:\d+[.)、]|\[\d+\])[ \t]+", text))
    if len(entries) < 2:
        return []
    prefix = text[: entries[0].start()].strip()
    if prefix and (
        len(prefix) > 200
        or not re.search(r"文献|清单|条目|references|bibliography", prefix, re.I)
        or TOKEN.search(prefix)
    ):
        return []
    bibliographic = 0
    for index, entry in enumerate(entries):
        end = entries[index + 1].start() if index + 1 < len(entries) else len(text)
        body = TOKEN.sub("", text[entry.end() : end]).strip()
        if "\n\n" in body:
            return []
        bibliographic += bool(re.search(r"《[^》]+》|\b(?:18|19|20)\d{2}\b", body))
    return (
        [(entries[0].start(), len(text))]
        if bibliographic >= max(2, len(entries) * 0.6)
        else []
    )


def _plain(value):
    return " ".join(str(value or "").split())


def _md(value):
    return re.sub(r"([\\`*_{}\[\]<>#!|])", r"\\\1", _plain(value))


def _url(value):
    value = str(value or "").strip()
    parts = urlsplit(value)
    return (
        value
        if parts.scheme in {"https", "http"}
        and parts.netloc
        and not any(c in value for c in "<>\r\n")
        else ""
    )


def _authors(value):
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        names = []
        for author in value:
            if isinstance(author, dict):
                first, last = (
                    _plain(author.get("firstName")),
                    _plain(author.get("lastName")),
                )
                full = (
                    last + first
                    if re.search(r"[\u3400-\u9fff]", last + first)
                    else " ".join(filter(None, (first, last)))
                )
                names.append(_plain(author.get("name") or full))
            elif isinstance(author, str):
                names.append(author.strip())
        return ", ".join(filter(None, names))
    return ""


def _author_label(value, title):
    """Use structured family names when available; do not invent missing names."""
    values = value if isinstance(value, list) else [value] if value else []
    names = []
    for author in values:
        if isinstance(author, dict):
            family, given = (
                _plain(author.get("lastName")),
                _plain(author.get("firstName")),
            )
            name = (
                family + given
                if re.search(r"[\u3400-\u9fff]", family + given)
                else family
            )
            name = name or _plain(author.get("name"))
        else:
            name = _plain(author)
            # Keep flattened full names unless initials make abbreviation
            # unambiguous. Family-name particles and corporate names must not
            # be silently discarded; structured metadata is preferred.
            if name and not re.search(r"[\u3400-\u9fff]", name):
                if re.fullmatch(r"[^,]+,\s*(?:[A-Z]\.?\s*)+", name):
                    name = name.split(",", 1)[0]
                elif re.fullmatch(r"(?:[A-Z]\.?\s+)+\S+", name):
                    name = name.split()[-1]
        if name:
            names.append(name)
    if not names:
        return "《" + (title or "题名未记录") + "》"
    chinese = bool(re.search(r"[\u3400-\u9fff]", "".join(names)))
    if len(names) > 2:
        return names[0] + ("等" if chinese else " et al.")
    return ("、" if chinese else " & ").join(names)


def document_id(chunk_id):
    match = re.fullmatch(r"(doc_[0-9a-f]{16})_chunk_\d{4,}", chunk_id or "")
    return match[1] if match else chunk_id


def _expand_grouped_locators(text, refs):
    """Resolve zero-padded shorthand only within an explicitly cited document.

    Models sometimes emit ``chunk_0025、0026``. Only IDs already supplied by
    the source audit may be expanded; ordinary numbers and ambiguous anchors
    are untouched. This affects presentation, never the saved model response.
    """
    known = {ref.get("chunk_id") for ref in refs if ref.get("chunk_id")}
    pattern = re.compile(
        r"(?<![A-Za-z0-9_])("
        + CHUNK_TOKEN
        + r")((?:[ \t]*[,，;；、][ \t]*0\d{3,}(?![A-Za-z0-9_]))+)"
    )

    def expand(match):
        anchor = match[1]
        candidates = [
            cid for cid in known if cid == anchor or cid.endswith("_" + anchor)
        ]
        if len(candidates) != 1 or "_chunk_" not in candidates[0]:
            return match[0]
        prefix = candidates[0].rsplit("_chunk_", 1)[0] + "_chunk_"
        tail = re.sub(
            r"0\d{3,}",
            lambda m: prefix + m[0] if prefix + m[0] in known else m[0],
            match[2],
        )
        return candidates[0] + tail

    return pattern.sub(expand, text)


def _doi(row):
    doi = str(row.get("doi") or row.get("DOI") or "").strip().lower()
    doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi)
    return doi


def _key(row, fallback):
    doi = _doi(row)
    if doi.startswith("10."):
        return "doi:" + doi
    identity = row.get("bibliography_identity")
    if isinstance(identity, str) and identity:
        return "verified:" + identity
    # Shared persistent identifiers are safe to merge. A title alone is not:
    # unrelated works, chapters and translations may have identical titles.
    return fallback


def _author_aliases(value, title=""):
    aliases = {_authors(value), _author_label(value, title)} if value else set()
    values = value if isinstance(value, list) else [value] if value else []
    for author in values:
        if isinstance(author, dict):
            aliases.add(_author_label([author], title))
        else:
            name = _plain(author)
            aliases.add(name)
            # Used only to match a surname the model already explicitly wrote.
            # Never shorten the displayed metadata or corporate names by default.
            if re.fullmatch(
                r"[A-Z][a-z]+(?: [A-Z][a-z]+){1,3}", name
            ) and not re.search(
                r"University|Institute|Research|Council|Association|Organization|Committee|Society|Office|Department|Press|Group|Bank|United|World|National",
                name,
            ):
                aliases.add(name.split()[-1])
    return {a for a in aliases if a}


def _consistent_citation_years(marked, placeholders, citations, prefix):
    """Reconcile only explicit author-date citations linked to verified sources.

    Historical dates and prose are untouched. Multiple works by the same author
    in a sentence are ambiguous, so they produce a diagnostic instead of a guess.
    """
    ph = re.escape(prefix) + r"\d+END"
    aliases = sorted(
        {a for e in citations for a in e["author_aliases"]}, key=len, reverse=True
    )
    if not aliases:
        return marked
    author = "|".join(re.escape(a) for a in aliases)
    pattern = re.compile(
        r"(?<![A-Za-z])(?P<author>"
        + author
        + r")(?P<sep>\s*[（(]\s*|\s*[,，]\s*)(?P<year>(?:18|19|20)\d{2}[a-z]?)(?=\s*[）),，;；])"
    )

    def sentence(match):
        segment = match[0]
        author_dates = list(pattern.finditer(segment))

        def repair(m):
            end = next(
                (n.start() for n in author_dates if n.start() > m.start()), len(segment)
            )
            numbers = {
                placeholders[k][0] for k in re.findall(ph, segment[m.end() : end])
            }
            candidates = [
                citations[n - 1]
                for n in numbers
                if m["author"] in citations[n - 1]["author_aliases"]
            ]
            if not candidates:
                return m[0]
            if len(candidates) != 1:
                for e in candidates:
                    if m["year"] != e.get("year_label"):
                        warning = {
                            "reason": "ambiguous_author_date",
                            "author": m["author"],
                            "written_year": m["year"],
                        }
                        if warning not in e["citation_warnings"]:
                            e["citation_warnings"].append(warning)
                return m[0]
            e = candidates[0]
            if m["year"] == e.get("year_label"):
                return m[0]
            if not e["year_verified"] or e.get("metadata_missing"):
                warning = {
                    "reason": "unverified_author_date",
                    "author": m["author"],
                    "written_year": m["year"],
                }
                if warning not in e["citation_warnings"]:
                    e["citation_warnings"].append(warning)
                return m[0]
            correction = {
                "author": m["author"],
                "from_year": m["year"],
                "to_year": e["year_label"],
            }
            if correction not in e["citation_adjustments"]:
                e["citation_adjustments"].append(correction)
            return m["author"] + m["sep"] + e["year_label"]

        return pattern.sub(repair, segment)

    # Chinese full stops and explicit paragraph boundaries bound attribution.
    # Do not split initials, DOI strings or decimal numbers on a bare period.
    # Some generators put the source immediately after the sentence stop.
    # Attach only adjacent markers, never another sentence's prose.
    trailing = r"(?:[（(]\s*" + ph + r"\s*[）)]|" + ph + r")"
    return re.sub(
        r"[^。！？\n]+(?:[。！？][ \t]*(?:" + trailing + r"[ \t]*)*)?", sentence, marked
    )


def strip_generated_catalogue(text, papers):
    """Recognize only the existing program's trailing, linked candidate list."""
    head, sep, tail = text.rpartition("\n\n### 联网检索结果\n")
    if not sep:
        return text
    known = {p.get("source"): p for p in papers}
    blocks = [b.strip() for b in tail.split("\n\n") if b.strip()]
    matched = 0
    for block in blocks:
        if block.startswith("联网处理提示：") and block == blocks[-1]:
            continue
        match = re.match(r"^- (〔网\d+〕) \[", block)
        paper = known.get(match[1]) if match else None
        if not paper or f"](<{paper.get('url')}>)" not in block or " · **" not in block:
            return text
        matched += 1
    return head if matched else text


@dataclass
class CitationPresentation:
    text: str
    html: str
    citations: list
    chunk_numbers: dict
    unresolved: bool
    numeric: bool = True


def present(
    text, refs, papers=(), *, renderer, style="numeric", append_bibliography=True
):
    """Keep machine locators independent of visible numeric/author-year labels."""
    if style not in {"numeric", "author_year"}:
        raise ValueError("Unsupported citation presentation style")
    text = readable_body(
        SOURCE_LINE.sub("", strip_generated_catalogue(text or "", papers))
    ).strip()
    text = _expand_grouped_locators(text, refs)
    # Auditing may replace an inner locator that was already bracketed. Only
    # unwrap reserved unresolved-source placeholders, preserving their status.
    unknown = r"(?:〔(?:来源待核对|在线来源待核)〕|\[未核实 Chunk ID\])"
    wrappers = re.compile(
        r"〔\s*("
        + unknown
        + r")\s*〕|【\s*("
        + unknown
        + r")\s*】|\[\s*("
        + unknown
        + r")\s*\]"
    )
    while True:
        normalized = wrappers.sub(
            lambda m: next(value for value in m.groups() if value is not None), text
        )
        if normalized == text:
            break
        text = normalized
    bibliography = bibliography_ranges(text)
    by_token = {}
    aliases = {}
    for ref in refs:
        cid = ref.get("chunk_id")
        if not cid:
            continue
        row = dict(ref)
        row["kind"] = "local"
        row["title"] = (
            row.get("title") or row.get("document_name") or row.get("name") or ""
        )
        row["title"] = clean_title(
            row["title"],
            attachment=row.get("itemType") == "attachment",
            authors=row.get("authors", []),
        )
        row["key"] = _key(row, "local:" + document_id(cid))
        by_token[cid] = row
        short = "chunk_" + cid.rsplit("_chunk_", 1)[1] if "_chunk_" in cid else cid
        aliases[short] = None if short in aliases else row
    for paper in papers:
        if not paper.get("source"):
            continue
        by_token[paper["source"]] = dict(
            paper,
            kind="online",
            key=_key(paper, "online:" + (paper.get("url") or paper["source"])),
        )
    by_token.update(
        {token: row for token, row in aliases.items() if token not in by_token}
    )
    citations = []
    entries = {}
    chunk_numbers = {}
    unresolved = False
    # Unique placeholders become clickable links in HTML only. Copy/quote text
    # stays clean numeric prose, not Markdown containing internal routing URLs.
    placeholders = {}
    placeholder_prefix = "ZRACITATIONTOKEN"
    material = text + str(refs) + str(papers)
    while placeholder_prefix in material:
        placeholder_prefix += "X"

    def replace(match):
        nonlocal unresolved
        token = match[0]
        # Replace the complete machine citation marker, not only its ID. Leave
        # prose brackets and parenthetical page locators outside it untouched.
        if match.group("wrapped"):
            token = token[1:-1]
        row = by_token.get(token)
        in_bibliography = any(
            start <= match.start() < end for start, end in bibliography
        )
        if row is None:
            unresolved = True
            return "" if in_bibliography else "〔来源待核对〕"
        entry = entries.get(row["key"])
        if entry is None:
            from .tinyfish import reading_label

            entry = {
                "number": len(citations) + 1,
                "kind": row["kind"],
                "title": row.get("title") or "",
                "authors": _authors(row.get("authors")),
                "year": _plain(row.get("year")),
                "author_data": row.get("authors"),
                "venue": _plain(row.get("venue") or row.get("publicationTitle")),
                "doi": _doi(row),
                "url": _url(row.get("url")),
                "volume": _plain(row.get("volume")),
                "issue": _plain(row.get("issue")),
                "bibliographic_pages": _plain(row.get("bibliographic_pages")),
                "publisher": _plain(row.get("publisher")),
                "place": _plain(row.get("place")),
                "bibliography_provenance": row.get("bibliography_provenance", {}),
                "year_verified": False,
                "author_aliases": [],
                "bibliography_conflicts": [],
                "citation_adjustments": [],
                "citation_warnings": [],
                "reading_label": reading_label(row) if row["kind"] == "online" else "",
                "chunk_ids": [],
                "sources": [],
                "pages": [],
            }
            entries[row["key"]] = entry
            citations.append(entry)
        # The same DOI may arrive first as sparse online metadata and later as
        # a complete Zotero record. Fill missing fields without overwriting
        # established values or guessing from a different publication's title.
        for field in (
            "title",
            "year",
            "volume",
            "issue",
            "bibliographic_pages",
            "publisher",
            "place",
        ):
            if not entry[field] and row.get(field):
                entry[field] = _plain(row[field])
        if not entry["authors"]:
            entry["authors"] = _authors(row.get("authors"))
            entry["author_data"] = row.get("authors")
        entry["author_aliases"] = sorted(
            set(entry["author_aliases"])
            | _author_aliases(row.get("authors"), row.get("title"))
            | {
                a
                for a in row.get("bibliography_author_aliases", [])
                if isinstance(a, str) and a
            }
        )
        provenance = row.get("bibliography_provenance") or {}
        conflicts = row.get("bibliography_conflicts") or []
        if isinstance(conflicts, dict):
            conflicts = list(conflicts)
        if not isinstance(conflicts, list):
            conflicts = []
        entry["bibliography_conflicts"] = sorted(
            set(entry["bibliography_conflicts"])
            | {f for f in conflicts if isinstance(f, str)}
        )
        verified = (
            "year" in (row.get("bibliography_verified_fields") or [])
            or bool((provenance.get("evidence") or {}).get("year"))
            and _plain((provenance.get("fields") or {}).get("year")) == entry["year"]
        )
        if (
            verified
            and "year" not in conflicts
            and _plain(row.get("year")) == entry["year"]
        ):
            entry["year_verified"] = True
        if not entry["venue"]:
            entry["venue"] = _plain(row.get("venue") or row.get("publicationTitle"))
        if not entry["url"]:
            entry["url"] = _url(row.get("url"))
        if not entry["reading_label"] and row["kind"] == "online":
            from .tinyfish import reading_label

            entry["reading_label"] = reading_label(row)
        entry["metadata_missing"] = [
            key for key in ("title", "authors", "year") if not entry[key]
        ]
        number = entry["number"]
        cid = row.get("chunk_id")
        if cid:
            chunk_numbers[cid] = number
            if cid not in entry["chunk_ids"]:
                entry["chunk_ids"].append(cid)
            entry["pages"] = sorted(
                set(entry["pages"])
                | {p for p in row.get("pages", []) if isinstance(p, int) and p > 0}
            )
        if row.get("source") and row["source"] not in entry["sources"]:
            entry["sources"].append(row["source"])
        if in_bibliography:
            return ""  # Locators remain in the source details, not after each book.
        key = f"{placeholder_prefix}{len(placeholders)}END"
        placeholders[key] = (number, cid)
        return key

    marked = TOKEN.sub(replace, text)
    for entry in citations:
        # A later alias must not restore a field already known to conflict.
        for field in entry["bibliography_conflicts"]:
            if field in ("authors", "year"):
                entry[field] = ""
        if "authors" in entry["bibliography_conflicts"]:
            entry["author_data"] = []
        if "year" in entry["bibliography_conflicts"]:
            entry["year_verified"] = False
        entry["metadata_missing"] = [
            key for key in ("title", "authors", "year") if not entry[key]
        ]
    # Coalesce adjacent source markers by publication identity, not author/year
    # text. All chunk IDs, pages and source receipts remain in the detail payload.
    # Explicit page locators and citations separated by prose stay untouched.
    ph = re.escape(placeholder_prefix) + r"\d+END"
    # Unwrap groups containing only machine citations; retain prose brackets.
    group = ph + r"(?:[ \t]*[,，;；、][ \t]*" + ph + r")*"
    for opening, closing in (("〔", "〕"), ("【", "】"), ("[", "]")):
        marked = re.sub(
            re.escape(opening) + r"\s*(" + group + r")\s*" + re.escape(closing),
            r"\1",
            marked,
        )
    unit = r"(?:[（(][ \t]*" + ph + r"[ \t]*[）)]|" + ph + r")"
    cluster = unit + r"(?:[ \t]*(?:[,，;；、][ \t]*)?" + unit + r")+"

    def merge_adjacent(match):
        keys = re.findall(ph, match[0])
        kept, seen = [], set()
        for key in keys:
            number = placeholders[key][0]
            if number not in seen:
                seen.add(number)
                kept.append(key)
        return "；".join(kept) if len(kept) < len(keys) else match[0]

    marked = re.sub(cluster, merge_adjacent, marked)
    if style == "author_year":
        same_year = {}
        for entry in citations:
            entry["author_label"] = _author_label(entry["author_data"], entry["title"])
            year = re.search(r"(?<!\d)\d{4}(?!\d)", entry["year"])
            entry["year_label"] = year[0] if year else ""
            entry["author_aliases"] = sorted(
                set(entry["author_aliases"]) | {entry["author_label"]}
            )
            same_year.setdefault(
                (entry["author_label"], entry["year_label"]), []
            ).append(entry)
        for group in same_year.values():
            if len(group) > 1 and group[0]["year_label"]:
                # Deterministic disambiguation within this answer, not chunk
                # numbering. DOI merging has already combined duplicate works.
                for index, entry in enumerate(
                    sorted(group, key=lambda e: (e["title"], e["doi"], e["url"]))
                ):
                    n, suffix = index, ""
                    while True:
                        suffix = chr(97 + n % 26) + suffix
                        n = n // 26 - 1
                        if n < 0:
                            break
                    entry["year_label"] += suffix
        marked = _consistent_citation_years(
            marked, placeholders, citations, placeholder_prefix
        )
        for entry in citations:
            # Keep known attribution even if one field is absent. A missing
            # year must not erase a real author or make different works share
            # an indistinguishable warning label. Missing fields remain explicit
            # in source details/hover text; never infer them from model prose.
            entry["label"] = entry["author_label"]
            if entry["authors"] and entry["year_label"]:
                entry["label"] += "，" + entry["year_label"]
            fields = {"title": "题名", "authors": "作者", "year": "出版年份"}
            entry["metadata_note"] = (
                "尚未核实" + "、".join(fields[f] for f in entry["metadata_missing"])
                if entry["metadata_missing"]
                else ""
            )
        # Some models write author/year as well as the required machine marker.
        # Collapse only an exact, metadata-verified duplicate in one citation
        # parenthesis. This is citation formatting, never deletion of prose.
        for key, (number, cid) in placeholders.items():
            entry = citations[number - 1]
            names = sorted(
                {entry["author_label"], entry["authors"]}, key=len, reverse=True
            )
            author_pattern = "|".join(re.escape(name) for name in names if name)
            duplicate = (
                r"([（(])\s*(?:"
                + author_pattern
                + r")\s*[,，]\s*"
                + re.escape(entry["year_label"])
                + r"\s*[,，;；]\s*"
                + re.escape(key)
            )
            marked = re.sub(duplicate, lambda m: m[1] + key, marked)
        # A marker already inside a pure citation/page parenthesis needs no
        # second pair. Preserve prose parentheses and every exact page locator.
        contained = set()
        token_pattern = re.escape(placeholder_prefix) + r"\d+END"
        for group in re.finditer(r"[（(]([^()（）]*)[）)]", marked):
            rest = re.sub(token_pattern, "", group[1])
            rest = re.sub(
                r"(?:第\s*)?\d+(?:\s*[–—\-]\s*\d+)?\s*页|\bpp?\.\s*\d+(?:[–—\-]\d+)?",
                "",
                rest,
            )
            if not re.sub(r"[\s,，;；、]", "", rest):
                contained.update(re.findall(token_pattern, group[1]))
        for key in placeholders:
            if key not in contained:
                marked = marked.replace(key, "（" + key + "）")
    else:
        for entry in citations:
            entry["label"] = f"[{entry['number']}]"
    visible = marked
    for key, (number, cid) in placeholders.items():
        visible = visible.replace(key, citations[number - 1]["label"])
    # Unknown local titles remain visibly unidentified rather than guessed from
    # a filename/ID. Keep exact verified locator data in the detail payload.
    if citations and append_bibliography and not bibliography:
        lines = ["## 参考文献"]
        bibliography_entries = (
            citations
            if style == "numeric"
            else sorted(
                citations,
                key=lambda e: (
                    e["author_label"].casefold(),
                    e["year_label"],
                    e["title"],
                ),
            )
        )
        for entry in bibliography_entries:
            publication = ", ".join(
                filter(
                    None, (entry["venue"], entry["year"] if style == "numeric" else "")
                )
            )
            if entry["volume"] or entry["issue"]:
                volume = entry["volume"] + (
                    f"({entry['issue']})" if entry["issue"] else ""
                )
                publication += (", " if publication else "") + volume
            if entry["bibliographic_pages"]:
                publication += (": " if publication else "") + entry[
                    "bibliographic_pages"
                ]
            publisher = ": ".join(filter(None, (entry["place"], entry["publisher"])))
            author = entry["authors"]
            if style == "author_year":
                author = author + (
                    "（" + entry["year_label"] + "）" if entry["year_label"] else ""
                )
            bits = [author, entry["title"] or "题名未记录", publication, publisher]
            if style == "author_year" and entry["metadata_missing"]:
                bits.append("书目信息待核")
            citation = ". ".join(_md(bit) for bit in bits if bit)
            url = (
                _url("https://doi.org/" + entry["doi"])
                if entry["doi"].startswith("10.")
                else entry["url"]
            )
            if url:
                citation += ". " + url
            lines.append(
                (f"[{entry['number']}] " if style == "numeric" else "") + citation
            )
        bibliography = "\n\n" + "\n\n".join(lines)
        marked += bibliography
        visible += bibliography
    html = renderer(marked)
    for key, (number, cid) in placeholders.items():
        locator = (
            f' data-citation-chunk="{cid}"'
            if cid and re.fullmatch(r"doc_[0-9a-f]{16}_chunk_\d{4,}", cid)
            else ""
        )
        entry = citations[number - 1]
        label = html_lib.escape(entry["label"])
        note = entry.get("metadata_note", "")
        tooltip = (
            ' title="'
            + html_lib.escape(
                entry["title"] + ("；" + note if note else ""), quote=True
            )
            + '"'
        )
        html = html.replace(
            key, f'<a href="#zra-cite-{number}"{locator}{tooltip}>{label}</a>'
        )
    for entry in citations:
        entry.pop("author_data", None)
    return CitationPresentation(
        visible,
        html,
        citations,
        chunk_numbers,
        unresolved,
        numeric=(style == "numeric"),
    )
