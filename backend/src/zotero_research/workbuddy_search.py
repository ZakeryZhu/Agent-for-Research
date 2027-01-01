"""Recognize a search control only in a fresh WorkBuddy visible DOM result."""

from dataclasses import dataclass, field
from html.parser import HTMLParser
import re
import time
from urllib.parse import urljoin, urlsplit, parse_qsl

from .workbuddy_reads import public_page

_FIELD = re.compile(
    r"search|query|keyword|检索|搜索|关键词|关键字|题名|篇名|检索词|文献名|"
    r"\b(?:q|kw|topic|title|doi|article title)\b",
    re.I,
)
_SUBMIT = re.compile(
    r"(?:search(?: (?:now|all|documents|publications|articles|papers|results|records))?|"
    r"find (?:papers|articles)|(?:开始|文献|立即|学术|高级)?(?:检索|搜索)|搜一搜|搜 索|查找)",
    re.I,
)
_PRIVATE = re.compile(
    r"passw|passwd|password|secret|credential|token|otp|captcha|authenticat|login|log.in|"
    r"e-?mail|phone|username|verify|verification|account|credit.card|验证码|验证|密码|"
    r"账户|账号|登录|付款|订单|邮箱|手机号|评论|留言|投稿|支付|地址|注册|订阅|删除|"
    r"save|delete|purchase|checkout|subscribe|comment|feedback|message|upload|payment",
    re.I,
)
_NODE = re.compile(r"[1-9][0-9]{0,9}")
_SENSITIVE = re.compile(
    r"[\x00-\x1f\x7f]|https?://|@|(?:bearer +|api[_ -]?key|password|cookie|token)\s*[:=]|"
    r"(?:sk-|eyJ)[a-z0-9_-]{14,}|[a-z0-9_-]{48,}",
    re.I,
)


def observed_article(url):
    """Return a comparison key only for article links seen in this browser.

    Opaque record identifiers can contain base64 padding. They are neither
    WebFetch targets nor credentials to copy into another tool or browser.
    """
    if (
        not isinstance(url, str)
        or not url.isascii()
        or len(url) > 4096
        or not url.isprintable()
    ):
        return None
    try:
        u = urlsplit(url)
        if (
            u.scheme != "https"
            or u.netloc != u.hostname
            or u.fragment
            or not u.query
            or not public_page("https://" + u.netloc + u.path)
            or not re.search(
                r"/(?:article|abstract|full-record|record|paper|publication|reader|document|detail)(?:/|$)",
                u.path,
                re.I,
            )
        ):
            return None
        args = parse_qsl(
            u.query,
            keep_blank_values=True,
            strict_parsing=True,
            max_num_fields=8,
            errors="strict",
        )
        if not args or len({k.lower() for k, _ in args}) != len(args):
            return None
        for k, v in args:
            if k.lower() not in {
                "v",
                "id",
                "record",
                "docid",
                "articleid",
                "filename",
                "dbname",
                "dbcode",
                "db",
                "lang",
                "version",
            }:
                return None
            if (
                not re.fullmatch(r"[a-zA-Z0-9_+./~-]{1,768}={0,2}", v)
                or ".." in v
                or "//" in v
            ):
                return None
        return u.netloc, u.path, tuple(args)
    except (ValueError, UnicodeError):
        return None


def _reader_link(parent, link, label):
    # The same endpoint also offers unrelated downloads. Only a visible
    # HTML-reading link on an actual CNKI record is an inline reader.
    try:
        src, dst = urlsplit(parent), urlsplit(link)
        return bool(
            src.scheme == dst.scheme == "https"
            and src.netloc in {"kns.cnki.net", "kns8.cnki.net"}
            and src.path.lower().startswith(
                ("/kcms2/article/abstract", "/kcms/detail/")
            )
            and dst.netloc == "bar.cnki.net"
            and dst.path == "/bar/download/order"
            and not dst.fragment
            and link.isascii()
            and link.isprintable()
            and re.fullmatch(
                r"id=(?:[0-9A-Za-z_+./~-]|%[0-9A-Fa-f]{2}){32,2048}={0,2}", dst.query
            )
            and not re.search(r"%(?:0[0-9a-f]|1[0-9a-f]|7f|26|23|25)", dst.query, re.I)
            and re.fullmatch(
                r"HTML\s*(?:全文)?阅读|在线阅读|阅读原文", label.strip(), re.I
            )
        )
    except (ValueError, TypeError):
        return False


def query_text(value):
    return (
        isinstance(value, str)
        and 0 < len(value) <= 300
        and value.isprintable()
        and any(c.isalpha() for c in value)
        and not _SENSITIVE.search(value)
    )


def node_key(key):
    """WorkBuddy serializes node IDs as either JSON integers or decimal strings."""
    if type(key) is int and 1 <= key <= 9999999999:
        return str(key)
    return key if isinstance(key, str) and _NODE.fullmatch(key) else ""


