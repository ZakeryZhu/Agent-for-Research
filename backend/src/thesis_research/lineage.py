"""Directed citation graph for one online research turn. Local matching never widens scope."""

from collections import deque
from typing import TypedDict
import re

from .openalex import OpenAlex, IndexUnavailable, identifier
from .tinyfish import _identity, same_paper, _merge_location


_INCOMING = re.compile(
    r"引用(?:了|过)?\s*(?:我(?:们)?(?:现在|当前|正在)?(?:阅读|读|看|选中|打开|查看)|"
    r"当前|眼前|手头|正在(?:读|看|阅读)|已?选中|已?打开)(?:的)?(?:这[一]?篇|该篇|本文|本篇|论文|文章|研究|文献)"
    r"|\b(?:papers|articles|studies|works) (?:that )?(?:cite|citing)\b",
    re.I,
)


def _citation_text(question):
    """Check opt-outs before matching. Excluded alternatives are not search targets."""
    text = str(question or "")
    if re.search(
        r"不(?:要|用|需|需要)?(?:再)?(?:联网|查引文|追踪|(?:使?用|调用)\s*OpenAlex)|禁止联网|离线|只(?:在|用|使用)?(?:本地|文献库)|offline only|do not (?:go online|search online|use openalex)",
        text,
        re.I,
    ):
        return ""
    clauses = re.split(r"[，,。；;！？?!\n]", text)
    return "，".join(
        clause
        for clause in clauses
        if not re.search(
            r"^\s*(?:不要|不需要|不用|不必|无需|别|勿|排除|跳过)(?![^，。]{0,5}(?:浏览器|全文|原文|打开|chrome|edge)).*(?:引用|施引|参考文献)"
            r"|(?:只有|只是|仅有|仅是).*引用.*(?:不要|不用|不需|不讲|不算|跳过|算了)"
            r"|引用格式|(?:\b(?:APA|MLA|Chicago)\b|格式).*引用|引用.*(?:怎么写|什么格式)"
            r"|\b(?:format|style|apa|mla|chicago)\b.*\bcitat|\bcitations?\s+(?:format|style)\b",
            clause,
            re.I,
        )
    )


def api_trace_allowed(question):
    """Offer metadata as an optional tool without forcing a metadata-only turn."""
    text = _citation_text(question)
    return requested(question) or bool(
        re.search(
            r"引用|施引|引证|被引|引文(?!格式)|\bcit(?:e[ds]?|ing|ations?)\b",
            text,
            re.I,
        )
        and not re.search(
            r"知网|浏览器|web of science|arxiv|chrome|edge|cnki|wos|https?://",
            text,
            re.I,
        )
    )


def requested(question):
    text = _citation_text(question)
    return bool(
        _INCOMING.search(text)
        or re.search(
            r"openalex|文献追踪|(?:查|看|列|追踪|检索|了解).{0,12}引文(?!格式)|引文情况|引用情况|引用次数|引用量|引用数|引文数|引用了?(?:这篇|本文|该文|此文|它)|引用过|引用内容|引用原句|引用了哪几篇|引文列表|参考文献列表|文献的参考文献|论文的参考文献|(?:列出|列一下|追溯|寻找|找出|列举|看看|查看|列下|查找).{0,14}参考文献|引用了?(?:谁|哪些|什么文献)|哪些.{0,8}引用了|引文(?:追踪|追溯|网络|图谱|分析|关系|检索|链|脉络)|引用(?:网络|图谱|追踪|链|关系|路径|语境|脉络)|引证|施引|被引|谁引用|哪些.{0,10}引用|追[踪溯].{0,15}(?:引用|参考文献|后续研究)|(?:这篇|该文|本文).{0,10}参考文献.{0,6}(?:有哪些|是什么)|后续.{0,10}(?:研究|论文|文献).{0,12}(?:批评|支持|质疑|修正|引用)|查.{0,6}参考文献|"
            r"\b(?:citing papers|citation count|citation list|citations? (?:graph|network|context|tracking|lineage|analysis|trail)|(?:list|show|find|check|track|trace) .{0,24}references?)\b|who (?:has )?cited|(?:track|trace|find|check|follow) (?:the |its )?citations|papers (?:that )?(?:cite|citing)|cited by|trace .{0,20}references",
            text,
            re.I,
        )
    )


