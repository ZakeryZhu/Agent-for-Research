"""Natural citation requests from sequential Zotero conversations."""

from types import SimpleNamespace

import pytest

from thesis_research import lineage
from thesis_research.citation_shortlist import applies
from zotero_research.continuity import plan_for


@pytest.mark.parametrize(
    "prefix",
    [
        "引用当前这篇论文的前十篇有哪些？",
        "引用了我正在读的这篇文章的前十篇有哪些？",
        "列出引用我选中文献的前十篇。",
        "请列出引用过这篇论文的前十篇。",
        "帮我查下我正在读的这篇论文的被引情况，列出前十篇。",
        "有哪些文献引用了我现在打开的这篇论文？列出前十篇。",
        "List the top 10 papers citing the selected paper.",
    ],
)
def test_metadata_and_mixed_questions(prefix):
    options = dict(direction="citations", depth=1, limit=10)
    assert plan_for(None, None, prefix)["options"] == options
    q = prefix + "挑其中一篇，读完全文给我讲讲。"
    assert plan_for(None, None, q) is None
    assert lineage.api_trace_allowed(q)
    assert lineage.lookup_options(q) == options
    assert applies(SimpleNamespace(question=q, local=["selected"]))
    assert not applies(SimpleNamespace(question=q, local=["one", "two"]))


@pytest.mark.parametrize(
    "q",
    [
        "在 arXiv 找到这一篇吗？要是只有引用它的文章就不用讲了。",
        "只要这篇原作，不要给我引用了这篇文章的其他论文。",
        "引用当前这篇论文用什么格式？",
        "帮我按 APA 格式引用当前这篇文献。",
        "不要联网。谁引用了这篇文章？",
        "只在本地看一下谁引用了本研究",
        "我只想在 Chrome 里搜 WoS 的同类研究。",
        "去知网查一篇同方向论文的全文。",
        "翻译本文第三段。",
        "Please format these citations in APA style.",
        "What is the citation format?",
    ],
)
def test_no_citation_route(q):
    assert not lineage.requested(q)
    assert not lineage.api_trace_allowed(q)
    assert not lineage.index_lookup(q)


def test_model_can_choose_without_forcing_a_network_search():
    q = "后来有多少研究把这个成果列作引用？顺便讲讲其中一篇。"
    assert not lineage.index_lookup(q)
    assert lineage.api_trace_allowed(q)
    assert not lineage.api_trace_allowed("不要使用 OpenAlex。" + q)


def test_direction_and_restrictions_survive():
    q = "当前这篇文章引用了哪些文献？只列前五篇。"
    assert lineage.lookup_options(q)["direction"] == "references"
    assert lineage.index_lookup(q)
    assert lineage.index_lookup("谁引用了这篇？不要看全文。")
    assert lineage.index_lookup("不用浏览器直接告诉我谁引用了这篇。")
    assert lineage.requested("谁引用了它？只列前五篇，不要列出参考文献。")
    assert (
        lineage.lookup_options("谁引用了它？只列前五篇，不要列出参考文献。")[
            "direction"
        ]
        == "citations"
    )
