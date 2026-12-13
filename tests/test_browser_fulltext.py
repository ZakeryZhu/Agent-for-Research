import pytest
from zotero_research.browser_reader import BrowserPaperReader
from zotero_research.online_routing import AutoOnlinePaperReader, BrowserRoutes
from zotero_research.browser_bridge import BrowserBridge
from zotero_research.fulltext_links import ordered_links
from test_browser_bridge import FakeBinding, Tokenizer, candidate


@pytest.mark.parametrize("browser", ["Chrome", "Edge"])
def test_verification_waits_for_search_controls_before_retry(browser, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    binding = FakeBinding(
        [
            {"status": "needs_user", "retry_action": True},
            {"kind": "navigation", "loading": True},
            {"kind": "navigation", "search_ready": False},
            {"kind": "navigation", "search_ready": True},
            {"kind": "results", "candidates": [candidate()]},
        ]
    )
    binding.browser = browser
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    assert reader._request("search", query="rhetoric")["kind"] == "results"
    assert [action for action, args in binding.calls] == [
        "search",
        "snapshot",
        "snapshot",
        "snapshot",
        "search",
    ]


@pytest.mark.parametrize("browser", ["Chrome", "Edge"])
def test_verification_waits_for_article_after_empty_redirect(browser, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    article = {
        "kind": "article",
        "candidates": [
            candidate(
                sections=[{"title": "Results", "text": "Verified original body."}]
            )
        ],
    }
    binding = FakeBinding(
        [
            {"status": "needs_user"},
            {"kind": "navigation", "loading": True},
            {"kind": "navigation", "links": []},
            article,
        ]
    )
    binding.browser = browser
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    assert reader._request("open", url="https://publisher.example/article") == article
    assert [action for action, args in binding.calls] == [
        "open",
        "snapshot",
        "snapshot",
        "snapshot",
    ]


def test_empty_document_after_verification_is_a_load_failure(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    ticks = iter([0, 21])
    monkeypatch.setattr("time.monotonic", lambda: next(ticks))
    binding = FakeBinding(
        [{"status": "needs_user"}, {"kind": "navigation", "links": []}]
    )
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    with pytest.raises(ValueError, match="仍未载入"):
        reader._request("open", url="https://publisher.example/article")


@pytest.mark.parametrize("browser", ["Chrome", "Edge"])
def test_post_challenge_privacy_footer_does_not_finish_article_or_search(
    browser, monkeypatch
):
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    shell = {
        "kind": "navigation",
        "links": [{"url": "https://example.org/privacy", "text": "Privacy"}],
    }
    ready = {"kind": "article", "candidates": [candidate()]}
    binding = FakeBinding([{"status": "needs_user"}, shell, ready])
    binding.browser = browser
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    assert reader._request("open", url="https://publisher.example/article") == ready
    assert len(binding.calls) == 3
    results = {"kind": "results", "candidates": [candidate()]}
    binding = FakeBinding([{"status": "needs_user"}, shell, results])
    binding.browser = browser
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    assert reader._request("search", query="rhetoric") == results
    assert [action for action, _ in binding.calls] == ["search", "snapshot", "snapshot"]


def test_navigation_shell_is_not_cached_as_empty_search():
    binding = FakeBinding(
        [
            {"kind": "navigation", "links": []},
            {"kind": "results", "candidates": [candidate()]},
        ]
    )
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    with pytest.raises(ValueError, match="未确认无匹配"):
        reader.search("rhetoric")
    assert not reader.searches
    assert reader.search("rhetoric")["candidates"]


@pytest.mark.parametrize("browser", ["Chrome", "Edge"])
@pytest.mark.parametrize(
    "noise",
    [
        {"title": "正文", "text": "KEYWORDS:"},
        {"title": "Author information", "text": "University affiliations"},
        {
            "title": "正文",
            "text": "This is a preview of subscription content, log in via an institution to check access.",
        },
    ],
)
def test_legacy_nonbody_is_cleaned_before_deciding_to_stop_fetching(browser, noise):
    row = candidate()
    binding = FakeBinding(
        [
            {
                "kind": "article",
                "candidates": [
                    row
                    | {
                        "sections": [
                            {
                                "title": "Conclusion",
                                "text": "Verified actual body. " * 40,
                            }
                        ]
                    }
                ],
            }
        ]
    )
    binding.browser = browser
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    reader._ingest({"kind": "results", "candidates": [row]})
    source = next(iter(reader.papers))
    reader.exposed.add(source)
    reader.papers[source].update(
        sections=[noise],
        fetch_checked=True,
        body_read=True,
        browser_fulltext_status="body_available",
    )
    result = reader.read(source)
    assert len(binding.calls) == 1
    assert "Verified actual body." in result["passage"]["text"]
    assert not reader.papers[source].get("body_read")
    assert reader.papers[source]["browser_fulltext_status"] == "body_available"


def test_live_keywords_cannot_create_body_receipt_and_offers_real_alternatives():
    bad, good = candidate(1), candidate(2, snippet="Open access")
    binding = FakeBinding(
        [
            {"kind": "results", "candidates": [bad, good], "has_next": True},
            {
                "kind": "article",
                "candidates": [
                    bad | {"sections": [{"title": "正文", "text": "KEYWORDS:"}]}
                ],
            },
        ]
    )
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    search = reader.search("rhetoric")
    reader.accept_search(search)
    source = search["candidates"][0]["source"]
    result = reader.read(source)
    reader.accept(result)
    assert not result.get("passage") and not reader.papers[source].get("body_read")
    assert result["fulltext_status"] != "body_available"
    assert result["alternative_candidates"][0]["title"] == good["title"]
    assert (
        result["next_search"]["query"] == "rhetoric"
        and result["next_search"]["page"] == 2
    )


def test_fulltext_work_is_scoped_to_current_search_and_delivered_body():
    binding = FakeBinding(
        [{"kind": "results", "candidates": [candidate()], "has_next": True}]
    )
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    first = reader.search("阎连科")
    reader.accept_search(first)
    assert reader.search("阎连科")["next_page"] == 2
    assert len(binding.calls) == 1
    assert (
        reader.pending_fulltext_work("找阎连科的可读全文")[0]["next_search"]["page"]
        == 2
    )
    for question in (
        "总结已读文章",
        "找论文，只要摘要，不需要全文",
        "只检查第一篇检索结果是否有全文",
        "Find abstracts only; no full text",
    ):
        assert not reader.pending_fulltext_work(question)
    source = first["candidates"][0]["source"]
    reader.papers[source]["sections"] = [
        {"title": "Conclusion", "text": "Verified body. " * 50}
    ]
    reader.papers[source]["body_read"] = (
        True  # Old cached flag is not this task's delivery.
    )
    assert reader.pending_fulltext_work("找可读正文的论文")
    reader.task_reads[source] = {"abstract"}
    assert reader.pending_fulltext_work("找可读正文的论文")
    reader.task_reads[source] = {"body"}
    assert not reader.pending_fulltext_work("找可读正文的论文")


def test_fulltext_followup_matches_requested_site_aliases_and_subdomains():
    other = candidate(2, url="https://example.org/paper")
    binding = FakeBinding(
        [
            {"kind": "results", "candidates": [candidate()]},
            {"kind": "results", "candidates": [other]},
        ]
    )
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    reader.search("阎连科")
    binding.tab = {"url": "https://example.org/search", "title": "Journal"}
    source = reader.search("Yan Lianke")["candidates"][0]["source"]
    reader.papers[source]["sections"] = [{"title": "Results", "text": "Read body."}]
    reader.task_reads[source] = {"body"}

    for site in ("知网", "CNKI", "https://www.cnki.net/"):
        pending = reader.pending_fulltext_work(f"在{site} 查找论文全文")
        assert [item["domain"] for item in pending] == ["kns.cnki.net"]
    assert not reader.pending_fulltext_work("查找论文全文，不用去知网")


def test_fulltext_work_can_end_when_actual_results_have_no_more_paths():
    binding = FakeBinding(
        [
            {"kind": "results", "candidates": [candidate()], "has_next": False},
            {"kind": "article", "candidates": [candidate()], "status": "access_denied"},
        ]
    )
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    result = reader.search("阎连科")
    reader.accept_search(result)
    reader.read(result["candidates"][0]["source"])
    assert not reader.pending_fulltext_work("查找可读正文的论文")


def test_refined_query_success_satisfies_site_without_exhausting_older_query():
    binding = FakeBinding(
        [
            {"kind": "results", "candidates": [candidate()], "has_next": True},
            {"kind": "results", "candidates": [candidate(2)], "has_next": True},
        ]
    )
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    reader.search("阎连科")
    result = reader.search("阎连科 翻译")
    source = result["candidates"][0]["source"]
    reader.papers[source]["sections"] = [
        {"title": "结论", "text": "Actual verified body."}
    ]
    reader.task_reads[source] = {"conclusion"}
    assert not reader.pending_fulltext_work("查找一篇可读正文的相关论文")


@pytest.mark.parametrize("browser", ["Chrome", "Edge"])
def test_search_uses_search_tab_instead_of_active_cnki_html_reader(browser):
    bridge = BrowserBridge()
    bridge.register(
        {
            "browser": browser,
            "tabs": [
                {
                    "id": 1,
                    "url": "https://kns.cnki.net/reader/xml?article=1",
                    "active": True,
                },
                {
                    "id": 2,
                    "url": "https://kns.cnki.net/kns8s/search",
                    "suspended": True,
                },
                {
                    "id": 3,
                    "url": "https://bar.cnki.net/bar/ErrorMsg.html",
                    "active": True,
                },
            ],
        }
    )
    routes = BrowserRoutes(bridge, browser + " 知网")
    assert routes.bind("cnki.net").tab_id == 2
    routes.close()


@pytest.mark.parametrize("browser", ["Chrome", "Edge"])
def test_cached_abstract_follows_html_and_only_counts_delivered_body(browser):
    original = candidate(abstract="Original abstract")
    target = "https://kns.cnki.net/reader/xml?article=1"
    binding = FakeBinding(
        [
            {
                "kind": "article",
                "url": target,
                "candidates": [
                    original
                    | {
                        "url": target,
                        "sections": [
                            {"title": "结语", "text": "Verified original body. " * 40}
                        ],
                    }
                ],
            }
        ]
    )
    binding.browser = browser
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    reader._ingest({"kind": "article", "candidates": [original]})
    s = next(iter(reader.papers))
    p = reader.papers[s]
    reader.accept_search({"candidates": reader._catalogue_entries([p])})
    p["source_links"] = [
        {"url": "https://example.com/nav/" + str(i), "text": "Navigation"}
        for i in range(40)
    ] + [{"url": target, "text": "HTML阅读"}]
    p["browser_fulltext_attempts"] = [
        target
    ]  # prior task's failed attempts do not poison a new run
    result = reader.read(s)
    assert binding.calls == [("open", {"url": target, "expected_body": True})]
    assert "Verified original body" in str(result)
    assert not p.get("body_read") and not p.get("conclusion_read")
    reader.accept(result)
    assert p.get("conclusion_read")
    assert not p.get("abstract_only")


def test_fulltext_links_precede_navigation_without_promoting_ad_pdf():
    links = [
        {"url": "https://ads.example/a.pdf", "text": "广告 PDF下载"},
        {"url": "https://example.com/nav", "text": "Home"},
        {"url": "https://publisher.example/read", "text": "Full text at publisher"},
        {"url": "https://kns.cnki.net/pdf", "text": "PDF下载"},
        {"url": "https://kns.cnki.net/html", "text": "HTML阅读"},
    ]
    assert [l["text"] for l in ordered_links(links)][:3] == [
        "HTML阅读",
        "PDF下载",
        "Full text at publisher",
    ]


def test_repository_full_article_and_bibliography_doi_priorities():
    from zotero_research.fulltext_links import reading_priority

    assert reading_priority({"text": "Free Published Article From Repository"}) > 0
    assert reading_priority({"text": "Full Article"}) > 0
    assert (
        reading_priority(
            {"text": "Crossref", "url": "https://doi.org/10.1234/unrelated"}
        )
        == 0
    )
    assert reading_priority({"text": "PDF • 305.1 KB"}) == 90
    assert reading_priority({"text": "Related PDF • 305.1 KB"}) == 0


def test_subscription_notice_has_no_body_receipt_or_site_success():
    row = candidate()
    binding = FakeBinding(
        [
            {"kind": "results", "candidates": [row], "has_next": True},
            {
                "kind": "article",
                "candidates": [
                    row
                    | {
                        "sections": [
                            {
                                "title": "正文",
                                "text": "This is a preview of subscription content, log in via an institution to check access.",
                            }
                        ]
                    }
                ],
            },
        ]
    )
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    found = reader.search("rhetoric")
    reader.accept_search(found)
    source = found["candidates"][0]["source"]
    result = reader.read(source)
    reader.accept(result)
    assert not result.get("passage") and not reader.papers[source].get("body_read")
    assert result["fulltext_status"] == "preview_only"
    assert "订阅内容预览" in result["status"]
    assert (
        reader.pending_fulltext_work("检索一篇能读正文的论文")[0]["next_search"]["page"]
        == 2
    )


def test_pdf_viewer_menu_link_continues_from_index_to_verified_pdf(monkeypatch):
    row = candidate()
    gateway = "https://gateway.example/full-text"
    viewer = "https://publisher.example/reader/paper"
    pdf = "https://publisher.example/paper.pdf?download=true"
    binding = FakeBinding(
        [
            {
                "kind": "article",
                "url": row["url"],
                "candidates": [row],
                "links": [{"url": gateway, "text": "Free Full Text From Publisher"}],
            },
            {
                "kind": "navigation",
                "url": viewer,
                "links": [{"url": pdf, "text": "PDF • 305.1 KB"}],
            },
        ]
    )
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    rows = reader._ingest({"kind": "results", "candidates": [row]})
    source = rows[0]["source"]
    reader.accept_search({"candidates": reader._catalogue_entries(rows)})
    pdf_calls = []

    def read_pdf(binding, url, title, check, **kwargs):
        pdf_calls.append((url, title, kwargs["from_url"]))
        return [
            {"title": "PDF 第 1 页", "text": "Actual verified paper body. " * 40}
        ], False

    monkeypatch.setattr("zotero_research.browser_pdf.read_browser_pdf", read_pdf)
    result = reader.read(source, section=1)
    assert "Actual verified paper body." in result["passage"]["text"]
    assert pdf_calls == [(pdf, row["title"], viewer)]
    assert binding.calls[1][1]["expected_reading"] is True
    assert reader.papers[source]["browser_fulltext_status"] == "body_available"


def test_preview_does_not_follow_bibliography_doi_as_fulltext():
    row = candidate(doi="10.1234/target")
    binding = FakeBinding(
        [
            {
                "kind": "article",
                "url": row["url"],
                "status": "preview_only",
                "candidates": [row],
                "links": [
                    {
                        "url": "https://doi.org/10.1234/unrelated",
                        "text": "https://doi.org/10.1234/unrelated",
                    }
                ],
            }
        ]
    )
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    rows = reader._ingest({"kind": "results", "candidates": [row]})
    source = rows[0]["source"]
    reader.exposed.add(source)
    assert not reader.read(source).get("passage")
    assert len(binding.calls) == 1


def test_missing_body_is_not_reported_as_missing_subscription():
    reader = BrowserPaperReader(FakeBinding([]), lambda: None, Tokenizer())
    reader._ingest(
        {"kind": "article", "candidates": [candidate(abstract="Abstract only")]}
    )
    s = next(iter(reader.papers))
    reader.exposed.add(s)
    result = reader.read(s)
    assert result["fulltext_status"] == "no_reading_link"
    assert result["availability"] == []
    assert "当前页面未发现" in result["status"]
    assert not reader.papers[s].get("body_read")


@pytest.mark.parametrize("browser", ["Chrome", "Edge"])
def test_restricted_candidate_does_not_prevent_reading_next_search_result(browser):
    unavailable = candidate(1, title="Restricted paper")
    readable = candidate(2, title="Relevant readable paper")
    binding = FakeBinding(
        [
            {
                "url": unavailable["url"],
                "kind": "navigation",
                "status": "access_denied",
                "candidates": [],
                "message": "This content is not available within the institution.",
            },
            {
                "url": readable["url"],
                "kind": "article",
                "candidates": [
                    readable
                    | {
                        "sections": [
                            {
                                "title": "Interpretation",
                                "text": "Verified scholarly argument. " * 30,
                            }
                        ]
                    }
                ],
            },
        ]
    )
    binding.browser = browser
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    rows = reader._ingest({"kind": "results", "candidates": [unavailable, readable]})
    reader.accept_search({"candidates": reader._catalogue_entries(rows)})
    first = reader.read(rows[0]["source"])
    assert first["fulltext_status"] == "access_denied" and not first.get("passage")
    second = reader.read(rows[1]["source"], section=1)
    assert "Verified scholarly argument" in second["passage"]["text"]
    reader.accept(second)
    assert not rows[0].get("body_read") and rows[1]["body_read"]
    assert len(binding.calls) == 2


def test_reader_rejects_unrelated_fulltext_and_does_not_retry_same_link():
    target = "https://publisher.example/article"
    binding = FakeBinding(
        [
            {
                "kind": "article",
                "url": target,
                "candidates": [
                    candidate(2, sections=[{"title": "Body", "text": "Wrong paper"}])
                ],
            }
        ]
    )
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    reader._ingest({"kind": "article", "candidates": [candidate(abstract="abstract")]})
    s = next(iter(reader.papers))
    reader.exposed.add(s)
    reader.papers[s]["source_links"] = [{"url": target, "text": "Full text"}]
    reader.read(s)
    reader.read(s)
    assert len(binding.calls) == 1 and not reader.papers[s].get("sections")


def test_wos_publisher_followup_preserves_original_browser_binding():
    origin = "https://www.webofscience.com/wos/woscc/full-record/123"
    target = "https://publisher.example/article"
    binding = FakeBinding(
        [
            {
                "url": target,
                "kind": "article",
                "candidates": [
                    candidate(
                        url=target,
                        sections=[
                            {"title": "Conclusion", "text": "Original paper body " * 40}
                        ],
                    )
                ],
            }
        ]
    )
    binding.browser = "Edge"
    binding.describe = lambda: {"browser": "Edge"}

    class Routes:
        sites = ["webofscience.com"]
        requested = ["webofscience.com"]
        requested_urls = set()
        tabs = []
        sessions = [1]

        def __init__(self):
            self.domains = []

        def matches(self, domain):
            return [True]  # another browser has the publisher open

        def bind(self, domain, *args):
            self.domains.append(domain)
            return binding

    routes = Routes()
    reader = AutoOnlinePaperReader(None, routes, lambda: None, Tokenizer())
    reader._ingest(
        {"kind": "article", "candidates": [candidate(url=origin, abstract="abstract")]}
    )
    s = next(iter(reader.papers))
    reader.exposed.add(s)
    reader.papers[s]["source_links"] = [
        {"url": target, "text": "Full text at publisher"}
    ]
    reader.read(s)
    assert routes.domains and set(routes.domains) == {"webofscience.com"}
    assert reader.papers[s]["sections"]


def test_cached_body_with_missing_year_refreshes_metadata_once(monkeypatch):
    from zotero_research.browser_bridge import BrowserBinding
    from thesis_research.tinyfish import EXTRACTOR_VERSION

    bridge = BrowserBridge()
    bridge.register(
        {
            "browser": "Chrome",
            "tabs": [{"id": 1, "url": "https://publisher.example/search"}],
        }
    )
    reader = AutoOnlinePaperReader(
        None,
        BrowserRoutes(bridge, "Chrome https://publisher.example/"),
        lambda: None,
        Tokenizer(),
    )
    entry = candidate(
        url="https://publisher.example/article/1",
        sections=[{"title": "Conclusion", "text": "Verified body. " * 50}],
    )
    reader._ingest({"kind": "article", "candidates": [entry]})
    source = next(iter(reader.papers))
    reader.exposed.add(source)
    reader.papers[source].update(
        year=None, fetch_checked=True, extractor_version=EXTRACTOR_VERSION
    )
    calls = []

    def request(binding, action, check, **kwargs):
        calls.append(action)
        return {"kind": "article", "url": entry["url"], "candidates": [entry]}

    monkeypatch.setattr(BrowserBinding, "request", request)
    reader.read(source)
    reader.read(source)
    assert calls == ["open"]
    assert reader.papers[source]["year"] == "2025"


@pytest.mark.parametrize("gated", [False, True])
def test_reuse_unlocked_body_only_in_the_selected_browser(monkeypatch, gated):
    from zotero_research.browser_bridge import BrowserBinding

    title = "Research source for full text"
    bridge = BrowserBridge()
    for browser, offset in [("Chrome", 0), ("Edge", 10)]:
        bridge.register(
            {
                "browser": browser,
                "tabs": [
                    {
                        "id": 1 + offset,
                        "url": "https://kns.cnki.net/kns8s/search",
                        "title": "Search",
                    },
                    {
                        "id": 2 + offset,
                        "url": "https://kns.cnki.net/reader/xml?paper=1",
                        "title": "HTML阅读-" + title,
                    },
                ],
            }
        )
    calls = []

    def request(binding, action, check, **kwargs):
        calls.append((binding.browser, binding.tab_id, action))
        return {
            "kind": "article",
            "status": "needs_user" if gated else "ready",
            "candidates": [
                candidate(
                    title=title,
                    url="https://kns.cnki.net/reader/xml?paper=1",
                    sections=[
                        {"title": "Conclusion", "text": "Actual original conclusion."}
                    ],
                )
            ],
        }

    monkeypatch.setattr(BrowserBinding, "request", request)
    close = BrowserBinding.close
    monkeypatch.setattr(
        BrowserBinding, "close", lambda binding, **kwargs: close(binding)
    )
    routes = BrowserRoutes(bridge, "Chrome 知网")
    reader = AutoOnlinePaperReader(None, routes, lambda: None, Tokenizer())
    reader._ingest(
        {
            "kind": "article",
            "candidates": [
                candidate(
                    title=title,
                    url="https://kns.cnki.net/kcms2/article/abstract?paper=1",
                )
            ],
        }
    )
    source = next(iter(reader.papers))
    reader.exposed.add(source)
    result = reader.read(source)
    assert calls == [("Chrome", 2, "snapshot")]
    assert bool(result.get("passage")) is not gated
    routes.close()


def test_verification_resumes_same_pdf_action_and_handles_a_second_challenge(
    monkeypatch,
):
    monkeypatch.setattr("time.sleep", lambda _: None)
    binding = FakeBinding(
        [
            {"status": "needs_user", "retry_action": True, "message": "Verification"},
            {"status": "needs_user"},
            {"kind": "article"},
            {
                "status": "needs_user",
                "retry_action": True,
                "message": "Next verification",
            },
            {"kind": "article"},
            {"status": "pdf_ready", "ticket": "checked", "size": 10},
        ]
    )
    notices = []
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer(), notices.append)
    result = reader._request("read_pdf", url="https://publisher.example/paper.pdf")
    assert result["status"] == "pdf_ready" and len(notices) == 2
    assert [action for action, _ in binding.calls] == [
        "read_pdf",
        "snapshot",
        "snapshot",
        "read_pdf",
        "snapshot",
        "read_pdf",
    ]


def test_subscription_restriction_stops_pdf_attempt_and_is_not_reported_as_broken_link():
    target = "https://publisher.example/paper"
    binding = FakeBinding(
        [
            {
                "kind": "article",
                "url": target,
                "status": "access_denied",
                "message": "Publisher explicitly requires subscription",
                "candidates": [candidate(url=target, abstract="Abstract only")],
                "links": [],
            }
        ]
    )
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    reader._ingest({"kind": "article", "candidates": [candidate(abstract="Abstract")]})
    source = next(iter(reader.papers))
    reader.exposed.add(source)
    reader.papers[source]["source_links"] = [
        {"url": target, "text": "Full text at publisher"}
    ]
    result = reader.read(source)
    assert result["fulltext_status"] == "access_denied" and result["availability"] == []
    assert "requires subscription" in result["status"] and len(binding.calls) == 1


def test_explicit_pdf_open_uses_pdf_transport_not_dom_anchor(monkeypatch):
    from zotero_research import browser_pdf

    calls = []

    def pdf(binding, url, title, check, **kwargs):
        calls.append((url, kwargs["from_url"]))
        return [
            {"title": "Conclusion", "text": "Verified original evidence. " * 40}
        ], False

    monkeypatch.setattr(browser_pdf, "read_browser_pdf", pdf)
    reader = BrowserPaperReader(FakeBinding([]), lambda: None, Tokenizer())
    reader._ingest({"kind": "article", "candidates": [candidate(abstract="Abstract")]})
    source = next(iter(reader.papers))
    reader.exposed.add(source)
    url = "https://publisher.example/article.pdf"
    origin = "https://publisher.example/article"
    reader.papers[source]["source_links"] = [
        {"url": url, "text": "PDF", "from_url": origin}
    ]
    result = reader.open_source(url, source)
    assert result["availability"] == "article_body" and calls == [(url, origin)]
    assert reader.papers[source]["sections"] and not reader.papers[source].get(
        "body_read"
    )


@pytest.mark.parametrize("now_allowed", [True, False])
def test_prior_access_denial_is_rechecked_after_login_without_repeated_requests(
    now_allowed,
):
    row = candidate(abstract="Original abstract")
    page = {"kind": "article", "url": row["url"], "candidates": [row]}
    if now_allowed:
        row["sections"] = [
            {"title": "Conclusion", "text": "Verified body after login. " * 40}
        ]
    else:
        page.update(status="access_denied", message="Subscription is still required")
    binding = FakeBinding([page])
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    reader._ingest(
        {"kind": "article", "candidates": [candidate(abstract="Cached abstract")]}
    )
    source = next(iter(reader.papers))
    reader.exposed.add(source)
    reader.papers[source].update(
        browser_access_status="access_denied", browser_access_message="Old denial"
    )
    first = reader.read(source)
    second = reader.read(source)
    assert len(binding.calls) == 1
    assert bool(first.get("passage")) is now_allowed
    assert bool(second.get("passage")) is now_allowed
    if not now_allowed:
        assert first["status"] == "Subscription is still required"


@pytest.mark.parametrize("browser", ["Chrome", "Edge"])
def test_library_resolver_index_doi_and_pdf_keep_the_same_source(browser, monkeypatch):
    record = "https://lib.hust.edu.cn/asset/detail/0/123"
    resolver = "https://lib.hust.edu.cn/down?id=123"
    index = "https://www.scopus.com/pages/publications/456"
    doi = "10.25145/j.cedille.2026.29.12"
    pdf = "https://riull.ull.es/paper.pdf"
    row = candidate(
        title="Translation and society",
        url=record,
        alternate_titles=["Traducción y sociedad"],
    )
    binding = FakeBinding(
        [
            {
                "kind": "article",
                "url": record,
                "candidates": [row],
                "links": [{"url": resolver, "text": "电子馆藏：Scopus期刊"}],
            },
            {
                "kind": "article",
                "url": index,
                "candidates": [row | {"url": index, "doi": doi}],
                "links": [{"url": "https://doi.org/" + doi, "text": "DOI"}],
            },
            {"kind": "navigation", "url": pdf, "links": [{"url": pdf, "text": "PDF"}]},
        ]
    )
    binding.browser = browser
    reader = BrowserPaperReader(binding, lambda: None, Tokenizer())
    reader.allowed_urls.add(record)
    opened = reader.open_source(record)
    assert opened["availability"] != "article_body"
    source = opened["candidates"][0]["source"]
    reader.exposed.add(source)
    calls = []

    def read_pdf(binding, url, title, check, **kwargs):
        calls.append((url, kwargs["alternate_titles"]))
        return [
            {"title": "PDF 第 3 页", "text": "Verified original introduction. " * 40}
        ], False

    monkeypatch.setattr("zotero_research.browser_pdf.read_browser_pdf", read_pdf)
    result = reader.read(source, section=1)
    assert "Verified original introduction." in result["passage"]["text"]
    assert calls == [(pdf, ["Traducción y sociedad"])]
    assert [args.get("from_url") for action, args in binding.calls] == [
        None,
        record,
        index,
    ]
    assert reader.papers[source]["doi"] == doi
    assert len(reader.papers) == 1
    reader.accept(result)
    assert reader.task_reads[source] & {"body", "ending", "conclusion"}


def test_pdf_identity_accepts_observed_original_title_but_rejects_unrelated_titles():
    from pathlib import Path
    from test_browser_pdf import PDFBinding
    from zotero_research.browser_pdf import read_browser_pdf

    data = (Path(__file__).parent / "mac_fixtures/native-table.pdf").read_bytes()
    sections, truncated = read_browser_pdf(
        PDFBinding(data),
        "https://example.com/paper.pdf",
        "English catalogue translation",
        lambda: None,
        alternate_titles=["Mac 研究流程测试"],
    )
    assert sections and not truncated
    with pytest.raises(ValueError, match="未核对到目标题名"):
        read_browser_pdf(
            PDFBinding(data),
            "https://example.com/paper.pdf",
            "Wrong paper",
            lambda: None,
            alternate_titles=["Another unrelated title"],
        )
