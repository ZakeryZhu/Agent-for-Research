"""Locate citation anchors in full text and verify short, verbatim model quotations."""

import re
from .tinyfish import _identity, same_paper


def _flat(text):
    return " ".join(text.split())


# Some readers preserve headings, others flatten an entire PDF page to one line.
_HEADING = r"(?:\d+\.?\s+)?(?:references|bibliography|参考文献)"
_BIBLIOGRAPHY = re.compile(
    r"(?m)(?i:^\s*" + _HEADING + r"\s*(?=\n|$))"
    r"|(?:^|\s)(?:\d+\.?\s+)?(?:References|REFERENCES|Bibliography|BIBLIOGRAPHY|参考文献)\s+(?=\[\d+\]|\d+\. |[A-Z][a-zA-Z'-]+[ ,]|[\u4e00-\u9fff])"
)


def _page_text(page):
    return page.get("heading", "") + "\n" + page["text"]


def _numbered_reference(pages, paper):
    # Only trust a bracket number in the actual bibliography, never a year in the body.
    body = "\n".join(_page_text(p) for p in pages)
    header = re.search(
        r"(?im)(?:^|\s)(?:\d+[.]?\s+)?(?:references|bibliography|参考文献)\s*(?=\[?\d{1,4}[\].])",
        body,
    )
    if not header:
        return None
    tail = body[header.end() :]
    entries = re.split(r"(?:^|\s)(?:\[|(?=\d{1,4}\.\s))(\d{1,4})(?:\]|\.)\s*", tail)
    title = _identity(paper["title"])
    doi = paper.get("doi")
    for n, text in zip(entries[1::2], entries[2::2]):
        if (doi and re.search(re.escape(doi) + r"(?![\w/-])", text[:1400], re.I)) or (
            len(title) >= 9 and title in _identity(text[:1400])
        ):
            return int(n)
    return None


def _edition_years(pages, target, surname, year):
    """The bibliography may name a preprint instead of the indexed edition."""
    if not year.isdigit():
        return []
    body = "\n".join(_page_text(p) for p in pages)
    heading = _BIBLIOGRAPHY.search(body)
    if not heading:
        return [year]
    tail = _flat(body[heading.end() :])
    # Match the full normalized title, tolerating hyphenation in PDF text.
    title = _identity(target["title"])
    if len(title) < 16 or len(title) > 400:
        return [year]
    entry = re.search(r"[\W_\ufffe]*".join(re.escape(c) for c in title), tail, re.I)
    if not entry:
        return [year]
    authors = tail[max(0, entry.start() - 380) : entry.start()]
    ix = authors.casefold().rfind(surname.casefold())
    if ix < 0:
        return [year]
    before = authors[ix:]
    after = tail[entry.end() : entry.end() + 130]
    years = re.findall(r"\b(?:19|20)\d\d\b", before)
    if not years:
        # Accept an explicit publication year immediately following this title.
        hit = re.match(
            r"^[.,\s]*(?:arxiv preprint arxiv:\S+[, ]+\s*)?\(?((?:19|20)\d{2})\b",
            after,
            re.I,
        )
        years = [hit[1]] if hit else []
    if len(years) == 1 and abs(int(years[0]) - int(year)) <= 3:
        return years
    return [year]


def locate(pages, target):
    """Find body mentions, without treating a bibliography entry itself as a citation context."""
    authors = target.get("authors") or []
    year = str(target.get("year") or "")
    patterns = []
    if authors and authors[0].strip() and year.isdigit():
        surname = authors[0].strip().split()[-1]
        if len(surname) >= 2:
            years = _edition_years(pages, target, surname, year)
            year = "(?:" + "|".join(years) + ")"
            patterns.append(
                re.compile(
                    r"(?<![a-z0-9_])"
                    + re.escape(surname)
                    + r"(?![a-z])(?:\s+et\s+al\.?|\s*等|\s+(?:and|&)\s+[\w-]+)?\s*[,，(（]?\s*"
                    + year
                    + r"(?![a-z0-9])",
                    re.I,
                )
            )
    number = _numbered_reference(pages, target)
    if number is not None:
        patterns.append(
            re.compile(r"\[(?:\d+\s*[,;]\s*)*" + str(number) + r"(?:\s*[,;]\s*\d+)*\]")
        )
    found = []
    for index, page in enumerate(pages):
        if re.fullmatch(_HEADING, page.get("heading", "").strip(), re.I):
            break
        split = _BIBLIOGRAPHY.search(page["text"])
        text = _flat(page["text"][: split.start()] if split else page["text"])
        for pattern in patterns:
            for match in pattern.finditer(text):
                left = max(0, match.start() - 280)
                snippet = text[left : match.end() + 340]
                if len(snippet) < 25:
                    continue
                found.append((index, match.group(), snippet))
                if len(found) >= 50:
                    return found
        if split:
            break
    return found


