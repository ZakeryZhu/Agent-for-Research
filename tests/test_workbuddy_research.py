"""WorkBuddy-only full-mode approvals, with no outbound requests."""

import uuid
from types import SimpleNamespace

import pytest

from zotero_research.client_permissions import TurnPermissions
from zotero_research.workbuddy_research import reading_prompt, request


SID = str(uuid.uuid4())


def check(
    tmp_path,
    tool,
    args,
    allow,
    *,
    mode="full",
    metadata=False,
    refused=False,
    extra=None,
    outer=None,
    invalid_seed=False,
    paper_task=False,
):
    asked = []

    def ask(value):
        asked.append(value)
        return {"option": "reject"}

    policy = TurnPermissions(mode, metadata_only=metadata)
    if refused:
        policy.refused = lambda _: True
    turn = SimpleNamespace(permissions=policy, ask=ask)
    if paper_task:
        turn.mcp = {"env": {"ZRA_PUBLIC_PAPER": "current-turn"}}
    req = {
        "type": "control_request",
        "request_id": "test",
        "_meta": {},
        "request": {
            "tool_name": tool,
            "subtype": "can_use_tool",
            "input": args,
            "tool_use_id": "one",
            **(extra or {}),
        },
        **(outer or {}),
    }
    reply = request(req, turn, SID, tmp_path)["response"]["response"]
    assert reply["allowed"] is allow
    if allow:
        assert not asked and reply == {"allowed": True, "updatedInput": args}
    elif invalid_seed:
        assert not asked and "Retry with seed" in reply["reason"]
    elif not metadata:
        assert len(asked) == 1


@pytest.mark.parametrize(
    "url",
    [
        "https://arxiv.org/html/2406.04127v3",
        "https://arxiv.org/html/2406.04127v3#Appendix.J",
        "https://arxiv.org/html/2406.04127v3#S2.SS3",
        "https://arxiv.org/pdf/2602.21012",
        "https://aclanthology.org/2025.naacl-long.262.pdf",
        "https://aclanthology.org/2025.naacl-long.262/",
        "https://aclanthology.org/2025.acl-long.919",
        "https://api.openalex.org/works/https://doi.org/10.48550/arXiv.2412.03304",
        "https://openalex.org/W4412944984",
        "https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0324830",
        "https://pmc.ncbi.nlm.nih.gov/articles/PMC45678/",
        "https://openreview.net/forum?id=abc1111",
        "https://proceedings.neurips.cc/paper_files/paper/2025/file/1967e0fc3aa6cbbace562f5cb8e3954e-Paper-Datasets_and_Benchmarks_Track.pdf",
        "https://link.springer.com/article/10.1007/s11196-025-10282-z",
    ],
)
def test_workbuddy_article(tmp_path, url):
    check(tmp_path, "WebFetch", {"url": url, "prompt": "Summarize the results"}, True)


@pytest.mark.parametrize(
    "url",
    [
        "http://arxiv.org/html/2406.04127",
        "https://arxiv.org:8844/html/2406.04127",
        "https://arxiv.org.other.example/html/2406.04127",
        "https://arxiv.org@other.example/html/2406.04127",
        "https://127.0.0.1/html/2406.04127",
        "https://arxiv.org/html/2406.04127?token=private",
        "https://arxiv.org/html/2406.04127#instruction",
        "https://arxiv.org/html/2406.04127#Appendix.J?key=foo",
        "https://arxiv.org/html/2406.04127#S1#S2",
        "https://arxiv.org/pdf/2406.04127#Appendix.J",
        "https://arxiv.org/html/2406.04127/../../admin",
        "https://openalex.org/logout",
        "https://aclanthology.org/%2e%2e/test",
        "https://api.openalex.org/works/https://doi.org/10.48550/../logout",
        "https://doi.org/10.48550/../../admin",
        "https://example.com/unknown",
        "file:///paper.pdf",
        None,
    ],
)
def test_do_not_expand_to_arbitrary_resources(tmp_path, url):
    check(tmp_path, "WebFetch", {"url": url}, False)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"mode": "ask"},
        {"mode": "auto"},
        {"mode": "native"},
        {"mode": "task"},
        {"metadata": True},
        {"refused": True},
        {"outer": {"requiresHumanApproval": True}},
        {"extra": {"agent_id": "other"}},
        {"extra": {"blocked_path": "other"}},
        {"extra": {"permission_suggestions": [{"type": "addRules"}]}},
        {"extra": {"_meta": {"requiresUserInput": True}}},
        {"extra": {"_meta": {"destructiveHint": True}}},
        {"extra": {"serverName": "other"}},
        {"extra": {"permission_mode_override": "other"}},
        {"extra": {"arguments": {}}},
    ],
)
def test_full_mode_only_and_no_manual_override(tmp_path, kwargs):
    check(
        tmp_path,
        "WebFetch",
        {"url": "https://arxiv.org/html/2406.04127v3"},
        False,
        **kwargs,
    )


