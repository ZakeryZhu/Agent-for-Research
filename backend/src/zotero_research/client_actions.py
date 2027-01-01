"""Recognize bounded operations for task grants. Never run or rewrite commands."""

from dataclasses import dataclass
import re
import shlex
from urllib.parse import parse_qsl, urlsplit
import unicodedata


@dataclass(frozen=True)
class Action:
    title: str
    target: str
    note: str
    scope: tuple[str, ...]


# Use the complete operation and a narrow literal grammar. Shell prefixes, titles
# and model-written summaries cannot establish which action will be performed.
_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", re.I)
_URL = re.compile(r"https://[a-zA-Z0-9.:_-]+(?:/[a-zA-Z0-9_./~?=%+,;&-]*)?")
_QUERY = {
    "q",
    "query",
    "kw",
    "keyword",
    "keywords",
    "term",
    "search",
    "search_query",
    "text",
    "words",
    "word",
    "wd",
    "title",
    "searchtext",
    "searchterm",
    "querytext",
}
_PAGE = {"start", "page", "offset", "p", "pageno", "pagenum", "pageindex"}
_SEARCH_ENDPOINT = re.compile(
    r"(?:^|/)(?:[a-z0-9_-]*(?:search|result|query|retrieval)[a-z0-9_-]*|"
    r"s|find|lookup|discover|scholar|books|explore|browse)(?:\.[a-z0-9]+)?(?:/|$)",
    re.I,
)
_UNSAFE = re.compile(
    r"(?:^|[/_.-])(?:delete|remove|commit|update|save|write|edit|create|post|upload|download|"
    r"export|share|send|checkout|buy|pay|logout|login|auth|oauth|redirect|settings|admin|"
    r"token|account|unsubscribe|subscribe|confirm|reset|callback)(?:$|[/_.-])",
    re.I,
)
_CHROME = re.compile(
    r"""(?:/usr/bin/)?osascript[ \t]+<<'EOF'\n"""
    r'[ \t]*tell application "Google Chrome"\n'
    r"(?:[ \t]*activate\n)?"
    r"[ \t]*set newTab to make new tab at end of tabs of front window with properties "
    r'\{URL:[ \t]*"([^"\n]+)"\}\n'
    r"(?:[ \t]*return \{URL of newTab,[ \t]*title of newTab\}\n)?"
    r"[ \t]*end tell\nEOF"
)
_OPEN = re.compile(
    r"""((?:/usr/bin/)?open(?: -a (?:'Google Chrome'|"Google Chrome"|Safari|"Safari"|'Safari'|"Microsoft Edge"|"Firefox"))?|"""
    r"""(?:/usr/bin/)?xdg-open|Start-Process(?: -FilePath)?|start "") +(.+)"""
)
_HEAD = re.compile(
    r"""(?:/usr/bin/)?curl(?:\.exe)? +(?:-sI|-Is|-I|--head|-s +-I|-I +-s|--silent +--head) +"""
    r"""(\S+)(?: *\| *grep +-i +'\^location:')?"""
)
_LOOP = re.compile(
    r"""for (u|url|link) in ([^\n]+);[ \t]*do[ \t\n]+"""
    r"""(?:/usr/bin/)?curl (?:-sI|-Is|-I|--head) "\$\1" *\| *grep -i '\^location:'[ \t]*[;\n][ \t]*done"""
)
_PROCESS_NAME = r"(?:chrome|msedge|firefox|zotero)(?:\.exe)?"
_PROCESS_PROPERTY = r"(?:Id|ProcessName|Name|MainWindowTitle|MainWindowHandle|Responding|CPU|WorkingSet|StartTime)"
_PROCESSES = re.compile(
    r"Get-Process[ \t]+(?:-Name[ \t]+)?(?P<names>"
    + _PROCESS_NAME
    + r"(?:[ \t]*,[ \t]*"
    + _PROCESS_NAME
    + r")*)"
    r"(?:[ \t]+-ErrorAction[ \t]+(?:SilentlyContinue|Stop))?"
    r"(?:[ \t]*\|[ \t]*Where-Object[ \t]+\{[ \t]*\$_\.MainWindowTitle[ \t]*\})?"
    r"(?:[ \t]*\|[ \t]*Select-Object[ \t]+(?:-Property[ \t]+)?"
    + _PROCESS_PROPERTY
    + r"(?:[ \t]*,[ \t]*"
    + _PROCESS_PROPERTY
    + r")*)?"
    r"(?:[ \t]*\|[ \t]*(?:Format-Table(?:[ \t]+-AutoSize)?|ConvertTo-Json(?:[ \t]+-Compress)?))?",
    re.I,
)


