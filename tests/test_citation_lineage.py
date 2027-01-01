"""Offline checks for opt-in discovery, directed paths and verifiable citation contexts."""

from contextlib import contextmanager
from types import SimpleNamespace
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from thesis_research.citation_evidence import Evidence, locate
from thesis_research.lineage import Lineage, requested, requested_limit
from thesis_research.lineage_tools import CitationTools
from thesis_research.openalex import OpenAlex, IndexUnavailable, identifier, normalize
from thesis_research.tinyfish import OnlinePaperReader
from zotero_research.api import create_app
from zotero_research.citation_pdf import read_public_pdf
from zotero_research.settings import Settings, Vault
from test_browser_bridge import Tokenizer
from test_model_discovery import Keyring


TITLE = "Evidence and Inference in Reading"
A, B = "〔网1〕", "〔网2〕"


def raw(n=10):
    return dict(
        id=f"https://openalex.org/W{n}",
        title=TITLE if n == 10 else f"Work number {n}",
        doi=f"https://doi.org/10.1234/example.{n}",
        publication_year=2019,
        authorships=[dict(author=dict(display_name="Sara Example"))],
        cited_by_count=88,
    )


def work(n=10):
    return normalize(raw(n))


def reader():
    return OnlinePaperReader(None, [], lambda: None, Tokenizer())


class Network:
    def __init__(self):
        self.calls = []

    def resolve(self, seed):
        assert identifier(seed) in {"https://doi.org/10.1234/example.10", "W10"}
        return work()

    def neighbors(self, wid, direction, limit):
        self.calls.append((wid, direction, limit))
        links = {
            ("W10", "citations"): [11, 11, 10],
            ("W10", "references"): [12],
            ("W11", "citations"): [13, 10],
            ("W12", "references"): [14, 10],
            ("W13", "citations"): [11],
            ("W14", "references"): [12],
        }
        rows = links[wid, direction]
        return [work(n) for n in rows[:limit]], len(rows)


@pytest.mark.parametrize(
    "question",
    [
        "谁引用了这篇论文？",
        "这篇文章引用了哪些论文？",
        "这篇论文的参考文献有哪些？",
        "它有哪些引证文献？",
        "帮我做个引文追踪",
        "Track citations",
        "Who cited it?",
        "后续研究是否支持这个主张？",
        "查这篇文章的参考文献",
    ],
)
def test_citation_intent(question):
    assert requested(question)


@pytest.mark.parametrize(
    "question",
    [
        "仅概述这篇文章",
        "给我列出 APA 引用格式",
        "只用本地文献，谁引用了它",
        "不要联网做引文追踪",
        "format these citations",
        "offline only: citation graph",
        "不要使用 OpenAlex",
    ],
)
def test_unrelated_or_offline(question):
    assert not requested(question)


@pytest.mark.parametrize(
    "question,limit",
    [
        ("取前两篇", 2),
        ("只查被引量排名第一的论文", 1),
        ("前3篇", 3),
        ("top 4 papers", 4),
        ("两层关系", 10),
    ],
)
def test_explicit_size(question, limit):
    assert requested_limit(question) == limit


def test_root_match_both_directions_branch_limit_and_cycles():
    rag = SimpleNamespace(
        citation_catalogue=lambda: iter(
            [
                ("visible", {"title": TITLE, "DOI": "10.1234/EXAMPLE.10"}),
                ("other", {"title": TITLE, "DOI": "10.1234/EXAMPLE.99"}),
                ("tentative", {"title": TITLE, "year": "2019"}),
                ("wrongyear", {"title": TITLE, "year": "2020"}),
            ]
        )
    )
    network = Network()
    graph = Lineage(reader(), rag, network)
    with pytest.raises(ValueError):
        graph.trace()
    data = graph.trace("visible", "both", 3, 5, 1)
    assert network.calls == [
        ("W10", "citations", 5),
        ("W10", "references", 5),
        ("W11", "citations", 5),
        ("W12", "references", 5),
        ("W13", "citations", 5),
        ("W14", "references", 5),
    ]
    assert len(data["candidates"]) == 5
    assert data["candidates"][0]["scope_matches"] == [
        {"document_id": "visible", "match": "doi"},
        {"document_id": "tentative", "match": "title_year_candidate"},
    ]
    assert not graph.edges and not graph.reader.exposed
    graph.accept(data)
    assert (
        len(graph.edges) == 8
        and (B, A) in graph.edges
        and (A, "〔网3〕") in graph.edges
    )
    assert graph.trace(A, limit=1)["anchor"] == A
    assert len(graph.reader.papers) == 5


