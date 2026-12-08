"""Article identity, link following, delivery receipts and persisted fetch reuse."""

import json

import pytest
import tiktoken

from thesis_research import tinyfish, online_history
from thesis_research.online_locator import locate
from test_online_review_coverage import Store


TITLE = "Images of National Politics: English Translation and Reception of Fiction"
TITLE2 = "A Different Article about Translation"


def article(title=TITLE, author="Chunli Shen", marker="TARGET"):
    return (
        f"# {title}\n\n{author}\n\n## Abstract\n\n"
        f"{marker} original abstract explains the study and its findings.\n\nKeywords: translation\n\n"
        "1 Introduction\n\n"
        + f"{marker} scholarly argument with actual evidence. " * 15
        + "\n\n2 Conclusion\n\n"
        + f"{marker} conclusion about translation. " * 10
        + "\n\nReferences\n\nA Scholar (2020). A cited work.\n\n"
    )


def paper(title=TITLE, url="https://journal.example.org/issue.pdf#page=78"):
    return {
        "source": "〔网1〕",
        "title": title,
        "url": url,
        "authors": ["C Shen"],
        "year": 2021,
        "venue": "A Journal",
        "snippet": "",
        "pdf_url": url if ".pdf" in url else "",
    }


def reader(papers=()):
    r = tinyfish.OnlinePaperReader(
        "synthetic-only",
        list(papers),
        lambda: None,
        tiktoken.get_encoding("cl100k_base"),
    )
    r.catalogue()
    r.accept_catalogue()
    return r


def test_target_after_80k_located_without_toc_or_neighbour_articles():
    text = (
        f"# Contents\n\n{TITLE} ........ 69\n\n"
        + article(TITLE2, "Other Author", "BEFORE") * 90
        + article().replace(
            "English Translation and Reception", "English Translation\nand Reception"
        )
        + article(TITLE2, marker="AFTER")
    )
    result = locate(
        paper(), {"title": "Translation Quarterly, entire issue", "text": text}
    )
    assert result["start"] > 80000
    assert result["status"] == "located"
    extracted = tinyfish._read_record({"text": result["text"]})
    assert extracted["abstract"].startswith("TARGET")
    body = str(extracted["sections"])
    assert "TARGET conclusion" in body and "BEFORE" not in body and "AFTER" not in body


def test_toc_and_reference_mentions_are_not_the_target_article():
    for mention in [
        f"{TITLE} ........ 69",
        f"069 {TITLE}",
        f"Shen discusses {TITLE} in this chapter.",
    ]:
        text = (
            "# Contents\n\n"
            + mention
            + "\n\n"
            + article(TITLE2, "Other Author", "WRONG")
        )
        assert (
            locate(paper(), {"title": "Collected articles", "text": text})["status"]
            != "located"
        )


def test_multiple_target_positions_require_selection_and_valid_index():
    record = {
        "title": "Collected versions",
        "text": article(marker="FIRST") + article(marker="SECOND"),
    }
    result = locate(paper(), record)
    assert (
        result["status"] == "article_location_ambiguous"
        and len(result["candidates"]) == 2
    )
    assert "SECOND original abstract" in locate(paper(), record, choice=2)["text"]
    with pytest.raises(ValueError):
        locate(paper(), record, choice=3)


def test_shared_issue_url_is_cached_but_different_articles_do_not_merge(monkeypatch):
    a, b = paper(), paper(TITLE2, "https://journal.example.org/issue.pdf#page=99")
    assert not tinyfish.same_paper(a, b)
    calls = []

    def fetch(*args, **kwargs):
        assert kwargs["json"]["links"] is True
        calls.append(kwargs["json"]["urls"])
        return {
            "results": [
                {"url": u, "title": "Issue", "text": article() + article(TITLE2)}
                for u in kwargs["json"]["urls"]
            ]
        }

    monkeypatch.setattr(tinyfish, "_request_json", fetch)
    cache = {}
    first, _ = tinyfish.fetch_papers("", [a], [], lambda: None, cache=cache)
    second, count = tinyfish.fetch_papers("", [b], [], lambda: None, cache=cache)
    assert len(calls) == 1 and count == 0
    assert first[0]["abstract"].startswith("TARGET") and second[0]["sections"]
    calls.clear()
    both, count = tinyfish.fetch_papers("", [a, b], [], lambda: None, cache={})
    assert count == 1 and len(calls[0]) == 1 and all(p["sections"] for p in both)