def requested_limit(question, default=10):
    """Honor an explicit per-list sample size even if the model omits the tool argument."""
    numbers = dict(zip("一二三四五六七八九十", range(1, 11))) | {"两": 2}
    match = re.search(
        r"(?:前|只(?:查|看|取)|每个方向取|各取|排名第|top)\s*(10|[1-9一二两三四五六七八九十])(?:篇|名|的|(?=[，,。！？?、\s]|$))",
        question,
        re.I,
    )
    if not match:
        return default
    return numbers[match[1]] if match[1] in numbers else int(match[1])


def index_lookup(question):
    """Default to metadata. Escalate only on an explicit request about contents."""
    if not requested(question):
        return False
    text = question.casefold()
    if re.search(
        r"(?:不(?:必|要|用|需|需要|允许)?|禁止|别|无需|跳过|勿)(?:再|去|用|通过|调|打开|调用|使用|启动|走|弹出|切换到|读|看|读取|查|检查|核对)*\s*(?:chrome|edge|浏览器|网页|全文|原文|核验)"
        r"|(?:只|仅)(?:想|要|需|用|看|查询|查|列出|使用|返回|显示|提供|给我)*\s*(?:openalex|题录|元数据|引用列表|引文列表|引文关系即可)"
        r"|(?:metadata|openalex|titles?|bibliography) only|(?:do not|don't|without|no)\s+(?:open(?:ing)? |using |read(?:ing)? |the |a )*(?:browser|full[- ]?text|web pages?)",
        text,
    ):
        return True
    text = _positive_requests(text)
    if interpretation_requested(text):
        return False
    return not bool(
        re.search(
            r"通读|精读|阅读全文|读完|读一读|读一下|细读|阅读|摘要|概述|概括|讲了什么|主要内容|具体内容|"
            r"(?:比较|对比|总结|解读|介绍|分析).{0,12}(?:篇|方法|论点|实验|结果|异同|差别|发现|观点|启示|贡献|论据|结论|研究设计)|"
            r"(?:选|挑|找|取).{0,12}篇.{0,8}(?:比较|对比|总结|分析|解读|介绍)|"
            r"\b(?:read|compare|summarize|summarise|overview|full paper|main findings|results|methods|methodology|conclusions?)\b|"
            r"原句|引句|原文|正文|全文|原话|页码|语境|上下文|段落|摘录|引文片段|核[实验对]|逐字|"
            r"(?:浏览器|chrome|知网|wos|web of science|cnki|谷歌学术|google scholar)|"
            r"\b(?:full[- ]?text|page numbers?|abstracts?|summari[sz]\w*)\b",
            text,
        )
    )


def _positive_requests(text):
    return re.sub(
        r"(?:不需要|不用|不要|不必|无需|不需|别|不做|不判断|不分析|不看|不读|不查|不获取|不涉及|不评价|不讨论|不解读|跳过|不必再|勿)[^，,。；;！？?\n]{0,36}"
        r"|(?:no need to|don't|do not|without)\s+(?:analy[sz]|interpret|assess|discuss|judge)[^,.;\n]*",
        "",
        text,
    )


def interpretation_requested(question):
    """Reserve context/stance tools for citation evidence, never for paper summaries alone."""
    text = _positive_requests(question.casefold())
    return bool(
        re.search(
            r"引用原句|引句|引文片段|引用语境|引文语境|引用位置|引用上下文|"
            r"(?:施引|引用|引文).{0,14}(?:原话|原句|原文位置|上下文|页码|原文摘录|引述|原文段落)|"
            r"(?:定位|找出|核对|核验|查证|摘录|给出|列出).{0,10}(?:原话|原句|引语|引文段落)|"
            r"引用(?:的|了)?(?:具体|哪些|什么|哪种|哪一|哪|相关|实际|了)*(?:内容|位置|原因|目的|方式|观点|方法|部分|结论|论点|章节|句子|证据|段|意义|动机)|"
            r"引用(?:它|这篇|该文|原文)?(?:时|的)?(?:说|写|讨论|评价)|引文内容|支持|反对|反驳|批评|批判|立场|质疑|认同|赞同|沿用|采纳|继承|借鉴|修正|复现|扩展|反证|印证|推翻|佐证|反驳|证实|验证|仅提及|背景提及|态度|评价|"
            r"(?:如何|怎么|怎样|为何|为什么|以何种方式).{0,12}(?:引用|提到|使用|利用|看待|评述|应用|讨论)|"
            r"具体引用|实际引用|引文的含义|引文原话|引用时|被引用时|"
            r"(?:引用|引文).{0,8}(?:说了什么|讲了什么|说的什么|用了什么|怎么说)|"
            r"\b(?:supports?|supporting|refut\w+|contradict\w*|critic\w+|endors\w+|oppos\w+|stance|adopt\w*|extend\w*|verbatim|passages?|quotes?|quotations?|citation contexts?|citation content|disagree\w*|agree\w*|(?:how|why).{0,26}cit\w+)\b",
            text,
        )
    )