def _public_url(url: str) -> bool:
    if not isinstance(url, str) or len(url) > 4096 or not _URL.fullmatch(url):
        return False
    parts = urlsplit(url)
    host = parts.netloc.lower()
    return (
        len(host) <= 253
        and _HOST.fullmatch(host) is not None
        and not host.endswith(
            (
                ".localhost",
                ".local",
                ".lan",
                ".home",
                ".internal",
                ".onion",
                ".localdomain",
            )
        )
        and not re.search(r"%(?![0-9a-fA-F]{2})|%(?:0[0-9a-f]|1[0-9a-f]|7f)", url, re.I)
        and not re.search(r"(?:^|/)\.\.?(?:/|$)|[%;&]|//", parts.path)
    )


def _plain(text: str) -> bool:
    return (
        isinstance(text, str)
        and 0 < len(text) <= 1000
        and bool(text.strip())
        and not any(unicodedata.category(c).startswith("C") for c in text)
    )


def _literal(word: str) -> str:
    if len(word) > 2 and word[0] in ("'", '"') and word[-1] == word[0]:
        return word[1:-1]
    # Do not accept unquoted shell operators or glob patterns.
    return "" if any(c in word for c in "?&;") else word


def _page(url: str, via: str, *, fetch: bool = False) -> Action | None:
    if not _public_url(url):
        return None
    parts = urlsplit(url)
    if _UNSAFE.search(parts.path) or "=" in parts.path or ";" in parts.query:
        return None
    try:
        params = parse_qsl(
            parts.query,
            keep_blank_values=True,
            strict_parsing=True,
            max_num_fields=32,
            errors="strict",
        )
    except ValueError:
        return None
    if len({k.lower() for k, v in params}) != len(params):
        return None
    terms = []
    filters = []
    for name, value in params:
        key = name.lower()
        if (
            not re.fullmatch(r"[a-zA-Z0-9_.-]{1,48}", name)
            or _UNSAFE.search(key)
            or not _plain(value)
        ):
            return None
        if key in _QUERY:
            terms.append(value)
            filters.append(name)
        elif key in _PAGE and value.isascii() and value.isdigit():
            continue
        else:
            # A filter or collection can stay fixed, but cannot vary with the query.
            if re.search(
                r"(?:url|uri|next|target|return|action|method|access|key|password|secret|sign|code|token)",
                key,
            ):
                return None
            filters.append(name + "=" + value)
    if not terms:
        # Limit article navigation to one collection on the same site.
        if params or not re.fullmatch(
            r"/(?:abs|articles?|papers?|publications?|works?|record|doi|docs|wiki)/[a-zA-Z0-9._~/-]+",
            parts.path,
        ):
            return None
        prefix = parts.path.split("/")[1]
        return Action(
            "读取网页" if fetch else "打开文献页",
            url,
            "本轮仅限该网站同一文献路径下的页面。",
            (via, parts.netloc.lower(), prefix),
        )
    if parts.path not in ("", "/") and not _SEARCH_ENDPOINT.search(parts.path):
        return None
    label = "Google Chrome · " if via == "chrome-tab" else ""
    return Action(
        "读取检索页" if fetch else "打开检索页",
        label + url.split("?", 1)[0] + " · " + " / ".join(terms),
        "本轮仅限该网站的同一检索入口。检索词和页码可以变化。",
        (via, parts.netloc.lower(), parts.path, *sorted(filters)),
    )


def _headers(urls: list[str]) -> Action | None:
    if not 1 <= len(urls) <= 24 or not all(_public_url(u) for u in urls):
        return None
    for url in urls:
        parts = urlsplit(url)
        if _UNSAFE.search(parts.path) and not re.fullmatch(
            r"/[A-Za-z0-9_-]*redirect/[A-Za-z0-9_-]+=*", parts.path
        ):
            return None
        if parts.query and not _page(url, "head"):
            return None
    hosts = {urlsplit(u).netloc.lower() for u in urls}
    if len(hosts) != 1:
        return None
    host = hosts.pop()
    return Action(
        "查询链接响应头",
        f"https://{host} × {len(urls)}",
        "本轮仅允许向该网站查询响应头，不跟随跳转。",
        ("head", host),
    )


