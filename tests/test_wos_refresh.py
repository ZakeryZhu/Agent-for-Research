"""Exercise the store extension's record/temporary-link protocol, without a live site."""

import pytest

from thesis_research.paper_hunt import PaperHunt
from zotero_research.browser_reader import BrowserPaperReader
from zotero_research.online_routing import BrowserRoutes
from test_browser_bridge import FakeBinding, Tokenizer


class TextTokenizer(Tokenizer):
    def decode_bytes(self, tokens):
        return self.decode(tokens).encode()


RECORD = "https://www.webofscience.com/wos/woscc/full-record/WOS:000111"
PUBLISHER = "https://ct.prod.getft.io/"
LABEL = "Free Full Text from Publisher"
MISSING = "当前页面未找到此前记录的全文入口；请刷新来源链接后继续。"
EN_MISSING = "The previously recorded full-text link is absent from this page. Refresh the source links to continue."


def article(i=1):
    return dict(
        title=f"Investigating translation phenomena {i}",
        doi=f"10.1234/article.{i}",
        url=RECORD + str(i),
        abstract="A study of translation.",
    )


def record(i=1, name="old"):
    return dict(
        kind="article",
        url=article(i)["url"],
        candidates=[article(i)],
        links=[
            dict(text=LABEL, url=PUBLISHER + name + str(i)),
            dict(text="View Full Text on ProQuest", url="https://example.org/library"),
        ],
    )


def published(i=1):
    url = f"https://publisher.example/article/{i}"
    sections = [dict(title="Results", text="Measured lexical differences. " * 60)]
    return dict(
        kind="article",
        url=url,
        candidates=[dict(article(i), url=url, sections=sections)],
    )


def scenario(*responses):
    binding = FakeBinding(
        [
            dict(kind="results", candidates=[article(), article(2)]),
            record(),
            record(2),
            *responses,
        ]
    )
    binding.tab = dict(
        url="https://www.webofscience.com/wos/woscc/summary/results", title="WoS"
    )
    reader = BrowserPaperReader(binding, lambda: None, TextTokenizer())
    hits = reader.search("translation universals")["candidates"]
    for hit in hits:
        reader.exposed.add(hit["source"])
        reader.open_source(hit["url"], hit["source"])
    return reader, binding, hits[0]["source"], hits[1]["source"]


@pytest.mark.parametrize("error", [MISSING, EN_MISSING])
def test_return_to_first_record_follows_only_the_refreshed_publisher_link(error):
    reader, binding, source, second = scenario(
        dict(error=error), record(name="new"), published()
    )
    out = reader.open_source(PUBLISHER + "old1", source)
    assert out["url"] == PUBLISHER + "new1"
    assert out["availability"] == "article_body"
    assert reader.papers[source]["sections"] and not reader.papers[second].get(
        "sections"
    )
    assert [args["url"] for _, args in binding.calls[-3:]] == [
        PUBLISHER + "old1",
        RECORD + "1",
        PUBLISHER + "new1",
    ]
    assert binding.calls[-1][1]["from_url"] == RECORD + "1"
    assert binding.calls[-1][1]["expected_reading"]
    assert reader.papers[source]["source_links"][0]["url"] == PUBLISHER + "new1"
    assert reader.papers[second]["source_links"][0]["url"] == PUBLISHER + "old2"
    with pytest.raises(ValueError):
        reader.open_source(PUBLISHER + "old1", source)
    assert len(binding.calls) == 6


def test_automatic_body_read_refreshes_and_delivers_only_verified_sections():
    reader, binding, source, other = scenario(
        dict(error=MISSING), record(name="new"), published()
    )
    reader.read(source)
    reader.read(source)
    assert len(binding.calls) == 6
    assert reader.pages[source]
    assert not reader.papers[other].get("sections")