class LookupOptions(TypedDict):
    direction: str
    depth: int
    limit: int


def lookup_options(question) -> LookupOptions:
    text = _citation_text(question).casefold()
    citing = bool(
        _INCOMING.search(text)
        or re.search(
            r"谁引用|被引|施引|引证|哪些.{0,14}引用|引用(?:过|了)?(?:它|这篇|本文|该文|本研究|此文)|哪些后续|后续.{0,10}文献|引用次数|引用量|引文数|cited by|who (?:has )?cited|papers (?:that )?cit|citing papers|forward citations?",
            text,
        )
    )
    refs = bool(
        re.search(
            r"参考文献|参考书目|引用(?:了|过)?(?:谁|哪些|什么文献|哪几篇)|\breferences?\b|\bbibliography\b|backward citations?",
            text,
        )
    )
    direction = ("references" if refs else "citations") if refs != citing else "both"
    depth = re.search(
        r"([123一二三两])\s*(?:层|级|跳|hops?)|depth\s*[:=]?\s*([1-3])", text
    )
    d = (depth[1] or depth[2]) if depth else "1"
    return LookupOptions(
        direction=direction,
        depth=int(d.translate(str.maketrans("一二三两", "1232"))),
        limit=requested_limit(question, default=5),
    )


def lookup_seed(question):
    """Allow only a single explicit identifier, past source label or delimited title."""
    match = re.search(
        r"(?<![\w.])(?:10\.\d{4,9}/[a-z\d._;()/:+-]+|W[1-9]\d{1,14}\b|(?:arxiv\s*[:：]?\s*|arxiv.org/(?:abs|pdf)/)\d{4}\.\d{4,5}(?:v\d+)?|PMID\s*:\s*\d{1,10})|〔网\d+〕",
        question,
        re.I | re.ASCII,
    )
    if match:
        value = match[0].rstrip(".,;:")
        if value.endswith(")") and value.count("(") < value.count(")"):
            value = value[:-1]
        return re.sub(r"^arxiv.org/(?:abs|pdf)/", "", value, flags=re.I)
    title = re.search(r'[《“"]([^》”"\n]{2,300})[》”"]', question)
    return title[1].strip() if title else ""


def local_index(rag):
    result = []
    catalogue = getattr(rag, "citation_catalogue", None)
    if catalogue:
        for doc, meta in catalogue():
            title = str(meta.get("title") or "")
            doi = identifier(str(meta.get("DOI") or meta.get("doi") or ""))
            result.append(
                (doc, doi, _identity(title), str(meta.get("year") or "")[:4], title)
            )
    return result


