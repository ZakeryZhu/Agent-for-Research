"""Additional read-only operations for WorkBuddy's full-access mode."""

from dataclasses import replace
import os
from pathlib import Path
import re
from urllib.parse import parse_qsl, urlsplit

from .client_actions import _public_url, tool_action
from .client_interaction import claude_request, literature_tool
from .client_permissions import requires_review, verified_read
from .workbuddy_reads import paper_read, public_page, task_reads
from .workbuddy_plugins import browser_prompt, browser_read, reading_hint

# The desktop bridge's WebFetch is a text reader. Opening a PDF in it often
# prompts the agent to download the file and run a chain of local commands.
CITATIONS = (
    "For a citation network, start with Zotero trace_citations on the selected paper. "
    "Omit seed for the current selection; use direction='citations' for citing works, "
    "and pass an explicit DOI, title or work ID only as seed, never title or doi. "
    "If a preprint DOI is unmatched, try its exact title once as seed. If title search is "
    "unavailable, use WebSearch to verify the published DOI against the title and authors. "
    "For public article metadata use WebFetch on https://api.openalex.org/works/https://doi.org/<doi> "
    "and match the returned title and work ID. For citing papers use WebFetch on "
    "https://api.openalex.org/works?filter=cites:W123&sort=cited_by_count:desc&per_page=5"
    "&select=id,title,doi,publication_year,cited_by_count "
    "with the actual work ID and requested limit. Include select on the first lookup to "
    "avoid truncated lists. Cite the public source. Respect rate limits; do not retry "
    "rejected identifiers, wait via commands or search session directories.\n"
)
READING = (
    "When the user specifies a browser or database, use that authorized session "
    "and retrieve an actual record there first. Check the available native tools. "
    "If the requested session is unavailable, say so immediately. Do not pass off "
    "an indexed article, public search, or publisher page as a search of that database. "
    "Otherwise use native WebSearch for discovery. "
    "For public links or remaining gaps try read_public_paper before WebFetch. If unavailable, "
    "prefer the article's full HTML (e.g. arxiv.org/html/<paper-id>); search by title for "
    "an open HTML version if a publisher link or PDF is binary, short or abstract-only. "
    "An unsupported_public_link cannot be fixed by asking for permission. Switch "
    "to native WebFetch for that source or its public HTML version. Never repeat "
    "an unavailable method for the same URL or request shell access to read a PDF. "
    "Check the title, authors and version. For a summary, ask WebFetch for a concise "
    "outline across the whole paper including methods, results and limitations. "
    "For article lookup and reading, do not use "
    "shell commands, local downloads, installed utilities or browser control unless the "
    "user specifically asks. Read long tool results from this session's own tool-results "
    "text files if necessary. Never treat snippets or abstracts as full text.\n"
)


def reading_prompt(turn):
    if turn.permissions.metadata_only:
        return turn.prompt
    instructions = browser_prompt(turn)
    if turn.permissions.mode != "full":
        return instructions + turn.prompt
    citations = turn.mcp.get("env", {}).get("ZRA_CITATION_TASK")
    return instructions + (CITATIONS if citations else "") + READING + turn.prompt


_ARXIV = r"\d{4}\.\d{4,5}(?:v[1-9]\d*)?"
_ARTICLE = {
    "openalex.org": r"/(?:works/)?W[0-9]{1,15}/?",
    "www.semanticscholar.org": r"/paper/(?:[a-zA-Z0-9_-]+/)?[a-f0-9]{40}/?",
    "arxiv.org": rf"/(?:html|abs|pdf)/{_ARXIV}(?:\.pdf)?/?",
    "www.arxiv.org": rf"/(?:html|abs|pdf)/{_ARXIV}(?:\.pdf)?/?",
    "aclanthology.org": r"/(?:\d{4}\.[a-z0-9-]+\.\d+|[A-Z]\d{2}-\d{4})(?:/|\.pdf)?",
    "openreview.net": r"/(?:forum|pdf)\?id=[a-zA-Z0-9_-]{4,100}",
    "journals.plos.org": r"/[a-z]+/article(?:/file)?\?id=10\.1371/journal\.[a-z]+\.\d+(?:&type=printable)?",
    "pubmed.ncbi.nlm.nih.gov": r"/\d+/?",
    "pmc.ncbi.nlm.nih.gov": r"/articles/PMC\d+/?",
    "doi.org": r"/10\.\d{4,9}/[a-zA-Z0-9._/-]+",
    "proceedings.neurips.cc": r"/(?:paper_files/paper|paper)/\d{4}/(?:file|hash)/[a-f0-9]{32}[-a-zA-Z0-9_]*\.(?:pdf|html)",
    "proceedings.mlr.press": r"/v\d+/(?:[a-z0-9]+/)?[a-z0-9]+\.(?:html|pdf)",
    "www.nature.com": r"/articles/[a-zA-Z0-9-]+(?:\.pdf)?",
    "link.springer.com": r"/(?:article|chapter|content/pdf)/10\.\d{4,9}/[a-zA-Z0-9._-]+",
}