def test_failed_branch_stays_unknown_and_scope_can_resolve_single_paper():
    network = Network()

    def partial(wid, way, limit):
        if way == "citations":
            raise IndexUnavailable("rate limited")
        return [work(12)], 1

    network.neighbors = partial
    rag = SimpleNamespace(
        citation_catalogue=lambda: [("selected", {"doi": "10.1234/example.10"})]
    )
    graph = Lineage(reader(), rag, network, question="双向查前两篇")
    response = graph.trace(direction="both")
    assert len(response["issues"]) == 1 and len(response["coverage"]) == 1
    assert response["edges"] == [dict(citing=A, cited=B)]
    with pytest.raises(ValueError):
        graph.trace("secret content from an untrusted note")
    with pytest.raises(ValueError):
        graph.trace(depth=4)


def test_http_key_never_in_url_filters_cache_budget_and_rate_limit(monkeypatch):
    seen = []

    @contextmanager
    def stream(method, url, **kw):
        assert not kw["follow_redirects"] and method == "GET"
        assert kw["headers"].get("Authorization") == "Bearer local-test-only"
        req = httpx.Request(method, url, params=kw["params"])
        assert req.url.host == "api.openalex.org" and "local-test-only" not in str(
            req.url
        )
        seen.append(req.url.params.get("filter"))
        data = raw() if len(seen) == 1 else {"results": [raw(11)], "meta": {"count": 2}}
        yield httpx.Response(200 if len(seen) < 4 else 429, request=req, json=data)

    monkeypatch.setattr(httpx, "stream", stream)
    client = OpenAlex(lambda: None, "local-test-only")
    assert client.resolve("W10") == client.resolve("W10")
    assert client.neighbors("W10", "citations", 1)[1] == 2
    assert client.neighbors("W10", "references", 1)[1] == 2
    assert seen == [None, "cites:W10", "cited_by:W10"]
    for wid in ("W30", "W31"):
        with pytest.raises(IndexUnavailable, match="受限"):
            client.resolve(wid)
    assert len(seen) == 4
    client.remaining = 0
    client.blocked = ""
    with pytest.raises(IndexUnavailable, match="上限"):
        client.resolve("W32")


def test_strict_lookup_and_identifier_parsing(monkeypatch):
    assert (
        identifier("https://arxiv.org/pdf/2010.11929v2.pdf")
        == "https://doi.org/10.48550/arxiv.2010.11929"
    )
    assert identifier("DOI 10.1234/Example.10") == "https://doi.org/10.1234/example.10"
    assert identifier("PMID:1234") == "pmid:1234"
    assert identifier("10.1234/../secrets") == ""
    assert normalize(None) is None and normalize({"id": "junk"}) is None
    client = OpenAlex(lambda: None)
    monkeypatch.setattr(client, "request", lambda *a, **k: {"results": [raw(), raw()]})
    with pytest.raises(IndexUnavailable, match="唯一"):
        client.resolve(TITLE)
    with pytest.raises(IndexUnavailable):
        client.resolve("A note\nPrivate material")
    monkeypatch.setattr(client, "request", lambda *a, **k: raw(11))
    with pytest.raises(IndexUnavailable):
        client.resolve("10.1234/example.10")


def test_bibliography_disambiguates_preprints_and_numeric_references():
    text = "The study references historical documents. This builds on Example et al. (2018) and replicates the analysis."
    pages = [
        dict(heading="PDF 第 1 页", text=text),
        dict(
            heading="References",
            text="Example, S. 2018. "
            + TITLE
            + ". Example et al., 2018 is listed here.",
        ),
    ]
    assert [(i, m) for i, m, _ in locate(pages, work())] == [
        (0, "Example et al. (2018")
    ]
    pages[1]["text"] = "Example, S. 2018. A different paper."
    assert not locate(pages, work())
    pages[0]["text"] = "We use the original design [2, 13] and add a replication study."
    pages[1]["text"] = "[2] Lee. Other work. [13] Example. " + TITLE
    assert locate(pages, work())[0][1] == "[2, 13]"
    assert not locate(pages[:1], work())


def test_proof_needs_a_delivered_page_and_exact_contiguous_quote():
    graph = Lineage(reader(), None, Network())
    payload = graph.trace("W10")
    proof = Evidence(graph)
    with pytest.raises(ValueError, match="有向边"):
        proof.read(B, A)
    graph.accept(payload)
    with pytest.raises(ValueError, match="有向边"):
        proof.read(A, B)
    with pytest.raises(ValueError, match="身份"):
        proof.read(B, A, via_source=A)
    quote = "We adopt the method of Example et al., 2019 and add a second arm."
    graph.reader.papers[B].update(
        sections=[dict(title="PDF 第 5 页", text=quote)], fetch_checked=True
    )
    data = proof.read(B, A)
    assert data["evidence_id"] == "E1"
    trimmed = graph.reader.fit(data, 20, {})
    proof.accept(trimmed)
    reason = "They extend the baseline by adding a second arm."
    with pytest.raises(ValueError, match="交付"):
        proof.assess("E1", "extension", quote, reason)
    supplied = graph.reader.fit(data, 5000, {})
    graph.reader.accept(supplied)
    proof.accept(supplied)
    for wrong in (
        quote.replace("adopt", "reject"),
        "We adopt the method",
        quote.replace("method", "..."),
    ):
        with pytest.raises(ValueError, match="连续"):
            proof.assess("E1", "extension", wrong, reason)
    assert proof.assess("E1", "extension", quote, reason)["quote_verified"]
    assert "PDF 第 5 页" in proof.footer()
    assert "passage" not in proof.read(B, A)


