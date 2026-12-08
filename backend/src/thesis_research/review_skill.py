"""Optional task-local literature-review instructions; no model or data dependency."""

from pathlib import Path
import re

SKILL_PATH = Path(__file__).parent / "skills" / "literature-review" / "SKILL.md"
REVIEW_TERMS = r"综述|文献回顾|文獻回顧|文献述评|literature\s+review|review\s+(?:of|the)\s+literature"
REVIEW_NEGATION = re.compile(
    r"(?:不要|不用|无需|不必|别|不再|不|停止|取消)(?:再|继续)?(?:写|做|生成|撰写)?(?:这[篇份个]|文献)?(?:综述|文献回顾|文献述评)"
    r"|(?:do\s+not|don[\x27’]t|stop|no\s+more)\s+(?:write|writing|continue|continuing)?\s*(?:the\s+|a\s+)?literature\s+review",
    re.I,
)
CITATION_STYLE = re.compile(
    r"APA\s*\d*|MLA\s*\d*|Chicago|芝加哥|IEEE|Vancouver|温哥华|GB\s*/?\s*T\s*7714|"
    r"国标|Harvard|哈佛|Turabian|OSCOLA|作者.?年份|著者.?出版年|脚注|footnotes?",
    re.I,
)


def review_declined(question):
    return bool(REVIEW_NEGATION.search(str(question or "")))


def review_requested(question):
    text = str(question or "")
    if review_declined(text):
        return False
    return bool(re.search(REVIEW_TERMS, text, re.I))


def online_requested(question):
    text = str(question or "")
    if re.search(
        r"不要联网|不用联网|仅(?:用|使用)?(?:文献)?库|只(?:用|使用)?(?:文献)?库|offline\s+only",
        text,
        re.I,
    ):
        return False
    return bool(
        re.search(
            r"联网|网上|网络文献|在线文献|online\s+search|web\s+search|internet",
            text,
            re.I,
        )
    )


def load_review_skill(question, enabled=True, *, intent=None):
    if not enabled or not (
        intent.get("review") if intent is not None else review_requested(question)
    ):
        return ""
    try:
        text = SKILL_PATH.read_text("utf-8")
    except FileNotFoundError:
        return ""
    if text.startswith("---"):
        text = text.split("---", 2)[-1].strip()
    style = (intent or {}).get("citation_style")
    if style:
        text += "\n本次继承或明确指定的引文体例：" + style + "。优先遵循这一体例。"
    return "\n本轮启用可选文献综述技能（服从用户本轮要求；不是文献证据）：\n" + text