def _openalex(url):
    """A public work by id/DOI or one page of citation edges. No arbitrary query keys."""
    path, sep, query = url.partition("?")
    route = path.removeprefix("https://api.openalex.org/works")
    if route and not (
        re.fullmatch(r"/W[0-9]{1,15}", route)
        or re.fullmatch(
            r"/(?:https://doi[.]org/|doi:)10[.][0-9]{4,9}/[a-zA-Z0-9._/-]{1,220}", route
        )
        and _public_url("https://doi.org/10." + route.split("10.", 1)[1])
    ):
        return False
    if not sep:
        return bool(route)
    try:
        entries = parse_qsl(
            query,
            strict_parsing=True,
            keep_blank_values=True,
            max_num_fields=5,
            errors="strict",
        )
    except ValueError:
        return False
    allowed = {
        "select": r"[a-z_]+(?:,[a-z_]+){0,24}",
        "filter": r"(?:cites|cited_by):(?:https://openalex[.]org/)?W[0-9]{1,15}",
        "sort": r"(?:cited_by_count|publication_date):(?:asc|desc)",
        "per_page": r"(?:[1-9]|[1-4][0-9]|50)",
        "page": r"[1-9][0-9]?",
    }
    values = {k.replace("-", "_"): v for k, v in entries}
    return (
        bool(entries)
        and len(values) == len(entries)
        and (set(values) == {"select"} if route else "filter" in values)
        and all(k in allowed and re.fullmatch(allowed[k], v) for k, v in values.items())
    )


def article(url):
    if isinstance(url, str) and url.startswith("https://api.openalex.org/works"):
        return (
            len(url) <= 4096
            and url.isascii()
            and url.isprintable()
            and " " not in url
            and "#" not in url
            and _openalex(url)
        )
    if isinstance(url, str) and "#" in url:
        # An HTML section anchor stays on the same paper. No query, script
        # or arbitrary fragment is allowed in the anchor.
        page, _, anchor = url.partition("#")
        if not (
            re.fullmatch(
                rf"https://(?:www\.)?arxiv\.org/html/{_ARXIV}/?", page, re.ASCII
            )
            and re.fullmatch(
                r"(?:Appendix|Section|S|A|B|C|D|F|T|E|bib)[A-Za-z0-9._-]{1,80}", anchor
            )
        ):
            return False
        url = page
    if not _public_url(url):
        return False
    parts = urlsplit(url)
    pattern = _ARTICLE.get(parts.netloc.lower())
    return bool(
        pattern
        and re.fullmatch(pattern, url[len("https://") + len(parts.netloc) :], re.ASCII)
    )


def _result_file(path, projects, session):
    # WorkBuddy stores oversized web responses as text. Restrict access to
    # a single regular result file in the exact live session, never a glob.
    if not isinstance(path, str) or not re.fullmatch(r"[0-9a-fA-F-]{32,36}", session):
        return False
    try:
        target = Path(path)
        if not target.is_absolute() or ".." in target.parts:
            return False
        parts = target.relative_to(projects).parts
        if (
            len(parts) != 4
            or parts[1:3] != (session, "tool-results")
            or not re.fullmatch(r"[a-zA-Z0-9_-]{1,255}", parts[0])
            or not re.fullmatch(r"[A-Za-z0-9_-]{5,160}\.txt", parts[3])
        ):
            return False
        base = (
            Path("\\\\?\\" + str(projects))
            if os.name == "nt" and projects.drive.endswith(":")
            else projects
        )
        probe = base
        for name in parts:
            probe = probe / name
            if probe.is_symlink() or getattr(probe, "is_junction", lambda: False)():
                return False
        return (
            probe.is_file()
            and probe.stat().st_nlink == 1
            and probe.resolve(strict=True).is_relative_to(base.resolve(strict=True))
        )
    except (OSError, ValueError, RuntimeError):
        return False