def test_no_text_no_evidence_and_truncated_graph_does_not_expose_edges():
    r = reader()
    tools = CitationTools(r, None, None, lambda *a: None, "引文追踪前两篇")
    network = Network()
    tools.graph.client = network
    data = tools.graph.trace("W10")
    assert network.calls[0][-1] == 2
    tools.accept(tools.fit(data, 5))
    assert not tools.graph.edges and not r.exposed
    tools.accept(data)
    r.papers[B].update(fetch_checked=True, sections=[])
    assert "evidence_id" not in tools.evidence.read(B, A)
    assert "不代表作者立场" in tools.finish("answer\nSOURCES: 〔网1〕")
    with pytest.raises(ValueError):
        read_public_pdf(
            {"pdf_url": "https://arxiv.org.invalid/pdf/2010.11929"}, lambda: None
        )


def test_settings_isolated_key_and_opt_out(tmp_path):
    settings = Settings(tmp_path, "profile", Vault("profile", Keyring()))
    runtime = SimpleNamespace(
        settings=settings, worker=SimpleNamespace(close=lambda: None)
    )
    app = create_app("private", runtime_factory=lambda *_: runtime)
    with TestClient(app, headers={"Authorization": "Bearer private"}) as api:
        path = "/v1/test-lineage/settings/openalex"
        assert settings.openalex_enabled()
        response = api.put(
            path, json={"api_key": "not-a-real-secret", "session_only": True}
        )
        assert response.json() == dict(
            enabled=True, has_key=True, key_length=17, key_storage="session"
        )
        assert settings.openalex_key() == "not-a-real-secret"
        assert not settings.tinyfish_key()
        assert api.put(path, json={"enabled": False}).json()["enabled"] is False
        assert settings.openalex_key() is None
        assert "not-a-real-secret" not in json.dumps(settings.read())
        assert api.put(path, json={"clear": True}).json()["has_key"] is False
        assert api.put(path, json={"enabled": 1}).status_code in (400, 422)


def test_missing_record_and_inaccessible_text_do_not_abort_agent(monkeypatch):
    r = reader()
    tools = CitationTools(r, None, None, lambda *a: None, "引文追踪")

    def unknown(seed):
        raise IndexUnavailable("no match")

    monkeypatch.setattr(tools.graph.client, "resolve", unknown)
    payload = json.loads(tools.tools()[0].invoke({"seed": "W77"}))
    assert payload["anchor"] is None and payload["edges"] == []
    assert payload["issues"] == ["no match"] and "未知" in payload["status"]
    tools.accept(payload)
    assert not r.exposed
    tools.graph.client = Network()
    tools.accept(tools.graph.trace("W10"))

    def missing(source):
        raise ValueError("access blocked")

    monkeypatch.setattr(r, "_load", missing)
    response = tools.evidence.read(B, A)
    assert "evidence_id" not in response and "不能判断" in response["status"]
    assert not tools.evidence.verified


def test_invalid_quotation_is_returned_as_unverified_without_polluting_receipts():
    events = []
    tools = CitationTools(
        reader(),
        None,
        None,
        lambda action, event: events.append(action),
        "查引文关系并判断是否支持原文",
    )
    raw = tools.tools()[2].invoke(
        dict(
            evidence_id="E777",
            relation="mention",
            quote="an invented quote",
            reason="An invented explanation.",
        )
    )
    assert json.loads(raw)["quote_verified"] is False
    assert not tools.evidence.verified
    assert events == ["引文原句未通过核对"]


def test_chinese_body_anchor_and_unresolved_same_year_suffix():
    page = {
        "heading": "PDF 第 3 页",
        "text": "接下来我们沿用张三等（2019）提出的分类方法，并进一步增加第四种类型。",
    }
    assert locate([page], work() | {"authors": ["张三"]})[0][1] == "张三等（2019"
    page["text"] = (
        "We follow Example et al., 2019a, and distinguish Example et al., 2019b."
    )
    assert not locate([page], work())