@pytest.mark.parametrize(
    "case",
    [
        "wrong_url",
        "wrong_doi",
        "wrong_title",
        "no_id",
        "unexpected_host",
        "wrong_label",
        "two_links",
        "same_link",
        "denied",
        "preview",
        "other_record",
        "no_record",
        "non_article",
        "wrong_candidate_url",
        "insecure",
    ],
)
def test_bad_refresh_cannot_navigate_or_merge(case):
    page = record(name="new")
    link = page["links"][0]
    item = page["candidates"][0]
    if case == "wrong_url":
        page["url"] = RECORD + "2"
    if case == "wrong_doi":
        item["doi"] = "10.1234/wrong"
    if case == "wrong_title":
        item.update(title="Different study", doi="")
    if case == "no_id":
        item.update(title="", doi="")
    if case == "unexpected_host":
        link["url"] = "https://ct.prod.getft.io.invalid/evil"
    if case == "insecure":
        link["url"] = "http://ct.prod.getft.io/evil"
    if case == "wrong_label":
        link["text"] = "View Full Text on ProQuest"
    if case == "two_links":
        page["links"].append(dict(text=LABEL, url=PUBLISHER + "ambiguous"))
    if case == "same_link":
        link["url"] = PUBLISHER + "old1"
    if case == "denied":
        page["status"] = "access_denied"
    if case == "preview":
        page["status"] = "preview_only"
    if case == "other_record":
        page["candidates"] = [article(2)]
    if case == "no_record":
        page["candidates"] = []
    if case == "non_article":
        page["kind"] = "results"
    if case == "wrong_candidate_url":
        item["url"] = RECORD + "2"
    reader, binding, source, _ = scenario(dict(error=MISSING), page)
    known = reader.known_urls()
    with pytest.raises(ValueError, match="全文入口"):
        reader.open_source(PUBLISHER + "old1", source)
    assert len(binding.calls) == 5
    assert reader.known_urls() == known
    assert not reader.papers[source].get("sections")


@pytest.mark.parametrize("error", ["timeout", "网站访问授权已被撤销", "用户取消"])
def test_other_errors_do_not_trigger_a_retry(error):
    reader, binding, source, _ = scenario(dict(error=error))
    with pytest.raises(ValueError, match=error):
        reader.open_source(PUBLISHER + "old1", source)
    assert len(binding.calls) == 4


def test_refreshed_link_cannot_loop():
    reader, binding, source, _ = scenario(
        dict(error=MISSING), record(name="new"), dict(error=MISSING)
    )
    with pytest.raises(ValueError, match="全文入口"):
        reader.open_source(PUBLISHER + "old1", source)
    assert len(binding.calls) == 6


def test_mismatched_publisher_content_is_never_attached_to_requested_record():
    reader, binding, source, other = scenario(
        dict(error=MISSING), record(name="new"), published(2)
    )
    result = reader.open_source(PUBLISHER + "old1", source)
    assert result["availability"] != "article_body"
    assert not any(reader.papers[s].get("sections") for s in [source, other])
    assert len(binding.calls) == 6


@pytest.mark.parametrize(
    "case", ["wrong_source", "different_site", "different_resolver", "unobserved"]
)
def test_no_refresh_for_other_origins_or_unobserved_targets(case):
    reader, binding, source, second = scenario(dict(error=MISSING))
    link = reader.papers[source]["source_links"][0]
    if case == "different_site":
        link["from_url"] = "https://unrelated.example/wos/woscc/full-record/WOS:0001111"
    if case == "different_resolver":
        link["url"] = "https://unrelated.example/else"
    url = link["url"] if case != "unobserved" else PUBLISHER + "unknown"
    with pytest.raises(ValueError):
        reader.open_source(url, second if case == "wrong_source" else source)
    assert len(binding.calls) == (3 if case == "unobserved" else 4)


class _Bridge:
    def public(self):
        return {"sessions": []}


RELATED = "在chrome打开的wos帮我找一篇同方向的文献 给我讲解全文"
CHALLENGE = dict(
    status="needs_user",
    access_state="verification_required",
    url="https://publisher.example/challenge",
)