LABELS = {
    "support": "支持",
    "critique": "质疑",
    "revision": "修正",
    "extension": "继承或扩展",
    "mention": "仅提及",
    "unclear": "证据不足",
}


class Evidence:
    def __init__(self, graph):
        self.graph = graph
        self.reader = graph.reader
        self.offered = {}
        self.received = set()
        self.verified = {}
        self.attempted = False

    def read(self, citing, cited, occurrence=1, via_source=""):
        self.reader.check()
        if (citing, cited) not in self.graph.edges:
            raise ValueError(
                "请使用本轮追踪结果中的 citing → cited 有向边，不能颠倒方向。"
            )
        paper = self.reader.papers[citing]
        target = self.reader.papers[cited]
        source = via_source or citing
        if source not in self.reader.exposed:
            raise ValueError("须使用已返回的在线来源编号。")
        if source != citing and not same_paper(paper, self.reader.papers[source]):
            raise ValueError("替代全文与施引论文身份不符，不能用作引文证据。")
        self.attempted = True
        meta = {"source": source, "citing": citing, "cited": cited}
        if paper.get("is_retracted") or target.get("is_retracted"):
            meta["warning"] = "OpenAlex 标记关系中有已撤稿论文，必须披露。"
        self.reader.requests += 1
        try:
            record, pages = self.reader._load(source)
        except ValueError:
            self.reader.check()
            return meta | {
                "status": "未取得可验证的正文。仅有索引记录，不能判断引用立场。可检查同篇论文的其他已授权入口。"
            }
        self.reader.check()
        if not pages:
            return meta | {
                "status": "没有取得可核验的施引正文。请从原文入口继续获取或搜索同篇论文的其他版本，不推断立场。",
                "links": record.get("source_links", [])[:6],
            }
        matches = locate(pages, target)
        if not 1 <= occurrence <= len(matches):
            return meta | {
                "status": "可用正文中未定位到该处引文。不能据此判定立场，也不能断言没有引用。",
                "matches": len(matches),
                "truncated": bool(record.get("body_truncated")),
            }
        index, marker, snippet = matches[occurrence - 1]
        page = pages[index]
        key = f"E{len(self.offered) + 1}"
        self.offered[key] = meta | {
            "marker": marker,
            "context": snippet,
            "heading": page["heading"],
            "page_index": index,
        }
        evidence = dict(
            evidence_id=key,
            marker=marker,
            context=snippet,
            matches=len(matches),
            occurrence=occurrence,
            heading=page["heading"],
            body_truncated=bool(record.get("body_truncated")),
        )
        if (source, index) in self.reader.delivered:
            return meta | evidence | {"status": "该正文片段已交付。"}
        return (
            meta
            | evidence
            | {
                "passage": page | {"kind": "正文"},
                "page_cursor": self.reader._cursor(source, index),
                "next_cursor": self.reader._cursor(source, index + 1),
            }
        )

    def accept(self, payload):
        eid = payload.get("evidence_id")
        if eid in self.offered:
            item = self.offered[eid]
            if (item["source"], item["page_index"]) in self.reader.delivered:
                self.received.add(eid)

    def assess(self, evidence_id, relation, quote, reason):
        if evidence_id not in self.received:
            raise ValueError("只可使用已经交付的原文证据编号。")
        item = self.offered[evidence_id]
        quote = _flat(quote)
        if relation not in LABELS or not 8 <= len(reason.strip()) <= 400:
            raise ValueError("请提供判读类型及简短理由。")
        if not (
            16 <= len(quote) <= 440
            and item["marker"] in quote
            and quote in item["context"]
        ):
            raise ValueError(
                "引语必须从该处 context 连续照录，包含原始引用标记，16–440 个字符，不可改写或拼接。"
            )
        result = {k: item[k] for k in ("citing", "cited", "source", "heading")}
        result.update(
            evidence_id=evidence_id,
            relation=LABELS[relation],
            quote=quote,
            reason=reason.strip(),
            quote_verified=True,
        )
        self.verified[evidence_id] = result
        return result

    def footer(self):
        if not self.verified:
            return (
                "\n\n**引文核验**  本轮未取得通过逐字校验的引文，引用关系不代表作者立场。"
                if self.attempted
                else ""
            )
        lines = ["\n\n**引文核验 · 原句已核对，立场为模型判读**", ""]
        seen = set()
        for entry in self.verified.values():
            signature = (
                entry["source"],
                entry["cited"],
                entry["heading"],
                entry["quote"],
            )
            if signature in seen:
                continue
            seen.add(signature)
            quote = re.sub(
                r"([\\\x60*_\[\]<>|])",
                r"\\\1",
                entry["quote"].replace("〔", "（").replace("〕", "）"),
            )
            page = entry["heading"]
            where = " · " + page if re.fullmatch(r"PDF 第 \d+ 页", page) else ""
            lines.append(
                f"- {entry['source']} → {entry['cited']}{where} · {entry['relation']}  “{quote}”"
            )
        return "\n".join(lines)
