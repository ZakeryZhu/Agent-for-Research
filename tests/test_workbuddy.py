"""Client contract tests using protocol fixtures without a network connection."""

import json
from pathlib import Path
import threading
from contextlib import contextmanager

import pytest

from zotero_research import workbuddy as wb
from zotero_research import workbuddy_plugins as plugins
from zotero_research.client_adapters import RUNNERS, ClientTurn, probe
from zotero_research.client_process import ClientError, ClientCancelled
from zotero_research.client_settings import read, save


def test_bundle_and_private_environment(tmp_path, monkeypatch):
    root = tmp_path / "WorkBuddy"
    root.mkdir()
    exe = root / "WorkBuddy.exe"
    exe.touch()
    assert wb.bundle(exe) is None
    for v in ["5.9.1", "5.13.2", "6.1.0", "temp"]:
        cli = root / "versions" / v / "resources/app.asar.unpacked/cli"
        (cli / "dist").mkdir(parents=True)
        (cli / "dist/codebuddy-lite-wb.mjs").touch()
        if v != "6.1.0":
            (cli / "product.json").write_text("{}")
    monkeypatch.setattr(wb, "default_home", lambda: tmp_path / "home")
    monkeypatch.setattr(wb.shutil, "which", lambda _: "node")
    monkeypatch.setenv("CODEBUDDY_API_KEY", "unit-only")
    monkeypatch.setenv("OPENAI_API_KEY", "unit-only")
    monkeypatch.setenv("CODEBUDDY_CONFIG_DIR", "other-profile")
    monkeypatch.setenv("CODEBUDDY_AUTH_FILE_PATH", "unrelated")
    monkeypatch.setenv("NODE_OPTIONS", "ignored")
    args, env = wb.launch(str(exe))
    assert "5.13.2" in Path(args[1]).parts
    assert "--strict-mcp-config" not in args
    assert not ({"--dangerously-skip-permissions", "-y"} & set(args))
    assert not (
        {
            "CODEBUDDY_API_KEY",
            "OPENAI_API_KEY",
            "NODE_OPTIONS",
            "CODEBUDDY_AUTH_FILE_PATH",
        }
        & set(env)
    )
    assert Path(env["CODEBUDDY_CONFIG_DIR"]).is_relative_to(tmp_path / "home")
    assert env["WORKBUDDY_CONFIG_DIR"] == env["CODEBUDDY_CONFIG_DIR"]


def test_safe_settings(tmp_path):
    assert read(tmp_path)["clients"]["workbuddy"]["permission_mode"] == "follow"
    save(
        tmp_path, {"default": "workbuddy", "clients": {"workbuddy": {"model": "auto"}}}
    )
    assert read(tmp_path)["default"] == "workbuddy"
    with pytest.raises(ClientError):
        save(tmp_path, {"clients": {"workbuddy": {"permission_mode": "full"}}})


class Session:
    def __init__(self):
        self.messages = []
        self.sent = []
        self.args = []

    def send(self, msg):
        self.sent.append(msg)

    def receive(self, deadline):
        return self.messages.pop(0)

    def result(self, method, **fields):
        self.messages.append(
            dict(
                type="control_response",
                response=dict(
                    subtype="success", request_id="afr-" + method, response=fields
                ),
            )
        )

    def callback(self, subtype, **fields):
        self.messages.append(
            dict(
                type="control_request",
                request_id="req",
                request=dict(subtype=subtype, **fields),
            )
        )


@pytest.fixture
def session(monkeypatch):
    s = Session()

    @contextmanager
    def client(args, cwd, cancelled, *, env):
        s.args = args
        s.env = env
        yield s

    monkeypatch.setattr(wb, "launch", lambda exe: (["node", "workbuddy"], {}))
    monkeypatch.setattr(plugins, "desktop_plugins", lambda _: {})
    monkeypatch.setattr(wb, "JsonProcess", client)
    return s


