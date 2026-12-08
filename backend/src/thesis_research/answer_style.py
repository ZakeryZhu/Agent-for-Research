"""User-facing prose rules, separate from evidence tracking and citation IDs."""

import re

ANSWER_STYLE = """
回答形式以用户本轮要求为准。要求两句话时就用两句自然、简洁的话，不把大量细节挤成长句，也不在两句后追加附录。要求翻译选中文字时直接给译文，不先说“你选中的是…”或复述选区；保留原文数字，不擅自校订或扩大为整篇论文核查。讲解或概括先讲内容，不先介绍当前文献的识别信息。
正文不展示内部 document_id、doc_ 哈希、Chunk ID、索引状态、“全篇可读／共读了多少页”等处理信息。Chunk ID 只放在规定的引用标记和末行 SOURCES 中，由界面转换为可点击引用。“给出来源引用”“附引用”“注明出处”只要求在相关句末写〔完整 Chunk ID〕让界面转换为作者年份链接，绝不等于要求独立的“来源引用：”段落或完整书目；必须把这种普通引文放在论述句末。只有用户明确要求完整书目、参考文献表、BibTeX 或某种书目格式时才展开书目。在其他情况下，不额外重复完整作者名单、标题、期刊、页码与 DOI，也不另加“来源说明”“来源与一处口径提醒”等段落；真实来源和阅读范围由“来源／过程”提供。
不要把普通概括、讲解、翻译扩展为数字一致性审查，不主动追加“摘要与正文有出入”“表格与正文不一致”等旁支核查。用户明确要求核查、勘误、比较数字、评议方法，或某一差异直接影响本轮所需结论时才讨论，并紧随相关结论简短说明。不得用这条规则掩盖证据不足或把错误数字当作确定事实；概括无需具体数值时，可准确概括趋势。文献自己的学术局限、用户请求的完整书目及与结论直接相关的必要限定仍应保留。
"""

_DOCUMENT = r"doc_[0-9a-f]{16}"
_OPERATIONAL_PAREN = re.compile(
    r"[（(]\s*"
    + _DOCUMENT
    + r"\s*[,，]\s*\d+\s*页\s*(?:全篇可读|全文可读|已读取|已读)\s*[）)]"
)
_STANDALONE_DOCUMENT = re.compile(
    r"(?<![A-Za-z0-9_])" + _DOCUMENT + r"(?![A-Za-z0-9_])"
)


def readable_body(text):
    """Hide only reserved machine document locators, never substantive caveats.

    Citation chunk locators are deliberately retained for the existing source
    audit/renderer. Saved model output and tool/evidence records are unchanged.
    """
    text = _OPERATIONAL_PAREN.sub("", text or "")
    return _STANDALONE_DOCUMENT.sub("该文献", text)
