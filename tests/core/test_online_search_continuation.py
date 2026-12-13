"""Replay an early 'site has no access' answer through the actual Agent loop."""

from langchain_core.messages import AIMessage
from test_prompt_cache_layout import (
    CapturedModel,
    call,
    prepare,
    USAGE,
    assert_complete_tool_groups,
)
from zotero_research.browser_reader import BrowserPaperReader


class Binding:
    browser = "Chrome"
    tab = {"url": "https://publisher.example/search", "title": "Literature search"}

    def __init__(self, results):
        self.results = iter(results)
        self.calls = []

    def request(self, action, check, **args):
        check()
        self.calls.append((action, args))
        return next(self.results)


def paper(number, **changes):
    return {
        "title": "A study of rhetoric " + str(number),
        "url": f"https://publisher.example/article/{number}",
        "authors": ["Test Author"],
        "year": "2025",
        **changes,
    }


def final(text):
    return AIMessage(
        content="RESEARCH_COMPLETE: " + text + "\nSOURCES:", usage_metadata=USAGE
    )


def test_real_loop_rejects_premature_failure_then_reads_next_page(tmp_path):
    question = (
        "Find a paper with readable full text about rhetoric on publisher.example."
    )
    binding = Binding(
        [
            {"kind": "results", "candidates": [paper(1)], "has_next": True},
            {
                "kind": "article",
                "candidates": [paper(1)],
                "status": "access_denied",
                "message": "This article requires access.",
            },
            {
                "kind": "results",
                "candidates": [paper(2, snippet="Open access")],
                "has_next": False,
            },
            {
                "kind": "article",
                "candidates": [
                    paper(
                        2,
                        sections=[
                            {
                                "title": "Conclusion",
                                "text": "Actual scholarly argument about rhetoric. "
                                * 40,
                            }
                        ],
                    )
                ],
            },
        ]
    )

    def script(step, messages):
        if step == 1:
            return call(
                "search_online_papers",
                {"query": "rhetoric", "domains": ["publisher.example"]},
                "search-1",
            )
        if step == 2:
            return call("read_online_paper", {"source": "〔网1〕"}, "read-1")
        if step == 3:
            return final(
                "The entire website has no full-text access; ask the user to copy it."
            )
        if step == 4:
            assert (
                "next_search" in messages[-1].content and "page" in messages[-1].content
            )
            return call(
                "search_online_papers",
                {"query": "rhetoric", "domains": ["publisher.example"], "page": 2},
                "search-2",
            )
        if step == 5:
            return call("read_online_paper", {"source": "〔网2〕"}, "read-2")
        assert step == 6
        return final(
            "The retrieved article provides an actual scholarly argument.〔网2〕"
        )

    model = CapturedModel(script)
    _, store, tid, agent = prepare(
        tmp_path,
        model,
        question=question,
        history_text="A prior website search failed. No further action was taken.",
    )
    reader = BrowserPaperReader(binding, lambda: None, agent._tokenizer)
    outcome = agent.run(tid, question, online_reader=reader)
    assert outcome["status"] == "completed"
    assert "entire website" not in outcome["result"]
    assert reader.task_reads["〔网2〕"] & {"body", "conclusion"}
    assert [a for a, _ in binding.calls] == ["search", "open", "next", "open"]
    for request in model.requests:
        assert_complete_tool_groups(request["messages"])


def test_noncompliant_model_stops_as_incomplete_without_inventing_permissions(tmp_path):
    question = "检索可读正文的相关论文"
    binding = Binding([{"kind": "results", "candidates": [paper(1)], "has_next": True}])

    def script(step, messages):
        if step == 1:
            return call("search_online_papers", {"query": "rhetoric"}, "search-1")
        return final("No permission for the entire publisher.")

    model = CapturedModel(script)
    _, _, tid, agent = prepare(tmp_path, model, question=question)
    outcome = agent.run(
        tid,
        question,
        online_reader=BrowserPaperReader(binding, lambda: None, agent._tokenizer),
    )
    assert len(model.requests) == 5
    assert outcome["end_reason"] == "online_search_incomplete"
    assert "未核验候选或下一页" in outcome["result"]
    assert "No permission" not in outcome["result"]


def test_catalogue_search_does_not_inherit_fulltext_requirement_from_scope_note(
    tmp_path,
):
    question = "通过华科图书馆全部检索查找 rhetoric，仅列第一页的标题和记录链接。"
    binding = Binding([{"kind": "results", "candidates": [paper(1)], "has_next": True}])

    def script(step, messages):
        if step == 1:
            return call("search_online_papers", {"query": "rhetoric"}, "search-1")
        assert step == 2, "A catalogue-only task must not retry full-text discovery"
        return final(
            "A study of rhetoric 1 https://publisher.example/article/1 〔网1〕"
        )

    model = CapturedModel(script)
    _, _, tid, agent = prepare(tmp_path, model, question=question)
    # ResearchService appends the library scope to the model-facing question.
    model_question = question + "\n\n当前文献研究范围：题名已经确认，正文须读取核对。"
    outcome = agent.run(
        tid,
        model_question,
        online_reader=BrowserPaperReader(binding, lambda: None, agent._tokenizer),
    )
    assert outcome["status"] == "completed"
    assert [action for action, _ in binding.calls] == ["search"]
    assert len(model.requests) == 2


def test_general_search_finishes_after_reading_a_paper_from_another_site(tmp_path):
    question = "Find one recent machine learning paper and read its full text."
    article = paper(
        2,
        url="https://arxiv.org/abs/2612.00001",
        sections=[
            {"title": "Results", "text": "Actual machine learning results. " * 50}
        ],
    )

    binding = Binding(
        [
            {"kind": "results", "candidates": [paper(1)], "has_next": True},
            {"kind": "results", "candidates": [article], "has_next": False},
            {"kind": "article", "candidates": [article]},
        ]
    )

    def script(step, messages):
        if step == 1:
            return call(
                "search_online_papers", {"query": "machine learning"}, "search-1"
            )
        if step == 2:
            binding.tab = {"url": "https://arxiv.org/search", "title": "arXiv"}
            return call(
                "search_online_papers", {"query": "machine learning arxiv"}, "search-2"
            )
        if step == 3:
            return call(
                "read_online_paper",
                {
                    "source": "〔网2〕",
                    "section": 1,
                    "purpose": "Verify the machine learning results in the original paper.",
                },
                "read-2",
            )
        if step == 4:
            delivered = [m.content for m in messages if m.type == "tool"][-1]
            assert "Actual machine learning results" in delivered, delivered
        assert step == 4, messages[-1].content
        return final("This paper reports actual machine learning results.〔网2〕")

    model = CapturedModel(script)
    _, _, tid, agent = prepare(tmp_path, model, question=question)
    reader = BrowserPaperReader(binding, lambda: None, agent._tokenizer)
    outcome = agent.run(tid, question, online_reader=reader)
    assert outcome["status"] == "completed"
    assert reader.task_reads["〔网2〕"] & {"body", "conclusion", "ending"}
    assert not reader.pending_fulltext_work(question)
    # Reading another site's paper cannot satisfy an explicit site requirement.
    assert (
        reader.pending_fulltext_work(
            "Find one paper on publisher.example and read its full text."
        )[0]["domain"]
        == "publisher.example"
    )
    for request in model.requests:
        assert_complete_tool_groups(request["messages"])
