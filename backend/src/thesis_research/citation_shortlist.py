"""API-only mixed question: verify a finite incoming list, then read one of it."""

import json
import re
import time
from typing import Any

from .citing_indexes import doi_of, fallback, item
from .lineage import (
    index_lookup,
    interpretation_requested,
    lookup_options,
    lookup_seed,
    requested,
)
from .openalex import IndexUnavailable
from .tinyfish import _identity


def applies(graph):
    q = graph.question or ""
    opts = lookup_options(q)
    if (
        len(graph.local) != 1
        or not requested(q)
        or lookup_seed(q)
        or index_lookup(q)
        or interpretation_requested(q)
        or opts["depth"] != 1
        or opts["direction"] == "references"
        or re.search(
            r"参考文献|第\s*[0-9一二三四五六七八九十]+篇|指定|只用|仅用|(?:wos|cnki|知网|web of science|google scholar|chrome|edge|https?://|\breferences\b|\bonly\b|\bfirst paper\b)",
            q,
            re.I,
        )
    ):
        return False
    return bool(
        re.search(
            r"(?:其中|从中|挑|选|找|取|任意|任选|随便|任选其|任)[^。；\n]{0,15}(?:一|1)篇|(?:读|讲解|解读|概述)(?:一|1)篇|\bone (?:of|paper|article|study|work)\b|\b(?:choose|pick|read|summari[sz]e) one\b",
            q,
            re.I,
        )
        and re.search(
            r"原文|全文|正文|精读|通读|讲解|解读|概述|阅读|具体内容|\bread\b|full[- ]?(?:text|paper)|summari[sz]e|explain",
            q,
            re.I,
        )
    )


def _secondary(graph, root, limit, deadline, notify, issues):
    reader = graph.reader
    rows = fallback(root, limit, reader.check, deadline, notify)
    anchor = graph.register(root)
    candidates = []
    edges = []
    used = {anchor}
    for p in [root, *rows]:
        source = graph.register(p)
        if p is not root:
            if source in used:
                continue
            used.add(source)
            edges.append(dict(citing=source, cited=anchor, index=p["citation_index"]))
        candidates.append(p | dict(source=source, scope_matches=graph.matches[source]))
    reader.searches[("verified-citations:" + root["doi"], ())] = [
        p["source"] for p in candidates
    ]
    return dict(
        anchor=anchor,
        candidates=candidates,
        edges=edges,
        issues=issues,
        coverage=[
            dict(source=anchor, direction="citations", returned=len(edges), total=None)
        ]
        if edges
        else [],
        status="OpenAlex 未能给出名单。替代引文库仅能确认已列出的引用关系，排名和总数未核实。只能按所获样本列举，不能称为全库前十或未被引用。",
    )


def _index(graph, notify) -> dict[str, Any]:
    _, doi, _, year, title = graph.local[0]
    limit = lookup_options(graph.question)["limit"]
    deadline = time.monotonic() + 60
    check = graph.client.check

    def tick():
        check()
        if time.monotonic() >= deadline:
            raise IndexUnavailable("引文关系核对已到时限。")

    previous_timeout = getattr(graph.client, "request_timeout", 10)
    graph.client.check = tick
    graph.client.request_timeout = 4.0
    try:
        result = graph.trace("", "citations", 1, limit)
    except IndexUnavailable as exc:
        result = dict(
            anchor=None,
            candidates=[],
            edges=[],
            issues=[str(exc)],
            coverage=[],
            status="未能确认引文关系。",
        )
    finally:
        graph.client.check = check
        graph.client.request_timeout = previous_timeout
    if result["coverage"]:
        return result
    seed = doi_of(doi)
    if not seed and result["anchor"]:
        seed = doi_of(graph.reader.papers[result["anchor"]].get("doi"))
    if not seed:
        return result
    root = item(seed, title or seed, year)
    return _secondary(graph, root, limit, deadline, notify, result["issues"])