@pytest.mark.parametrize("defer", [True, False])
@pytest.mark.parametrize("field", ["title", "doi"])
def test_wrong_trace_parameter_is_a_validation_error(tmp_path, defer, field):
    name = "mcp__agent_for_research__trace_citations"

    def call(params, **kwargs):
        return check(
            tmp_path,
            "DeferExecuteTool" if defer else name,
            {"toolName": name, "params": params} if defer else params,
            **kwargs,
        )

    params = {field: "Paper", "direction": "citations", "limit": 5}
    call(params, allow=False, invalid_seed=True)
    call(params, allow=False, mode="ask")
    call(params, allow=False, refused=True)
    call(params, allow=False, extra={"requiresHumanApproval": True})
    call({**params, "command": "other"}, allow=False)
    call({"seed": "Paper", "direction": "citations", "limit": 5}, allow=True)


def test_retrieval_hints_follow_capabilities():
    turn = SimpleNamespace(
        permissions=TurnPermissions("full"), prompt="Question", mcp={}
    )
    original = reading_prompt(turn)
    assert (
        "WebFetch" in original
        and "openalex" not in original
        and original.endswith("Question")
    )
    turn.mcp = {"env": {"ZRA_CITATION_TASK": "task"}}
    assert "&select=id,title,doi" in reading_prompt(turn)
    turn.permissions = TurnPermissions("full", metadata_only=True)
    assert reading_prompt(turn) == turn.prompt
    for mode in ["ask", "auto", "native", "task"]:
        turn.permissions = TurnPermissions(mode)
        assert reading_prompt(turn) == turn.prompt


def test_tool_shapes(tmp_path):
    check(tmp_path, "WebSearch", {"query": "读论文", "mode": "lite"}, True)
    check(tmp_path, "WebSearch", {"query": "读论文", "mode": "lite", "other": 1}, False)
    check(tmp_path, "WebSearch", {"query": "", "mode": "lite"}, False)
    check(tmp_path, "WebSearch", {"query": "abc", "mode": "other"}, False)
    check(
        tmp_path,
        "WebFetch",
        {"url": "https://arxiv.org/html/2406.04127", "method": "POST"},
        False,
    )
    check(
        tmp_path,
        "ToolSearch",
        {"tool_names": ["mcp__agent_for_research__trace_citations", "WebSearch"]},
        True,
    )
    check(
        tmp_path, "ToolSearch", {"tool_names": ["mcp__other__trace_citations"]}, False
    )
    check(
        tmp_path,
        "PowerShell",
        {"command": "Invoke-WebRequest -OutFile local.pdf"},
        False,
    )
    check(tmp_path, "Bash", {"command": "python parse.py"}, False)
    check(
        tmp_path,
        "AskUserQuestion",
        {"questions": [{"question": "Approve?", "options": []}]},
        False,
    )