def test_repository_title_abstract_and_separate_links_are_recognized():
    p = paper(title="Attention Is All You Need", url="https://arxiv.org/abs/1706.03762")
    record = {
        "url": p["url"],
        "title": p["title"],
        "text": "# Computer Science > Computation and Language\n\n# Title:Attention Is All You Need\n\n"
        "View a PDF of the paper titled Attention Is All You Need, by Ashish Vaswani\n\n"
        "> Abstract:The Transformer uses attention mechanisms and has better translation quality.\n\n"
        "## Submission history\n\n1 June 2017\n\n## Access Paper:\n\nView PDF\n\n"
        "https://doi.org/10.48550/arXiv.1706.03762",
        "links": [
            "https://arxiv.org/pdf/1706.03762",
            "/html/1706.03762v7",
            "http://127.0.0.1/private",
        ],
    }
    located = locate(p, record)
    assert located["status"] == "located"
    reading = tinyfish._read_record(record | {"text": located["text"]})
    assert reading["abstract"].startswith("The Transformer") and not reading.get(
        "sections"
    )
    links = tinyfish.source_links(record)
    assert links[0]["url"] == "https://arxiv.org/pdf/1706.03762"
    assert len(links) == 3 and not any("127.0.0.1" in link["url"] for link in links)


def test_landing_page_to_pdf_without_body_delivery_and_reuse_after_restart(
    tmp_path, monkeypatch
):
    landing = "https://repository.example.org/item/123"
    pdf = "https://repository.example.org/files/article.pdf"
    p = paper(url=landing)
    calls = []

    def fetch(*args, **kwargs):
        calls.extend(kwargs["json"]["urls"])
        return {
            "results": [
                {
                    "url": url,
                    "title": TITLE,
                    "text": f"# {TITLE}\n\n[Download full text](../../files/article.pdf)\n\n[Private](http://127.0.0.1/private)"
                    if url == landing
                    else article(),
                }
                for url in kwargs["json"]["urls"]
            ]
        }

    monkeypatch.setattr(tinyfish, "_request_json", fetch)
    r = reader([p])
    opened = r.open_source(landing, p["source"])
    assert opened["availability"] == "no_article_text_recognized"
    assert opened["links"] == [{"label": "Download full text", "url": pdf}]
    assert not r.open_source(pdf, p["source"])["cached"]
    assert len(r.papers) == 1 and r.coverage()["body_papers_read"] == 0
    accepted = r.open_source(pdf, p["source"])
    assert accepted["cached"] and "passage" not in accepted
    r.accept_search(accepted)
    assert (
        r.coverage()["original_abstracts_read"] == 1
        and r.coverage()["body_papers_read"] == 0
    )
    r.accept(r.read(p["source"]))
    assert r.coverage()["body_papers_read"] == 1
    with pytest.raises(ValueError):
        r.open_source("https://invented.example.org/nope", p["source"])
    store = Store(tmp_path / "sources.sqlite")
    online_history.save(r, store, "chat-a", "task-a")
    # A pasted URL in a later question uses the same pre-agent fetch cache too.
    cached_papers, fetched = tinyfish.fetch_papers(
        "", [p], [pdf], lambda: None, cache=online_history.fetch_cache(store, "chat-a")
    )
    assert fetched == 0 and cached_papers[0]["sections"]
    restored = reader()
    online_history.restore(restored, store, "chat-a", "task-b")
    assert restored.open_source(pdf, p["source"])["cached"] and calls == [landing, pdf]
    assert restored.coverage()["body_papers_read"] == 0
    other = reader()
    online_history.restore(other, store, "chat-b", "task-c")
    assert not other.fetch_cache
    with pytest.raises(ValueError):
        other.open_source(pdf)


def test_links_pagination_and_insufficient_input_never_mark_abstract_read(monkeypatch):
    url = "https://repository.example.org/item"
    p = paper(url=url)
    r = reader([p])
    text = (
        article()
        + "\n"
        + "\n".join(f"[Version {i}](../files/{i}.pdf)" for i in range(28))
    )
    r.fetch_cache[tinyfish._canonical_url(url)] = {
        "url": url,
        "final_url": url,
        "title": TITLE,
        "text": text,
    }
    result = r.open_source(url, p["source"])
    assert len(result["links"]) == 12 and result["next_link_page"] == 2
    assert len(r.open_source(url, p["source"], link_page=3)["links"]) == 4
    fitted = r.fit_open(result, 120)
    assert "abstract" not in json.dumps(fitted)
    r.accept_search(fitted)
    assert r.coverage()["original_abstracts_read"] == 0


def test_wrong_article_and_failed_http_never_replace_target(monkeypatch):
    url = "https://repository.example.org/item"
    r = reader([paper(url=url)])
    for status in (200, 403):
        r.fetch_cache.clear()
        monkeypatch.setattr(
            tinyfish,
            "_request_json",
            lambda *a, **k: {
                "results": [
                    {
                        "url": url,
                        "title": TITLE2,
                        "text": article(TITLE2, "Other Author", "WRONG"),
                        "status_code": status,
                    }
                ]
            },
        )
        result = r.open_source(url, "〔网1〕")
        assert not result["candidates"] and not r.papers["〔网1〕"].get("sections")
        assert r.coverage()["body_papers_read"] == 0