class Shortlist:
    def __init__(self, graph, notify):
        self.graph = graph
        self.notify = notify
        self.result: dict[str, Any] | None = None
        self.accepted = False
        self.pending: list[str] = []

    def choose(self, source):
        """The model selects a verified incoming edge, never a free-form URL."""
        if source not in self.pending or not self.result or self.result.get("selected"):
            raise ValueError("请从本轮尚未尝试的施引文献中选择一篇。")
        reader = self.graph.reader
        self.pending.remove(source)
        from zotero_research.shortlist_reading import find_copy
        from .paper_hunt import HaltAcquisition

        try:
            if not find_copy(reader, source, self.notify):
                return False
        except HaltAcquisition:
            self.pending.clear()
            raise
        self.pending.clear()
        self.result.update(
            selected=source, read_url=reader.papers[source].get("read_url", "")
        )
        reader.exposed.add(source)
        self.notify("确认施引论文全文", dict(source=source))
        return True

    def run(self) -> dict[str, Any]:
        if self.result is not None:
            return {"status": "本轮名单已查完，使用首次返回的结果，勿重复检索。"}
        from zotero_research.shortlist_reading import read_one, reading_pages

        data = _index(self.graph, self.notify)
        reader = self.graph.reader
        anchor = data["anchor"]
        _, doi, title, _, _ = self.graph.local[0]
        valid = []
        used = {anchor}
        for e in data["edges"]:
            label = e["citing"]
            p = reader.papers[label]
            if (
                e["cited"] != anchor
                or label in used
                or (doi_of(doi) and doi_of(p.get("doi")) == doi_of(doi))
                or (title and _identity(p["title"]) == title)
            ):
                continue
            valid.append(e)
            used.add(label)
        data["edges"] = valid
        data["candidates"] = [p for p in data["candidates"] if p["source"] in used]
        for coverage in data["coverage"]:
            coverage["returned"] = len(valid)
        self.notify(
            "已核对施引名单",
            dict(count=len(valid), limit=lookup_options(self.graph.question)["limit"]),
        )
        if not valid:
            data["status"] += (
                " 暂未取得可核实的施引文献，不能据此断言没有引用。禁止拿原论文或相关主题论文代替。"
            )
        else:
            sources = [e["citing"] for e in valid]
            interactive = bool(
                getattr(getattr(reader, "routes", None), "sessions", None)
                and not getattr(reader, "index_only", False)
                and not getattr(reader, "read_limits", ())
                and not getattr(reader.routes, "requested", ())
                and not getattr(reader.routes, "requested_urls", ())
                and callable(getattr(reader.routes, "public_search", None))
            )
            selected = (
                read_one(reader, sources, self.notify, public_only=True)
                if interactive
                else read_one(reader, sources, self.notify)
            )
            if selected:
                pages = reading_pages(reader, selected)
                data.update(
                    selected=selected,
                    reading=pages,
                    available_pages=len(pages),
                    read_url=reader.papers[selected].get("read_url", ""),
                )
                data["status"] += (
                    " 已核对正文来源。只讲解 selected 对应的文章。不要把 anchor 计入名单。"
                )
            elif interactive:
                self.pending = [
                    s for s in sources if not reader.papers[s].get("is_retracted")
                ]
                data["pending"] = list(self.pending)
                data["status"] += (
                    " 索引尚未提供可核实的全文。请选择 pending 中一篇调用 read_online_paper，"
                    "工具将用该文的题名搜索公开版本并核验正文。未成功时可选名单内另一篇。"
                )
            else:
                data["status"] += (
                    " 集合内没有取得可核实的完整正文，仅列出核实的施引文献，不得据题名或摘要声称已阅读全文。"
                )
        self.result = data
        return data

    def fit(self, data, capacity):
        """Preserve the network before allocating context to the body. Never claim omitted pages."""

        def cost(obj):
            return len(self.graph.reader._tokens(json.dumps(obj, ensure_ascii=False)))

        if cost(data) <= capacity:
            return data
        result = {k: v for k, v in data.items() if k != "reading"}
        result["status"] = (
            result.get("status", "") + " 上下文有限，正文只交付下列片段。请如实注明。"
        )
        room = capacity - cost(result) - 48
        if room < 0:
            return {"status": "引文结果超过本轮上下文，未能交付名单或正文。"}
        pages = data.get("reading", [])
        picked = {}
        for i in dict.fromkeys(
            [0, len(pages) - 1, len(pages) // 2, *range(len(pages))]
        ):
            if not pages:
                break
            size = cost(pages[i]) + 2
            if size <= room:
                picked[i] = pages[i]
                room -= size
        result["reading"] = [picked[i] for i in sorted(picked)]
        return result

    def accept(self, data):
        for page in data.get("reading", []):
            receipt = self.graph.reader.accept(page)
            if receipt:
                self.notify("已交付在线正文片段", receipt)
                self.accepted = True

    def incomplete(self, *, interrupted=False):
        english = not re.search(r"[\u3400-\u9fff]", self.graph.question)
        if not self.result or not self.result.get("edges"):
            if english:
                return "I could not verify a list of citing papers. This does not mean the paper has no citations."
            return (
                "暂未取得可核实的施引文献，无法从中选取原文。这不代表该论文没有被引用。"
            )
        if self.accepted and not interrupted:
            return ""
        papers = {p["source"]: p for p in self.result["candidates"]}
        names = [papers[e["citing"]] for e in self.result["edges"]]
        if interrupted:
            note = (
                "The model did not finish answering. Verified papers are listed below."
                if english
                else "模型未能完成回答，已保留核实过的施引文献。"
            )
        else:
            note = (
                f"Verified {len(names)} citing papers. No full text was delivered to the model, so I cannot summarize a paper."
                if english
                else f"本轮核实了 {len(names)} 篇施引文献，未能将可核实的正文交给模型，暂不做全文解读。"
            )
        if any("index" in e for e in self.result["edges"]):
            note += (
                " This is a sample from alternative indexes. Its overall ranking is unknown."
                if english
                else "以下为替代引文库的样本，无法核实全库排名。"
            )
        return (
            note
            + "\n\n"
            + "\n".join(
                f"{i}. {p['title']} {p.get('doi', '')} {p['source']}"
                for i, p in enumerate(names, 1)
            )
        )
