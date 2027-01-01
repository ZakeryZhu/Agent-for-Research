"""WorkBuddy-only decisions for structured read calls in a live paper task."""

import re
from urllib.parse import parse_qsl, quote, unquote, urlsplit

from .client_actions import _public_url, _UNSAFE
from .client_permissions import requires_review
from .tool_contracts import PUBLIC_PAPER, validate_arguments


_PRIVATE = re.compile(
    r"token|credential|session|password|passwd|cookie|secret|signature|apikey|"
    r"authorization|bearer|privatekey|ticket|signed|redirect|callback|webhook|"
    r"^cfclearance$|^sid$|^jwt$|^key$|^auth$|^access$|^code$|^sig$|^sso$|"
    r"^url$|^uri$|^return|^next$|^target$|^action$|^method$|^cmd$|^command$|"
    r"^continue$|^destination$|^request$|^operation$|^op$|^state$|^xamz|^xgoog",
    re.I,
)
_MUTATION = re.compile(
    r"(?:^|[/_.-])(?:unsubscribe|authorize|subscribe|verify|activate|logout|"
    r"login|signin|signout|approve|reject|revoke|remove|edit|erase|delete|"
    r"destroy|patch|submit|transfer|billing|payments?|order|cart|basket|"
    r"purchase|profile|account|admin|api[-_]?keys?|oauth|password|reset|"
    r"send|invite|accept|confirm|callback|redirect|settings|upload|webhook|"
    r"session|credentials?|token|private|auth)(?:$|[/_.-])",
    re.I,
)


def task_reads(turn):
    """Use host capabilities, never the wording of a follow-up or a tool hint."""
    mcp = getattr(turn, "mcp", None) or {}
    reader = bool(mcp.get("env", {}).get("ZRA_PUBLIC_PAPER"))
    args = mcp.get("args", [])
    # On a short follow-up such as "继续", only the native web reader may
    # be available. Keep treating it as a task read without enabling MCP.
    live = bool(
        len(args) >= 4
        and args[-4] == "--task"
        and args[-3]
        and args[-2:] == ["mcp", "serve"]
    )
    return live or reader, reader


def public_page(url, *, index=False, allow_root=False):
    """A public resource, without credentials, alternate targets or actions.

    This only classifies the client's own WebFetch. It does not give the
    backend permission to fetch a new origin or forward any browser state.
    """
    if (
        not isinstance(url, str)
        or not url.isprintable()
        or len(url) > 4096
        or "#" in url
    ):
        return False
    # An encoded tilde is common in faculty home pages. Never decode
    # separators, traversal sequences, or nested URL escapes.
    base, sep, query = url.partition("?")
    if not base.isascii() or "|" in base:
        return False
    # Only normalize the validation copy. The client keeps the exact URL,
    # whether it serialized a list separator or a search term as UTF-8 escapes.
    url = re.sub("%7e", "~", base, flags=re.I) + sep + quote(query, safe="%=&-_.+,")
    if not _public_url(url):
        return False
    parts = urlsplit(url)
    host, path = parts.netloc.lower(), parts.path
    # WorkBuddy's native WebFetch returns content only. A paper's public
    # download route is a read, unlike a file write or a shell download.
    checked_path = re.sub(r"(?i)/download(?=/|[.](?:aspx?|php)$|$)", "/document", path)
    if (
        not re.fullmatch(r"[a-z]{2,63}", host.rsplit(".", 1)[-1])
        or host.endswith(
            (".arpa", ".invalid", ".test", ".example", ".corp", ".intranet")
        )
        or host.startswith(("localhost.", "metadata.", "intranet."))
        or (not path.strip("/") and not (allow_root and not sep))
        or "=" in path
        or _UNSAFE.search(checked_path)
        or _MUTATION.search(path)
        or re.search(r"[.](?:exe|msi|bat|cmd|ps1|js|sh|zip|dll|scr)$", path, re.I)
        or ";" in parts.query
    ):
        return False
    try:
        pairs = parse_qsl(
            parts.query,
            keep_blank_values=True,
            strict_parsing=True,
            max_num_fields=24,
            errors="strict",
        )
    except ValueError:
        return False
    seen = {}
    for key, value in pairs:
        normalized = re.sub(r"[-_.]", "", key).lower()
        if (
            not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_.-]{0,47}", key)
            or normalized in seen
            or _PRIVATE.search(normalized)
            or _UNSAFE.search(key)
            or _MUTATION.search(key)
            or not value.strip()
            or len(value) > (3000 if normalized in ("filter", "ids") else 512)
            or not value.isprintable()
            or unquote(value) != value
            or any(
                c in value
                for c in ("%", "&", "=", ";", "@", "\\", "?", "#", "//", "..")
            )
            or re.search(r"(?i)(?:https?|file|data|javascript|ftp):", value)
            or _MUTATION.search(value)
        ):
            return False
        if normalized in ("perpage", "limit", "pagesize") and not re.fullmatch(
            r"[1-9]|[1-4][0-9]|50", value
        ):
            return False
        if "|" in value and not (
            normalized in ("filter", "ids", "id", "doi", "query", "q", "search")
            and 1 < len(value.split("|")) <= 50
            and all(part.strip() for part in value.split("|"))
        ):
            return False
        seen[normalized] = value
    if index:
        # A work lookup can be a single key, a batch, a title search or a
        # page of edges. Do not treat arbitrary API endpoints as paper pages.
        if path.rstrip("/") != "/works" or set(seen) - {
            "filter",
            "search",
            "sort",
            "page",
            "perpage",
            "select",
        }:
            return False
        if "page" in seen and not re.fullmatch(r"[1-9][0-9]?", seen["page"]):
            return False
        if "filter" not in seen:
            return "search" in seen
        filters = seen["filter"].split(",")
        for pair in filters:
            name, _, values = pair.partition(":")
            if name in (
                "openalex_id",
                "openalex",
                "id",
                "ids.openalex",
                "cites",
                "cited_by",
                "related_to",
            ):
                if not all(
                    re.fullmatch(r"[Ww][0-9]{1,15}", i) for i in values.split("|")
                ):
                    return False
            elif name in ("doi", "ids.doi"):
                if not all(
                    re.fullmatch(r"10[.]\d{4,9}/[\w./()-]+", i)
                    for i in values.split("|")
                ):
                    return False
            elif (
                name
                not in (
                    "title.search",
                    "display_name.search",
                    "title_and_abstract.search",
                    "default.search",
                )
                or not values
            ):
                return False
    return True


def paper_read(name, args):
    """An exact call to our own reader, including WorkBuddy's deferred form."""
    if name == "DeferExecuteTool" and set(args) == {"toolName", "params"}:
        name, args = args["toolName"], args["params"]
    if (
        name != "mcp__agent_for_research__" + PUBLIC_PAPER.name
        or not isinstance(args, dict)
        or requires_review(args)
    ):
        return False
    try:
        params = validate_arguments(PUBLIC_PAPER.name, args)
    except ValueError:
        return False
    # The reader validates its own origins before any I/O. Unsupported
    # links produce the normal unavailable result, not a futile permission
    # question. The client can then use its own reader for the same paper.
    return public_page(params["url"]) and "?" not in params["url"]