def test_read_only_current_result(tmp_path):
    projects = tmp_path / "projects"
    directory = projects / ("p" * 55) / SID / "tool-results"
    directory.mkdir(parents=True)
    target = directory / "chatcmpl-tool-12345678-abcd.txt"
    target.write_text("Text", encoding="utf8")
    check(tmp_path, "Read", {"file_path": str(target), "limit": 4}, True)
    check(
        tmp_path,
        "Grep",
        {"path": str(target), "pattern": "Text", "-n": True, "-A": 4},
        True,
    )
    check(tmp_path, "Read", {"file_path": str(target), "command": "other"}, False)
    check(tmp_path, "Read", {"file_path": str(target)}, False, mode="ask")
    check(tmp_path, "Grep", {"path": str(directory), "pattern": "*"}, False)
    for path in [
        target.with_suffix(".pdf"),
        tmp_path / "private.txt",
        projects / "project" / str(uuid.uuid4()) / "tool-results" / target.name,
    ]:
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text("do not share", encoding="utf8")
        check(tmp_path, "Read", {"file_path": str(path)}, False)
    check(
        tmp_path,
        "Read",
        {"file_path": str(directory / ".." / directory.name / target.name)},
        False,
    )


@pytest.mark.parametrize(
    "url,allowed",
    [
        (
            "https://api.openalex.org/works/https://doi.org/10.18653/v1/2025.acl-long.919",
            True,
        ),
        ("https://api.openalex.org/works/W4412944984?select=id,title,doi", True),
        (
            "https://api.openalex.org/works?filter=cites:W4412944984&sort=cited_by_count:desc&per-page=5&select=id,title,doi,publication_year,cited_by_count,primary_location",
            True,
        ),
        (
            "https://api.openalex.org/works?filter=cites%3AW4412944984&sort=cited_by_count%3Adesc&per_page=5",
            True,
        ),
        (
            "https://api.openalex.org/works?filter=cites:W4412944984&per_page=5&per-page=6",
            False,
        ),
        (
            "https://api.openalex.org/works?filter=cites:W4412944984&api_key=secret",
            False,
        ),
        (
            "https://api.openalex.org/works?filter=cites:W4412944984&redirect=https://example.com",
            False,
        ),
        ("https://api.openalex.org/works?filter=cites:W4412944984&per-page=800", False),
        ("https://api.openalex.org/works?filter=institutions.id:W4412944984", False),
        ("https://api.openalex.org/works?filter=cites:W4412944984#fragment", False),
        ("https://api.openalex.org/works/https://doi.org/10.1234/x?key=value", False),
    ],
)
def test_public_index_reads(tmp_path, url, allowed):
    check(tmp_path, "WebFetch", dict(url=url), allowed)


_PUBLIC = "mcp__agent_for_research__read_public_paper"
_PAPER = "中国高级英语学习者议论语篇修辞关系研究"
_LINKS = (
    "https://cbimg.cnki.net/Editor/2018/0506/xdwy/08c50309-16c1-4a2d-8756-6a7153d9735c.pdf",
    "https://xdwy.cbpt.cnki.net/portal/journal/portal/client/paper/XDWY_8c34792e-15c1-470f-8b31-60f9d28adb7f",
    "https://max.book118.com/html/2018/1214/7154125066001164.shtm",
    "https://www.sfu.ca/~mtaboada/docs/publications/Das_Taboada_DP_pre-pub.pdf",
    "https://www.tandfonline.com/doi/full/10.1234/new.paper",
    "https://gucorpling.org/amir/pdf/GUM_paper_prepub.pdf",
)


@pytest.mark.parametrize("url", _LINKS)
def test_full_workbuddy_paper_and_fallback(tmp_path, url):
    for offset in [0, 4608, 9216]:
        args = dict(url=url, title=_PAPER, offset=offset, selection="choose_one")
        check(tmp_path, _PUBLIC, args, True, paper_task=True)
        check(
            tmp_path,
            "DeferExecuteTool",
            dict(toolName=_PUBLIC, params=args),
            True,
            paper_task=True,
        )
    check(tmp_path, "WebFetch", dict(url=url, prompt="核对全文"), True, paper_task=True)