def test_probe(session, tmp_path):
    session.result("initialize", account=None)
    assert not probe("workbuddy", "exe", tmp_path)["ready"]
    session.result("initialize", account={"name": "private"}, currentModelId="auto")
    session.result(
        "get_available_models", availableModels=[{"modelId": "auto", "name": "Auto"}]
    )
    result = probe("workbuddy", "exe", tmp_path)
    assert result["ready"] and result["models"][0]["id"] == "auto"
    assert "private" not in str(result)
    assert not any(m["type"] == "user" for m in session.sent)


@pytest.mark.parametrize(
    "url,ok",
    [
        ("https://www.workbuddy.cn/login?request=sample", True),
        ("https://www.workbuddy.cn.example.org/login", False),
        ("https://www.workbuddy.cn@localhost/login", False),
        ("http://www.workbuddy.cn/login", False),
        ("https://www.workbuddy.cn/unrelated", False),
        ("file:///tmp/login", False),
    ],
)
def test_login_callback(session, tmp_path, monkeypatch, url, ok):
    session.result("initialize", account=None)
    session.result("get_auth_methods", authMethods=[{"id": "workbuddy-desktop"}])
    session.callback("auth_url_callback", authState={"authUrl": url})
    session.callback("auth_result_callback", success=True)
    opened = []
    monkeypatch.setattr(wb.webbrowser, "open", lambda url: opened.append(url) or True)
    assert wb.authorize("exe", tmp_path, threading.Event()) is ok
    assert opened == ([url] if ok else [])


def turn(tmp_path, delta):
    return ClientTurn(
        "exe",
        tmp_path,
        "auto",
        "prior",
        {"command": "test", "env": {}},
        "paper",
        threading.Event(),
        delta.append,
        lambda _: None,
        lambda _: None,
    )


def test_stream_resume_and_tools(session, tmp_path):
    session.result("initialize", account={"name": "test"})
    session.messages.extend(
        [
            {
                "type": "stream_event",
                "__timestamp": 1,
                "event": {"delta": {"type": "text_delta", "text": "old"}},
            },
            {"type": "result", "subtype": "success", "result": "", "__timestamp": 2},
        ]
    )
    session.callback("unknown_action")
    session.messages.extend(
        [
            {"type": "system", "subtype": "init", "session_id": "prior"},
            {
                "type": "stream_event",
                "event": {
                    "delta": {"type": "thinking_delta", "text": "not for display"}
                },
            },
            {
                "type": "stream_event",
                "__timestamp": 3,
                "_meta": {"codebuddy.ai/requestId": "current"},
                "event": {"delta": {"type": "text_delta", "text": "正文"}},
            },
            {
                "type": "assistant",
                "message": {"content": [{"type": "text", "text": "正文"}]},
            },
            {
                "type": "result",
                "subtype": "success",
                "result": "正文",
                "__timestamp": 3,
                "_meta": {"codebuddy.ai/requestId": "current"},
            },
        ]
    )
    delta = []
    assert RUNNERS["workbuddy"](turn(tmp_path, delta)) == "正文"
    assert delta == ["正文"]
    assert session.args[session.args.index("--resume") + 1] == "prior"
    assert list(
        json.loads(session.args[session.args.index("--mcp-config") + 1])["mcpServers"]
    ) == ["agent_for_research"]
    assert session.sent[-1]["response"]["subtype"] == "error"


def browser_package(root):
    (root / "bin").mkdir()
    (root / "bin/browser-mcp.exe").touch()
    guide = root / "skills/workbuddy-browser-use/SKILL.md"
    guide.parent.mkdir(parents=True)
    guide.write_text("Official skill", encoding="utf8")
    server = {"command": "${CODEBUDDY_PLUGIN_ROOT}/bin/browser-mcp.exe", "args": []}
    (root / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"browser": server}}), encoding="utf8"
    )
    return guide