class _Node(HTMLParser):
    """Parse exactly one visible row. Reject duplicate attributes or embedded elements."""

    def __init__(self):
        super().__init__()
        self.tag = ""
        self.attrs = {}
        self.label = ""
        self.invalid = False

    def handle_starttag(self, tag, attrs):
        self.invalid |= bool(self.tag) or len(dict(attrs)) != len(attrs)
        self.tag = tag
        self.attrs = {k: v or "" for k, v in attrs}

    def handle_data(self, data):
        self.label += data


@dataclass
class Controls:
    url: str
    fields: set = field(default_factory=set)
    actions: set = field(default_factory=set)
    links: set = field(default_factory=set)
    records: dict = field(default_factory=dict)
    article_urls: dict = field(default_factory=dict)
    readers: dict = field(default_factory=dict)
    filled: bool = False
    focused: bool = False
    has_dom: bool = False
    observed: float = field(default_factory=time.monotonic)

    def observe(self, snapshot):
        self.fields.clear()
        self.actions.clear()
        self.links.clear()
        self.records.clear()
        self.article_urls.clear()
        self.readers.clear()
        self.filled = False
        self.focused = False
        self.observed = time.monotonic()
        self.has_dom = False
        if not isinstance(snapshot, str) or len(snapshot) > 600000:
            return
        self.has_dom = bool(snapshot.strip())
        seen = set()
        for row in snapshot.splitlines():
            row = row.strip()
            if len(row) > 4096 or not row.startswith(
                ("<input ", "<textarea ", "<button ", "<a ")
            ):
                continue
            node = _Node()
            try:
                node.feed(row)
                node.close()
            except (ValueError, AssertionError):
                continue
            attrs = node.attrs
            key = attrs.get("node_id", "")
            if not _NODE.fullmatch(key) or node.invalid:
                continue
            if key in seen:
                self.fields.discard(key)
                self.actions.discard(key)
                self.links.discard(key)
                self.records.pop(key, None)
                self.article_urls.pop(key, None)
                self.readers.pop(key, None)
                continue
            seen.add(key)
            if any(
                attrs.get(k, "false").lower() != "false"
                for k in (
                    "disabled",
                    "readonly",
                    "hidden",
                    "aria-disabled",
                    "aria-hidden",
                )
            ):
                continue
            if any(
                k.startswith("on") or k in {"formaction", "download"} for k in attrs
            ):
                continue
            hint = " ".join(
                attrs.get(k, "")
                for k in (
                    "name",
                    "role",
                    "id",
                    "placeholder",
                    "aria-label",
                    "title",
                    "autocomplete",
                )
            )
            if _PRIVATE.search(hint + " " + node.label):
                continue
            kind = attrs.get("type", "text").lower()
            if node.tag in {"input", "textarea"} and kind in {"search", "text"}:
                if (
                    kind == "search"
                    or attrs.get("role") == "searchbox"
                    or _FIELD.search(hint)
                ):
                    self.fields.add(key)
            elif node.tag == "a" and attrs.get("href"):
                try:
                    link = urljoin(self.url, attrs["href"])
                except ValueError:
                    continue
                record = observed_article(link)
                if _reader_link(self.url, link, node.label):
                    self.readers[key] = link
                    self.links.add(key)
                elif record and node.label.strip():
                    self.records[key] = record
                    self.article_urls[key] = link
                    self.links.add(key)
                elif public_page(link) and not _PRIVATE.search(link):
                    self.links.add(key)
            elif node.tag == "button" or (node.tag == "input" and kind == "submit"):
                labels = (
                    node.label,
                    attrs.get("aria-label", ""),
                    attrs.get("value", ""),
                )
                if any(_SUBMIT.fullmatch(s.strip()) for s in labels):
                    self.actions.add(key)

    def allows(self, op, data):
        if time.monotonic() - self.observed > 120:
            return False
        key = node_key(data.get("node_id"))
        if op == "tab_goto" and set(data) == {"url"}:
            dest = observed_article(data["url"])
            return bool(dest and dest in self.records.values()) or (
                isinstance(data["url"], str) and data["url"] in self.readers.values()
            )
        if op == "dom_cua_type":
            return self.focused and set(data) == {"text"} and query_text(data["text"])
        if op == "dom_cua_keypress":
            return self.filled and data in ({"keys": ["Enter"]}, {"keys": ["ENTER"]})
        if not isinstance(key, str):
            return False
        if op == "dom_cua_set_form_value":
            return (
                set(data) == {"node_id", "value"}
                and key in self.fields
                and query_text(data["value"])
            )
        if op == "dom_cua_click" and set(data) == {"node_id"}:
            return (
                key in self.links
                or key in self.fields
                or (self.filled and key in self.actions)
            )
        return False