@pytest.mark.parametrize(
    "question",
    [
        RELATED,
        "在 WoS 里随便找一篇论文",
        "在 Chrome 的 Web of Science 上帮我找一篇同方向的论文，读完全文给我讲讲。",
        "帮我在 Chrome 的 Web of Science 上找一篇跟我正在读的这篇研究方向相近的论文，读完全文给我讲讲。",
        "从chrome的wos找一篇与当前文献同方向的文献给我 要讲解全文",
        RELATED.replace("wos", "知网"),
        "WoS 选一篇相似的研究",
        "Find any related paper on Web of Science and read the full text.",
    ],
)
def test_discovery_keeps_verified_candidate(question, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    reader, binding, source, other = scenario(CHALLENGE, published())
    reader.routes = BrowserRoutes(_Bridge(), question)
    hunt = PaperHunt(reader, lambda *args: None)
    hunt.configure("choose_one", False)
    hunt.run("read", source, lambda: reader.read(source))
    assert (
        hunt.selected == source and reader.pages[source] and not reader.pages.get(other)
    )
    assert [name for name, _ in binding.calls[3:]] == ["open", "snapshot"]


@pytest.mark.parametrize(
    "question",
    [
        "WoS 帮我找这篇文献",
        "帮我查一下这篇引文",
        RELATED + "，只看第一篇",
        RELATED + " 不要换文献",
        RELATED + " 10.1234/article.1",
        RELATED + " https://example.com/test",
        RELATED + "，指定《翻译通论》",
        "Only read the first result, find a similar study on WoS",
        "Find a specific paper on WoS",
    ],
)
def test_no_substitutions_when_paper_is_pinned_or_wos_not_requested(
    question, monkeypatch
):
    monkeypatch.setattr("time.sleep", lambda _: None)
    reader, binding, source, other = scenario(CHALLENGE, published())
    reader.routes = BrowserRoutes(_Bridge(), question)
    hunt = PaperHunt(reader, lambda *args: None)
    hunt.configure("specific", True)
    hunt.run("read", source, lambda: reader.read(source))
    hunt.configure("choose_one", True)
    assert hunt.run("read", other, pytest.fail)["fulltext_status"] == "selected"
    assert hunt.selected == source and reader.pages[source]
    assert not reader.pages.get(other)


@pytest.mark.parametrize("refresh", [False, True])
def test_external_verification_resumes_the_refreshed_link(refresh, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    before = [dict(error=MISSING), record(name="new")] if refresh else []
    reader, binding, source, other = scenario(*before, CHALLENGE, published())
    reader.routes = BrowserRoutes(_Bridge(), RELATED)
    hunt = PaperHunt(reader, lambda *args: None)
    hunt.configure("choose_one", True)
    result = hunt.run(
        "open", source, lambda: reader.open_source(PUBLISHER + "old1", source)
    )
    assert result["availability"] == "article_body"
    assert "candidate" not in binding.calls[-1][1]
    assert binding.calls[-1][0] == "snapshot"
    assert not reader.papers[other].get("sections")
    assert len(binding.calls) == 5 + len(before)


def test_auto_read_is_only_for_an_exact_exposed_wos_record():
    reader, binding, source, other = scenario()
    reader.task_exposed = {source}
    url = article()["url"]
    assert reader.wos_read_target(url) == source
    assert not reader.wos_read_target(url, other)
    assert not reader.wos_read_target(article(2)["url"])
    assert not reader.wos_read_target(PUBLISHER + "old1", source)
    assert not reader.wos_read_target(url, source, location=2)
    assert not reader.wos_read_target(url, source, link_page=2)
    reader.read_limits = ("cnki.net",)
    assert not reader.wos_read_target(url)
    assert len(binding.calls) == 3


def test_cancel_during_verification_does_not_open_another_paper(monkeypatch):
    reader, binding, source, other = scenario(CHALLENGE)
    cancelled = []
    monkeypatch.setattr("time.sleep", lambda _: cancelled.append(True))

    def check():
        if cancelled:
            raise RuntimeError("user_cancelled")

    reader.check = check
    hunt = PaperHunt(reader, lambda *args: None)
    hunt.configure("choose_one", True)
    with pytest.raises(RuntimeError, match="user_cancelled"):
        hunt.run("read", source, lambda: reader.read(source))
    assert not hunt.clock.waiting and not hunt.excluded and not reader.pages.get(other)
    assert len(binding.calls) == 4


def test_long_verification_keeps_same_source(monkeypatch):
    now = [0]
    monkeypatch.setattr("time.monotonic", lambda: now[0])
    monkeypatch.setattr("time.sleep", lambda _: now.__setitem__(0, now[0] + 65))
    reader, binding, source, other = scenario(CHALLENGE, CHALLENGE, published())
    hunt = PaperHunt(reader, lambda *args: None)
    hunt.configure("choose_one", True)
    hunt.run("read", source, lambda: reader.read(source))
    assert hunt.clock.waited == 195 and not hunt.clock.waiting
    assert hunt.selected == source and reader.pages[source]
    assert not reader.pages.get(other)
    assert [action for action, _ in binding.calls[3:]] == [
        "open",
        "snapshot",
        "snapshot",
    ]


@pytest.mark.parametrize(
    "case",
    [
        "explicit",
        "login",
        "permission",
        "wos",
        "no_choice",
        "unverified_host",
        "stale_query",
        "tried",
    ],
)
def test_gates_that_still_require_the_original_user_action(monkeypatch, case):
    monkeypatch.setattr("time.sleep", lambda _n: None)
    challenge = CHALLENGE.copy()
    if case == "login":
        challenge.pop("access_state")
    if case == "permission":
        challenge.update(status="permission_required")
    if case == "wos":
        challenge.update(url="https://verify.webofscience.com/captcha")
    if case == "unverified_host":
        challenge.pop("url")
    reader, binding, source, other = scenario(challenge, published())
    reader.routes = BrowserRoutes(
        _Bridge(), "WoS 查这篇论文" if case == "explicit" else RELATED
    )
    if case == "no_choice":
        next(iter(reader.searches.values())).remove(other)
    if case == "stale_query":
        reader.search_query = "other"
    if case == "tried":
        reader._fulltext_attempts = {other: ["attempt"]}
    assert (
        reader.open_source(PUBLISHER + "old1", source)["availability"] == "article_body"
    )
    assert binding.calls[-1][0] == "snapshot"


PENDING = "检索结果尚未载入完成或仍显示旧检索；未将页面外壳当作空结果，请稍后重试"
CHANGED = "检索页在读取期间发生变化，请重新检索；未混入其他结果"
SUMMARY = "https://www.webofscience.com/wos/woscc/summary/123/relevance/1"
LATE = dict(
    url=SUMMARY,
    kind="results",
    candidates=[article()],
    query="Translation universals",
    page=1,
)


def delayed(*responses, host="www.webofscience.com"):
    binding = FakeBinding(list(responses))
    binding.tab = dict(url=f"https://{host}/search", title="Search")
    return BrowserPaperReader(binding, lambda: None, TextTokenizer()), binding


@pytest.mark.parametrize(
    "error",
    [
        PENDING,
        CHANGED,
        "The search page changed while being read. Search again; unrelated results have not been mixed in.",
        "Results are still loading or show an earlier search. Try again shortly; this has not been treated as an empty result.",
    ],
)
def test_completed_search_after_timeout_or_transition_uses_only_the_same_page(error):
    reader, binding = delayed(dict(error=error), LATE)
    data = reader.search("translation universals")
    assert data["candidates"][0]["url"] == article()["url"]
    assert [a for a, _ in binding.calls] == ["search", "snapshot"]
    assert (
        reader.search("translation universals")["candidates"][0]["url"]
        == article()["url"]
    )
    assert len(binding.calls) == 2


@pytest.mark.parametrize(
    "changes",
    [
        {"page": 2},
        {"url": SUMMARY[:-1] + "3"},
        {"url": SUMMARY.replace("123", "123/abc-456")[:-1] + "2"},
        {"url": SUMMARY.replace("123", "123/abc-456/unexpected")},
        {"page": None, "url": SUMMARY.split("/relevance")[0]},
        {"query": "old query"},
        {"url": SUMMARY.replace(".com/", ".com.invalid/")},
        {"url": RECORD},
        {"kind": "navigation"},
        {"status": "access_denied"},
        {"query": None},
        {"query": "translation universals (other)"},
        {"candidates": [dict(article(), url="https://example.org/unrelated")]},
        {"candidates": [dict(article(), url=RECORD.replace("https:", "http:"))]},
        {"candidates": [], "no_results": True},
    ],
)
def test_wrong_or_unconfirmed_page_is_never_cached(changes):
    reader, binding = delayed(dict(error=PENDING), dict(LATE, **changes))
    with pytest.raises(ValueError, match="检索结果尚未"):
        reader.search("translation universals")
    assert not reader.searches and not reader.papers and len(binding.calls) == 2


@pytest.mark.parametrize("case", ["other", "denied", "permission", "next"])
def test_no_extra_calls_outside_a_timed_out_first_wos_page(case):
    error = {"denied": "订阅受限", "permission": "授权失效"}.get(case, PENDING)
    reader, binding = delayed(
        dict(error=error),
        host="kns.cnki.net" if case == "other" else "www.webofscience.com",
    )
    if case == "next":
        reader.search_query = "translation universals"
        reader.search_page = 1
    with pytest.raises(ValueError, match=error):
        reader.search("translation universals", page=2 if case == "next" else 1)
    assert len(binding.calls) == 1


def test_lazy_render_and_verification_transition_never_repeat_the_query(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    shell = dict(LATE, kind="navigation", candidates=[])
    reader, binding = delayed(
        dict(CHALLENGE, url=SUMMARY),
        dict(error=CHANGED),
        shell,
        dict(LATE, loading=True),
        dict(LATE, query="translation universals (Topic)"),
    )
    assert (
        reader.search("translation universals")["candidates"][0]["url"]
        == article()["url"]
    )
    assert [a for a, _ in binding.calls] == ["search"] + ["snapshot"] * 4


def test_blank_shell_is_bounded_and_a_changed_summary_is_not_merged(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    shell = dict(LATE, kind="navigation", candidates=[])
    for responses in [
        [shell] * 6,
        [shell, dict(LATE, url=SUMMARY.replace("123", "400"))],
    ]:
        reader, binding = delayed(dict(error=PENDING), *responses)
        with pytest.raises(ValueError, match="检索结果尚未"):
            reader.search("translation universals")
        assert not reader.searches and not reader.papers
        assert len(binding.calls) == len(responses) + 1


def test_cancellation_stops_late_result_wait(monkeypatch):
    reader, binding = delayed(
        dict(error=PENDING), dict(LATE, kind="navigation", candidates=[])
    )

    def cancel(seconds):
        def cancelled():
            raise RuntimeError("cancelled")

        reader.check = cancelled

    monkeypatch.setattr("time.sleep", cancel)
    with pytest.raises(RuntimeError, match="cancelled"):
        reader.search("translation universals")
    assert len(binding.calls) == 2


@pytest.mark.parametrize(
    "challenge",
    [
        {"status": "needs_user", "message": "请在原浏览器完成登录"},
        {"status": "access_denied"},
        CHALLENGE,
    ],
)
def test_only_actual_denial_allows_switching(challenge, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    wait = challenge["status"] == "needs_user"
    after = [dict(status="access_denied")] if wait else []
    reader, binding, first, other = scenario(challenge, *after, published(2))
    hunt = PaperHunt(reader, lambda *args: None)
    hunt.configure("choose_one", True)
    assert (
        hunt.run("read", first, lambda: reader.read(first))["alternative_candidates"][
            0
        ]["source"]
        == other
    )
    hunt.run("read", other, lambda: reader.read(other))
    assert hunt.selected == other
    assert len(binding.calls) == 5 + int(wait)


def test_zero_in_live_title_needs_bound_snapshot_and_matching_query(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    shell = dict(LATE, candidates=[], kind="navigation")
    reader, binding = delayed(dict(error=PENDING), shell)
    binding.current_tab = lambda: dict(
        url=SUMMARY, title="Translation universals – 0 – Web of Science Core Collection"
    )
    data = reader.search("translation universals")
    assert not data["candidates"] and "0 条" in data["status"]
    assert [x for x, _ in binding.calls] == ["search", "snapshot"]


@pytest.mark.parametrize("same", [False, True])
@pytest.mark.parametrize("url", [SUMMARY, SUMMARY.replace("123", "123-abc/abc-456")])
def test_background_never_asks_for_focus_or_accepts_unrelated_results(
    monkeypatch, same, url
):
    monkeypatch.setattr("time.sleep", lambda _: None)
    page = dict(LATE, url=url, page=None)
    shell = dict(page, candidates=[], kind="navigation")
    reader, binding = delayed(dict(error=PENDING), *([shell] * 6), page)
    notes = []
    reader.notify = notes.append
    binding.current_tab = lambda: dict(
        url=url if same else url + "0",
        title="Translation universals – 108 – Web of Science Core Collection",
    )
    if same:
        data = reader.search("translation universals")
        assert len(data["candidates"]) == 1
        assert binding.calls[-1][0] == "open"
        assert binding.calls[-1][1]["url"] == url
    else:
        with pytest.raises(ValueError):
            reader.search("translation universals")
        assert not any(act == "open" for act, _ in binding.calls)
    assert not any("选中" in msg for msg in notes)
    assert sum(act == "search" for act, _ in binding.calls) == 1


def test_a_stalled_record_does_not_get_opened_twice(monkeypatch):
    from types import SimpleNamespace
    from zotero_research import wos_recovery

    reader, binding, source, other = scenario()
    now = [0]
    monkeypatch.setattr(wos_recovery, "time", SimpleNamespace(monotonic=lambda: now[0]))
    calls = []

    def slow(action, check, **args):
        calls.append(action)
        now[0] += 17
        check()
        pytest.fail("the stalled opening should have been cancelled")

    binding.request = slow
    hunt = PaperHunt(reader, lambda *a: None)
    hunt.configure("choose_one", True)
    for _ in range(2):
        result = hunt.run(
            "read", source, lambda: reader._request("open", url=RECORD + "1")
        )
        assert result["fulltext_status"] == "record_timeout"
        assert result["alternative_candidates"][0]["source"] == other
    assert calls == ["open"]


def test_repeat_stalled_wos_query_does_not_resubmit(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    shell = dict(LATE, candidates=[], kind="navigation")
    reader, binding = delayed(dict(error=PENDING), *([shell] * 6))
    hunt = PaperHunt(reader, lambda *a: None)
    hunt.configure("choose_one", True)
    for query in ("translation universals", "TRANSLATION  universals"):
        with pytest.raises(ValueError, match="精简主题词"):
            hunt.run("search", "", lambda: reader.search(query))
    assert sum(act == "search" for act, _ in binding.calls) == 1


@pytest.mark.parametrize(
    "case",
    [
        "match",
        "wos_only",
        "disabled",
        "site_only",
        "other_title",
        "other_doi",
        "retracted",
        "blocked_host",
        "lookup",
        "not_wos",
        "unavailable",
    ],
)
def test_public_copy_for_selected_wos_paper_only(monkeypatch, case):
    from thesis_research.openalex import OpenAlex, IndexUnavailable
    from zotero_research import public_pdf

    reader, binding, source, _ = scenario()
    reader.hunt = PaperHunt(reader, lambda *a: None)
    reader.hunt.configure("lookup" if case == "lookup" else "choose_one", True)
    reader.openalex_enabled = case not in {"disabled", "wos_only"}
    if case == "wos_only":
        reader.routes = BrowserRoutes(_Bridge(), RELATED)
        reader.routes.wos_copy_enabled = True
    if case == "site_only":
        reader.read_limits = ("webofscience.com",)
    paper = reader.papers[source]
    if case == "not_wos":
        paper["url"] = "https://example.org/publisher"
    calls, downloads = [], []
    url = "https://www.cambridge.org/core/publications/sample.pdf"

    def resolve(index, doi):
        calls.append(doi)
        assert index.remaining == 1
        if case == "unavailable":
            raise IndexUnavailable("offline")
        return dict(
            doi="10.1234/other" if case == "other_doi" else paper["doi"],
            title="Another study" if case == "other_title" else paper["title"],
            is_retracted=case == "retracted",
            pdf_url="https://example.org/file.pdf" if case == "blocked_host" else url,
        )

    def download(link, title, check, *, indexed):
        assert indexed and title == paper["title"]
        downloads.append(link)
        return link, published()["candidates"][0]["sections"]

    monkeypatch.setattr(OpenAlex, "resolve", resolve)
    monkeypatch.setattr(public_pdf, "read", download)
    for _ in range(2):
        assert reader._public_file(paper) == (case in {"match", "wos_only"})
    assert downloads == ([url] if case in {"match", "wos_only"} else [])
    assert len(calls) == int(case not in {"disabled", "site_only", "lookup", "not_wos"})
    assert not reader.delivered


@pytest.mark.parametrize("count", [0, 349, 1127])
@pytest.mark.parametrize("page", [1, 2])
def test_wait_for_extension_even_when_wos_tab_is_inactive(monkeypatch, count, page):
    reader, binding = delayed()
    query = "translation universals"
    if page == 2:
        reader.search_query, reader.search_page = query, 1
    now = [0]
    monkeypatch.setattr("time.monotonic", lambda: now[0])
    binding.current_tab = lambda: dict(
        url=SUMMARY if now[0] else binding.tab["url"],
        active=False,
        title=f"Translation universals – {count:,} – Web of Science",
    )

    def slow_response(action, check, **args):
        binding.calls.append((action, args))
        for t in (1, 3, 20, 29, 36):
            now[0] = t
            check()
        return dict(LATE, page=page, url=SUMMARY[:-1] + str(page))

    binding.request = slow_response
    hunt = PaperHunt(reader, lambda *a: None)
    hunt.configure("choose_one", True)
    data = hunt.run("search", "", lambda: reader.search(query, page=page))
    assert data["candidates"][0]["url"] == article()["url"]
    assert not hunt.stopped
    assert binding.calls == [
        ("search", {"query": query}) if page == 1 else ("next", {})
    ]


def test_inactive_wos_tab_can_recover_after_extension_reports_pending(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    shell = dict(LATE, candidates=[], kind="navigation")
    reader, binding = delayed(dict(error=PENDING), *([shell] * 6), LATE)
    binding.current_tab = lambda: dict(
        url=SUMMARY, active=False, title="Translation universals – 23 – Web of Science"
    )
    hunt = PaperHunt(reader, lambda *a: None)
    hunt.configure("choose_one", True)
    data = hunt.run("search", "", lambda: reader.search("translation universals"))
    assert data["candidates"][0]["url"] == article()["url"]
    assert not hunt.stopped
    assert [a for a, _ in binding.calls] == ["search"] + ["snapshot"] * 6 + ["open"]
    assert binding.calls[-1][1]["url"] == SUMMARY


@pytest.mark.parametrize("stop", ["cancel", "total"])
def test_wos_wait_keeps_user_cancellation_and_task_deadline(monkeypatch, stop):
    reader, binding = delayed()
    now = [0]
    monkeypatch.setattr("time.monotonic", lambda: now[0])

    def cancelled():
        if stop == "total" and now[0] == 181:
            raise RuntimeError("outer task safety")
        if stop == "cancel" and now[0] == 25:
            raise RuntimeError("cancelled by user")

    def slow_response(action, check, **args):
        binding.calls.append(action)
        for t in (25, 181):
            now[0] = t
            check()
        pytest.fail("expected cancellation or task deadline")

    reader.check = cancelled
    binding.request = slow_response
    hunt = PaperHunt(reader, lambda *a: None)
    hunt.configure("choose_one", True)

    def run():
        return hunt.run("search", "", lambda: reader.search("translation universals"))

    if stop == "cancel":
        with pytest.raises(RuntimeError, match="cancelled by user"):
            run()
    else:
        with pytest.raises(RuntimeError, match="outer task safety"):
            run()
    assert binding.calls == ["search"] and not reader.searches