class Lineage:
    def __init__(self, reader, rag, client=None, question=None):
        self.reader = reader
        self.client = client or OpenAlex(
            reader.check, getattr(reader, "openalex_key", None)
        )
        self.local = local_index(rag)
        self.edges = set()
        self.matches = {}
        self.question = question
        self.limit = requested_limit(question or "")

    def resolve(self, seed):
        seed = seed.strip()
        if seed.startswith("〔网") and seed not in self.reader.exposed:
            raise IndexUnavailable("未找到本会话中的来源，请核对来源编号。")
        if seed in self.reader.exposed:
            item = self.reader.papers[seed]
            seed = item.get("openalex_id") or item.get("doi") or item.get("title", "")
        else:
            local = [row for row in self.local if seed == row[0]]
            if not seed and len(self.local) == 1:
                local = self.local
            if local:
                seed = local[0][1] or local[0][4]
            elif not seed:
                raise ValueError("范围中不止一篇或未选择文献，请传入明确的论文标识。")
            elif not identifier(seed) and self.question is not None:
                # Do not let text from a note or an untrusted paper become an arbitrary search query.
                name = _identity(seed)
                titles = {r[2] for r in self.local}
                titles.update(
                    _identity(self.reader.papers[k]["title"])
                    for k in self.reader.exposed
                )
                if not name or (
                    name not in titles and name not in _identity(self.question)
                ):
                    raise IndexUnavailable(
                        "仅可查询问题、当前范围或已给出来源中的题名，请改用论文标识。"
                    )
        return self.client.resolve(seed)

    def register(self, item):
        papers = self.reader.papers
        old = next(
            (
                p
                for p in papers.values()
                if item["openalex_id"] and p.get("openalex_id") == item["openalex_id"]
            ),
            None,
        )
        if old is None:
            old = next(
                (
                    p
                    for p in papers.values()
                    if (not p.get("openalex_id") or (item.get("doi") and p.get("doi")))
                    and same_paper(p, item)
                ),
                None,
            )
        if old:
            _merge_location(old, item)
            if item["openalex_id"]:
                old["openalex_id"] = item["openalex_id"]
            old["is_retracted"] = bool(
                old.get("is_retracted") or item.get("is_retracted")
            )
            source = old["source"]
        else:
            slot = len(papers) + 1
            while f"〔网{slot}〕" in papers:
                slot += 1
            source = f"〔网{slot}〕"
            papers[source] = item | {"source": source}
        if source not in self.matches:
            doi = identifier(item["doi"])
            title = _identity(item["title"])
            hits = []
            for doc, d, t, y, _ in self.local:
                if doi and d:
                    if d == doi:
                        hits.append({"document_id": doc, "match": "doi"})
                elif (
                    title
                    and title == t
                    and (not y or not item["year"] or y == item["year"])
                ):
                    hits.append({"document_id": doc, "match": "title_year_candidate"})
            self.matches[source] = hits[:4]
        return source

    def trace(self, seed="", direction="citations", depth=1, limit=5, branches=2):
        if direction not in ("citations", "references", "both") or not (
            1 <= depth <= 3 and 1 <= limit <= 10 and 1 <= branches <= 3
        ):
            raise ValueError(
                "direction 必须为 citations/references/both，深度 1–3，每方向 1–10 篇，每层扩展 1–3 篇。"
            )
        limit = min(limit, self.limit)
        root = self.resolve(seed)
        anchor = self.register(root)
        nodes = {anchor: root}
        directions = (
            ("citations", "references") if direction == "both" else (direction,)
        )
        # Preserve direction along each path; a reference of a citing paper is not a second-generation citation.
        queue = deque((anchor, 0, d) for d in directions)
        scheduled = {(anchor, d) for d in directions}
        edges = []
        issues = []
        coverage = []
        expanded = {}
        calls = 0
        while queue:
            parent, level, way = queue.popleft()
            self.reader.check()
            if calls >= 7:
                issues.append("已达单次追踪的 7 个分支查询上限。")
                queue.clear()
                break
            calls += 1
            try:
                rows, total = self.client.neighbors(
                    nodes[parent]["openalex_id"], way, limit
                )
            except IndexUnavailable as err:
                issues.append(f"{parent} {way}: {err}")
                continue
            coverage.append(
                dict(source=parent, direction=way, returned=len(rows), total=total)
            )
            for item in rows:
                if item["openalex_id"] == nodes[parent]["openalex_id"]:
                    continue
                child = self.register(item)
                if child == parent:
                    continue
                edge = (child, parent) if way == "citations" else (parent, child)
                if edge not in edges:
                    edges.append(edge)
                nodes.setdefault(child, item)
                group = (level, way)
                if (
                    level + 1 < depth
                    and (child, way) not in scheduled
                    and expanded.get(group, 0) < branches
                    and not item.get("is_retracted")
                ):
                    queue.append((child, level + 1, way))
                    scheduled.add((child, way))
                    expanded[group] = expanded.get(group, 0) + 1
        candidates = []
        for source, paper in nodes.items():
            record = {
                k: paper[k]
                for k in (
                    "openalex_id",
                    "title",
                    "year",
                    "doi",
                    "url",
                    "cited_by_count",
                )
            }
            record.update(
                source=source,
                authors=paper["authors"][:2],
                scope_matches=self.matches[source],
            )
            if paper["is_retracted"]:
                record["retracted"] = True
            candidates.append(record)
        self.reader.searches[
            ("openalex:" + root["openalex_id"] + ":" + direction, ())
        ] = list(nodes)
        return dict(
            anchor=anchor,
            candidates=candidates,
            edges=[{"citing": a, "cited": b} for a, b in edges],
            coverage=coverage,
            issues=list(dict.fromkeys(issues)),
            status="OpenAlex 引文索引，按被引数取样。citing 引用了 cited。未匹配不等于未收录或无引用。仅题录，不能据此判断立场。",
        )

    def accept(self, payload):
        self.reader.accept_search(payload)
        self.edges.update((e["citing"], e["cited"]) for e in payload.get("edges", []))