def command_action(command: str) -> Action | None:
    if not isinstance(command, str) or not 0 < len(command) <= 32768:
        return None
    command = command.strip(" \t\n")
    if match := _PROCESSES.fullmatch(command):
        return Action(
            "查看应用运行状态",
            match["names"],
            "仅查询指定应用的进程状态，不启动、停止应用或读取网页。",
            ("process_status", match["names"].lower().replace(" ", "")),
        )
    if match := _CHROME.fullmatch(command):
        return _page(match[1], "chrome-tab")
    if match := _OPEN.fullmatch(command):
        launcher, word = match.groups()
        # cmd.exe can expand %VAR% even in double quotes.
        if launcher.startswith("start ") and ("%" in word or not word.startswith('"')):
            return None
        if launcher.startswith("Start-Process") and not word.startswith(("'", '"')):
            return None
        return _page(_literal(word), launcher)
    if match := _HEAD.fullmatch(command):
        return _headers([_literal(match[1])])
    if match := _LOOP.fullmatch(command.replace("\\\n", " ")):
        return _headers([_literal(word) for word in match[2].split()])
    return None


def tool_action(name: str, args: dict, *, page_validator=None) -> Action | None:
    """Only the client's built-in, structured operations are eligible here."""
    if not isinstance(name, str) or not isinstance(args, dict):
        return None
    if name in ("Bash", "bash", "PowerShell", "powershell", "pwsh", "run_command"):
        field = "CommandLine" if name == "run_command" else "command"
        if set(args) - {
            field,
            "WaitMsBeforeAsync",
            "toolSummary",
            "description",
            "timeout",
            "timeoutMs",
            "workdir",
            "Cwd",
        }:
            return None
        return command_action(args.get(field, ""))
    if name in ("WebSearch", "web_search", "search_web"):
        if set(args) in ({"query"}, {"Query"}):
            terms = [args["query"] if "query" in args else args["Query"]]
        elif set(args) == {"queries"} and isinstance(args["queries"], list):
            terms = args["queries"]
        else:
            return None
        if 1 <= len(terms) <= 10 and all(_plain(t) for t in terms):
            return Action(
                "联网检索",
                " / ".join(terms),
                "本轮允许同一检索工具发送后续检索词。",
                ("search", name),
            )
    if name in ("WebFetch", "web_fetch", "read_url_content") and set(args) in (
        {"url"},
        {"url", "prompt"},
        {"Url"},
        {"URL"},
    ):
        url = args.get("url", args.get("Url", args.get("URL", "")))
        if page_validator and isinstance(args.get("prompt", ""), str):
            # A native, text-only fetch has no shell, browser or file arguments.
            if page_validator(url):
                return Action("读取公开网页", url, "", (name, urlsplit(url).netloc))
        return _page(url, name, fetch=True)
    return None


def codex_command_action(command: str) -> Action | None:
    # Codex serializes an argv array with shlex_join. Decode only that outer
    # layer. Never tokenize arbitrary shell source and discard its operators.
    if not isinstance(command, str) or len(command) > 32768:
        return None
    if command.startswith(("/bin/", "/usr/bin/bash ", "bash ", "zsh ", "sh ")):
        try:
            argv = shlex.split(command)
        except ValueError:
            return None
        if (
            len(argv) != 3
            or argv[0]
            not in (
                "/bin/sh",
                "/bin/bash",
                "/bin/zsh",
                "/usr/bin/bash",
                "sh",
                "bash",
                "zsh",
            )
            or argv[1] not in ("-c", "-lc")
        ):
            return None
        return command_action(argv[2])
    return command_action(command)


def origin_action(server: str, tool: str, meta: dict) -> Action | None:
    # Only a request for this origin itself, never the surrounding JS call.
    args = meta.get("tool_params")
    if (
        server not in ("cua_repl", "codex_apps")
        or tool != "access_browser_origin"
        or not isinstance(args, dict)
        or set(args) != {"origin"}
        or meta.get("connector_id")
        not in (None, "connector_openai_browser", "node_repl")
    ):
        return None
    url = args["origin"]
    if (
        not _public_url(url)
        or urlsplit(url).path not in ("", "/")
        or urlsplit(url).query
        or meta.get("origin", url) != url
    ):
        return None
    return Action(
        "访问网站",
        url,
        "仅本轮复用该网站的访问请求。网页脚本和其他操作单独确认。",
        ("origin", server, tool, url),
    )


def command_preview(command) -> str:
    if not isinstance(command, str):
        return ""
    line = command.strip().split("\n", 1)[0]
    return line[:112] + ("…" if len(line) > 112 or "\n" in command.strip() else "")