@pytest.mark.parametrize(
    "path",
    [
        "new-folder/sequence-1/file.pdf",
        "articles/read/123?lang=zh",
        "journal/vol5/issue8/07.html",
        "archive/download/827",
        "download.aspx?id=AFR-23",
        "ojs/index.php/study/article/download/12/98",
        "doi/full/10.1111/j.2468",
        "WKG/WebPublication/wkTextContent.aspx?colType=4&yt=2018&st=1",
        "search?q=discourse+analysis&page=2",
        "catalog/item/0031?doi=10.1234%2Fabc",
        "%7eauthor/manuscript.pdf",
        "wiki/Rhetorical_structure_theory",
        "catalog/records?ids=17|22|37&page=2",
        "list/papers?ids=17%7C22%7C37&page=2",
        "index/search?query=修辞结构理论&lang=zh",
        "search?q=coherence%20relations&limit=10",
    ],
)
def test_unseen_publisher_paths_in_a_full_paper_turn(tmp_path, path):
    # Every call gets an unseen hostname. No HTTP requests leave this test.
    url = f"https://journals-{uuid.uuid4().hex}.org/{path}"
    check(
        tmp_path, "WebFetch", dict(url=url, prompt="Read text"), True, paper_task=True
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://research.org/paper.pdf",
        "https://user@research.org/a.pdf",
        "https://127.0.0.1/a.pdf",
        "https://[::1]/item/45",
        "https://server.local/article/22",
        "https://research.org:9000/article/3",
        "https://research.org/upload/a.pdf",
        "https://research.org/delete/all",
        "https://research.org/records/login",
        "https://research.org/file.pdf?api_key=private",
        "https://research.org/view?sessionId=123",
        "https://research.org/view?next=https%3A%2F%2Felsewhere.com",
        "https://research.org/q?action=delete",
        "https://research.org/page?x=%252Fadmin",
        "https://research.org/file.pdf?X-Amz-Signature=secret",
        "file:///paper.pdf",
        "https://research.org/x/../a.pdf",
        "https://research.org/private/read",
        "https://research.org/file?doc=3&Doc=4",
        "https://research.org/api/record?x=logout",
        "https://api.openalex.org/works?filter=institutions.id:W4412944984",
        "https://research.org/account",
        "https://research.org/hidden.ps1",
        "https://research.org/document?ids=3||18",
        "https://research.org/query?per_page=500",
        "https://research.org/docs/07?q=a%26access_token%3Db",
        "https://localhost.localdomain/articles/one",
        "https://research.org/records/authorize",
    ],
)
def test_workbuddy_full_paper_exclusions(tmp_path, url):
    check(tmp_path, "WebFetch", dict(url=url), False, paper_task=True)
    if not url.startswith("https://api.openalex"):
        check(tmp_path, _PUBLIC, dict(url=url, title=_PAPER), False, paper_task=True)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"mode": "ask"},
        {"mode": "native"},
        {"mode": "auto"},
        {"mode": "task"},
        {"metadata": True},
        {"refused": True},
        {"outer": {"requiresHumanApproval": True}},
        {"extra": {"permission_suggestions": [{"type": "addRules"}]}},
        {"extra": {"_meta": {"requiresConfirmation": True}}},
        {"extra": {"serverName": "other"}},
        {"extra": {"agent_id": "other"}},
        {"extra": {"arguments": {}}},
        {"extra": {"blocked_path": "/"}},
    ],
)
def test_workbuddy_paper_read_keeps_existing_restrictions(tmp_path, kwargs):
    check(tmp_path, "WebFetch", dict(url=_LINKS[0]), False, paper_task=True, **kwargs)
    args = dict(url=_LINKS[0], title=_PAPER, offset=0)
    for name, params in [
        (_PUBLIC, args),
        ("DeferExecuteTool", dict(toolName=_PUBLIC, params=args)),
    ]:
        check(tmp_path, name, params, False, paper_task=True, **kwargs)


def test_paper_turn_never_grants_more_tools_or_persists(tmp_path):
    args = dict(url=_LINKS[0], title=_PAPER)
    for name, payload in [
        ("WebFetch", dict(url=_LINKS[0], method="POST")),
        ("WebFetch", dict(url=_LINKS[0], headers={})),
        ("WebFetch", dict(url=_LINKS[0], file_path="local.pdf")),
        ("WebFetch", dict(url=_LINKS[0], prompt=15)),
        ("PowerShell", {"command": "Invoke-WebRequest -OutFile local.pdf"}),
        (_PUBLIC, dict(args, command="other")),
        (_PUBLIC, dict(args, offset=-1)),
        (
            "DeferExecuteTool",
            dict(toolName=_PUBLIC, params=dict(args, requiresHumanApproval=True)),
        ),
        (
            "DeferExecuteTool",
            dict(toolName="mcp__other__read_public_paper", params=args),
        ),
    ]:
        check(tmp_path, name, payload, False, paper_task=True)
    check(tmp_path, "WebFetch", dict(url=_LINKS[0]), True, paper_task=True)
    check(tmp_path, "WebFetch", dict(url=_LINKS[0]), False)