def _read(name, args, projects, session, *, web=False, reader=False):
    if reader and paper_read(name, args):
        return True
    if name == "WebSearch" and set(args) == {"query", "mode"}:
        return args["mode"] in ("lite", "standard") and bool(
            tool_action(name, {"query": args["query"]})
        )
    if name == "WebFetch":
        return (
            set(args) in ({"url"}, {"url", "prompt"})
            and isinstance(args.get("prompt", ""), str)
            and (
                article(args["url"])
                or (
                    web
                    and isinstance(args["url"], str)
                    and public_page(
                        args["url"],
                        index=args["url"]
                        .lower()
                        .startswith("https://api.openalex.org/"),
                    )
                )
            )
        )
    if name == "ToolSearch" and set(args) == {"tool_names"}:
        tools = args["tool_names"]
        return (
            isinstance(tools, list)
            and 0 < len(tools) <= 32
            and all(
                isinstance(t, str)
                and (
                    t in ("WebSearch", "WebFetch")
                    or t.startswith("mcp__agent_for_research__")
                    and literature_tool(t)
                )
                for t in tools
            )
        )
    if name == "Read" and set(args) <= {"file_path", "offset", "limit"}:
        return all(
            type(x) is int and x >= 0 for k, x in args.items() if k != "file_path"
        ) and _result_file(args.get("file_path"), projects, session)
    if name == "Grep" and set(args) <= {
        "path",
        "pattern",
        "-A",
        "-B",
        "-C",
        "-i",
        "-n",
        "output_mode",
        "head_limit",
        "offset",
        "context",
        "multiline",
    }:
        return (
            isinstance(args.get("pattern"), str)
            and len(args["pattern"]) <= 512
            and args.get("output_mode", "content")
            in ("content", "count", "files_with_matches")
            and all(
                isinstance(v, (bool, int))
                for k, v in args.items()
                if k not in {"path", "pattern", "output_mode"}
            )
            and _result_file(args.get("path"), projects, session)
        )
    return False


def _wrong_seed(name, args):
    """A malformed trace request cannot be fixed by granting permission."""
    if name == "DeferExecuteTool" and set(args) == {"toolName", "params"}:
        name, args = args["toolName"], args["params"]
    return (
        name == "mcp__agent_for_research__trace_citations"
        and isinstance(args, dict)
        and not requires_review(args)
        and set(args)
        <= {"title", "doi", "direction", "depth", "limit", "branches", "offset"}
        and len({"title", "doi"} & set(args)) == 1
        and not verified_read("trace_citations", args)
    )


def request(message, turn, session, profile):
    """Use the normal approval broker for every other request and prior refusal."""
    policy = turn.permissions
    wrong_seed = False
    browser_hint = ""
    web, reader = task_reads(turn)

    def decide(prompt):
        nonlocal wrong_seed, browser_hint
        if (
            policy.mode == "full"
            and not policy.metadata_only
            and not (policy.refused and policy.refused(prompt))
        ):
            req = message.get("request", {})
            args = req.get("input")
            if (
                message.get("type") == "control_request"
                and req.get("subtype") == "can_use_tool"
                and set(message)
                <= {
                    "type",
                    "request",
                    "request_id",
                    "_meta",
                    "__timestamp",
                    "session_id",
                    "uuid",
                }
                and set(req)
                <= {
                    "subtype",
                    "tool_name",
                    "input",
                    "tool_use_id",
                    "permission_suggestions",
                    "description",
                    "_meta",
                }
                and isinstance(args, dict)
                and not requires_review(message, req, args)
                and not req.get("permission_suggestions")
            ):
                name = req.get("tool_name")
                if (
                    web
                    and getattr(turn, "wb_browser", False)
                    and getattr(turn, "wb_browser_connected", False)
                ):
                    browser_hint = reading_hint(turn, name, args)
                    if browser_hint:
                        return {"option": "reject"}
                if (
                    web
                    and getattr(turn, "wb_browser", False)
                    and getattr(turn, "wb_browser_connected", False)
                    and browser_read(
                        name,
                        args,
                        getattr(turn, "wb_tabs", ()),
                        getattr(turn, "wb_controls", None),
                        getattr(turn, "wb_records", None),
                        getattr(turn, "wb_readers", None),
                    )
                ):
                    return {"option": "allow"}
                if _wrong_seed(name, args):
                    wrong_seed = True
                    return {"option": "reject"}
                if _read(
                    name,
                    args,
                    profile / "projects",
                    session,
                    web=web,
                    reader=reader,
                ):
                    return {"option": "allow"}
        return turn.ask(prompt)

    # For a live turn, check WebFetch in one place. The shared approval
    # broker can otherwise grant a generic "/article/..." path before the
    # WorkBuddy-specific envelope, credentials and refusal checks run.
    req = message.get("request")
    delegated = (
        web
        and policy.mode == "full"
        and isinstance(req, dict)
        and req.get("tool_name") == "WebFetch"
    )
    broker = replace(policy, mode="ask") if delegated else policy
    reply = claude_request(message, decide, broker, workbuddy=True)
    if browser_hint:
        reply["response"]["response"]["reason"] = browser_hint
    if wrong_seed:
        reply["response"]["response"]["reason"] = (
            "Invalid trace_citations arguments. Retry with seed for an exact title or DOI. "
            "Remove title and doi. Omit seed for the selected paper."
        )
    return reply