def test_native_browser_is_registered_once(session, tmp_path, monkeypatch):
    guide = browser_package(tmp_path)
    other = tmp_path / "other"
    monkeypatch.setattr(
        plugins,
        "desktop_plugins",
        lambda _: {plugins.BROWSER: tmp_path, "other": other},
    )
    session.result("initialize", account={"name": "test"})
    session.messages.extend(
        [
            {
                "type": "system",
                "subtype": "init",
                "session_id": "prior",
                "mcp_server_errors": ["agent_for_research"],
            },
            {
                "type": "assistant",
                "message": {
                    "content": [
                        {
                            "type": "tool_use",
                            "name": "DeferExecuteTool",
                            "input": {"toolName": "mcp__browser__browsers_list"},
                        }
                    ]
                },
            },
            {"type": "result", "subtype": "success", "result": "ok"},
        ]
    )
    t = turn(tmp_path, [])
    statuses = []
    t.on_status = statuses.append
    assert RUNNERS["workbuddy"](t) == "ok"
    assert any("科研工具未能连接" in text for text in statuses)
    assert any("正在操作浏览器" in text for text in statuses)
    assert session.env["CODEBUDDY_BUILTIN_SKILLS_DIR"] == str(tmp_path / "skills")
    assert str(other) in session.args and str(tmp_path) not in session.args
    servers = json.loads(session.args[session.args.index("--mcp-config") + 1])
    assert servers["mcpServers"] == {
        "agent_for_research": t.mcp,
        "browser": {"command": str(tmp_path / "bin/browser-mcp.exe"), "args": []},
    }
    assert guide.read_text("utf8") == "Official skill"
    assert session.sent[-1]["message"]["content"] == t.prompt


@pytest.mark.parametrize("case", ["disabled", "missing", "configured", "changed"])
def test_browser_registration_preserves_existing_fallback(tmp_path, case):
    guide = browser_package(tmp_path)
    packages = {} if case == "disabled" else {plugins.BROWSER: tmp_path}
    env = {"CODEBUDDY_BUILTIN_SKILLS_DIR": "existing"} if case == "configured" else {}
    if case == "missing":
        guide.unlink()
    if case == "changed":
        (tmp_path / ".mcp.json").write_text("{}", encoding="utf8")
    before = (packages.copy(), env.copy())
    assert plugins.native_browser(packages, env) == {}
    assert (packages, env) == before


def test_login_before_paper(session, tmp_path):
    session.result("initialize", account=None)
    with pytest.raises(ClientError, match="登录 WorkBuddy"):
        wb.run(turn(tmp_path, []))
    assert len(session.sent) == 1 and "paper" not in str(session.sent)


def test_cancelled_before_paper(session, tmp_path):
    session.result("initialize", account={"name": "test"})
    t = turn(tmp_path, [])
    t.cancelled.set()
    with pytest.raises(ClientCancelled):
        wb.run(t)
    assert "paper" not in str(session.sent)


@pytest.mark.parametrize(
    "case",
    [
        "valid",
        "foreign",
        "extra",
        "nested",
        "review",
        "alternate",
        "unknown",
        "ask",
        "claude",
    ],
)
def test_deferred_tool_approval(case):
    from zotero_research.client_permissions import TurnPermissions
    from zotero_research.client_interaction import claude_request

    name = "mcp__agent_for_research__library_search"
    args = {
        "toolName": name,
        "params": {"query": "bert", "mode": "fulltext", "limit": 10},
    }
    request = {
        "subtype": "can_use_tool",
        "tool_name": "DeferExecuteTool",
        "input": args,
    }
    if case == "foreign":
        args["toolName"] = "mcp__other__library_search"
    if case == "extra":
        args["serverName"] = "other"
    if case == "nested":
        args["params"]["requiresHumanApproval"] = True
    if case == "review":
        request["requiresHumanApproval"] = True
    if case == "alternate":
        request["arguments"] = {}
    if case == "unknown":
        args["toolName"] = "mcp__agent_for_research__write"
    prompts = []

    def deny(r):
        prompts.append(r)
        return {"option": "reject"}

    answer = claude_request(
        {"request": request, "request_id": "one"},
        deny,
        TurnPermissions("ask" if case == "ask" else "auto"),
        workbuddy=case != "claude",
    )
    reply = answer["response"]["response"]
    if case == "valid":
        assert reply == {"allowed": True, "updatedInput": args}
        assert not prompts
    else:
        assert len(prompts) == 1
        if case == "claude":
            assert reply["behavior"] == "deny"
        else:
            assert reply["allowed"] is False