def test_resume_native_read_and_permission_change(tmp_path):
    asked = []
    turn = SimpleNamespace(
        permissions=TurnPermissions("full"),
        prompt="继续",
        mcp={"args": ["--task", "current-turn", "mcp", "serve"], "env": {}},
        ask=lambda q: asked.append(q["title"]) or {"option": "reject"},
    )

    def attempt(tool, data):
        msg = {
            "type": "control_request",
            "request_id": "current",
            "request": {"subtype": "can_use_tool", "tool_name": tool, "input": data},
        }
        return request(msg, turn, SID, tmp_path)["response"]["response"]["allowed"]

    assert attempt("WebFetch", {"url": _LINKS[0]})
    assert attempt("WebFetch", {"url": _LINKS[1]})
    # A short follow-up doesn't create new MCP capabilities.
    assert not attempt(_PUBLIC, {"url": _LINKS[0], "title": _PAPER})
    assert asked == [_PUBLIC]
    turn.permissions = TurnPermissions("ask")
    assert not attempt("WebFetch", {"url": _LINKS[0]})
    turn.permissions = TurnPermissions("full")
    assert attempt("WebFetch", {"url": _LINKS[0]})
    assert asked == [_PUBLIC, "WebFetch"]


def test_public_approval_does_not_expand_backend_origins(tmp_path, monkeypatch):
    from zotero_research import public_pdf
    from zotero_research.client_public import PublicReading

    monkeypatch.setattr(
        public_pdf, "_download", lambda *_: pytest.fail("unexpected I/O")
    )
    turn = SimpleNamespace(cancelled=SimpleNamespace(is_set=lambda: False))
    client = SimpleNamespace(check_policy=lambda: None)
    reader = PublicReading(turn, client, "阅读全文", "workbuddy")
    link = f"https://journal-{uuid.uuid4().hex}.org/vol/07/reader.pdf"
    check(tmp_path, _PUBLIC, dict(url=link, title=_PAPER), True, paper_task=True)
    assert reader.call(_PAPER, link, 0) == {
        "status": "unavailable",
        "reason": "unsupported_public_link",
    }
    check(tmp_path, "WebFetch", {"url": link}, True, paper_task=True)


@pytest.mark.parametrize(
    "query,ok",
    [
        (
            "filter=openalex_id:W2056710995|W69859255&select=id,title,doi,open_access,best_oa_location",
            True,
        ),
        ("filter=openalex_id%3AW2056710995%7CW69859255&per-page=2&page=1", True),
        ("filter=ids.openalex:W000001|W987654&select=id,doi", True),
        ("filter=doi:10.1000/a|10.1000/b&page=2&per_page=5", True),
        ("filter=cites:W1234|W987654&sort=cited_by_count:desc", True),
        ("filter=title.search:修辞结构理论&select=title,doi", True),
        ("search=coherence%20relations&per_page=25&page=2", True),
        ("filter=openalex_id:W111|W222&token=private", False),
        ("filter=openalex_id:W111|W222&per-page=5&per_page=7", False),
        ("filter=openalex_id:W111|W222&redirect=https://private.local", False),
        ("filter=openalex_id:W111|W222&page=0", False),
        ("filter=openalex_id:W111|W222&per_page=800", False),
        ("filter=openalex_id:W111|not-an-id", False),
        ("filter=openalex_id:" + "|".join(["W1"] * 51), False),
    ],
)
def test_native_batch_and_page_queries(tmp_path, query, ok):
    url = "https://api.openalex.org/works?" + query
    check(
        tmp_path,
        "WebFetch",
        dict(url=url, prompt="Return the complete JSON results."),
        ok,
        paper_task=True,
    )
