"""Wire-level stdio MCP interoperability and CLI configuration/diagnostics."""

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import tomllib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from zotero_research import PROTOCOL, SERVICE_ID, VERSION
from zotero_research.cli import connection_config, main
from zotero_research.paths import atomic_json
from zotero_research.tool_client import BackendUnavailable, ToolClient


@pytest.fixture
def loopback_backend(tmp_path, monkeypatch):
    root = tmp_path / "runtime 中文 📚"
    root.mkdir()
    profile = root / "profiles" / "mcp-test-profile"
    profile.mkdir(parents=True)
    (profile / "sources.sqlite3").touch()
    monkeypatch.setenv("ZRA_HOME", str(root))
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.headers.get("Authorization") != "Bearer fixture-pairing-token":
                self.send_error(401)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {
                        "service": SERVICE_ID,
                        "protocol": PROTOCOL,
                        "version": VERSION,
                        "capabilities": ["research_tools_v1"],
                    }
                ).encode()
            )

        def do_POST(self):
            if self.headers.get("Authorization") != "Bearer fixture-pairing-token":
                self.send_error(401)
                return
            args = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, args))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {
                        "query": args.get("query"),
                        "documents": [{"title": "中文科研文献"}],
                    }
                ).encode()
            )

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    atomic_json(
        root / "endpoint.json",
        {"service": SERVICE_ID, "protocol": PROTOCOL, "port": server.server_port},
    )
    atomic_json(
        root / "pairing.json",
        {"service": SERVICE_ID, "protocol": PROTOCOL, "token": "fixture-pairing-token"},
    )
    yield root, calls
    server.shutdown()
    server.server_close()
    thread.join(3)


def test_official_sdk_launches_real_stdio_server_and_calls_tools(loopback_backend):
    root, calls = loopback_backend

    async def exercise():
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "zotero_research.cli", "--home", str(root), "mcp", "serve"],
            env={
                "PYTHONUTF8": "1",
                "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "backend/src"),
            },
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                initialized = await session.initialize()
                assert initialized.server_info.name == "agent-for-research"
                listed = await session.list_tools()
                assert {t.name for t in listed.tools} >= {
                    "library_search",
                    "document_read",
                    "citation_get",
                }
                result = await session.call_tool(
                    "library_search", {"query": "中文", "limit": 3}
                )
                assert not result.is_error
                assert result.structured_content["query"] == "中文"
                assert "中文科研文献" in result.content[0].text
                invalid = await session.call_tool("library_list", {"limit": -1})
                assert invalid.is_error
                assert len(calls) == 1
                unknown = await session.call_tool("run_command", {})
                assert unknown.is_error
                assert len(calls) == 1
                # A backend shutdown leaves the protocol connection usable and
                # reports an actionable tool error, without losing the catalog.
                (root / "endpoint.json").unlink()
                offline = await session.call_tool("library_status", {})
                assert offline.is_error
                assert "backend_not_ready" in offline.content[0].text
                assert len((await session.list_tools()).tools) == 6

    asyncio.run(asyncio.wait_for(exercise(), timeout=25))
    assert calls[0][0] == "/v1/mcp-test-profile/tools/library_search"


def test_task_stdio_sends_passages_once(loopback_backend):
    root, calls = loopback_backend
    task = "research_0123456789abcdef"

    async def exercise():
        params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "zotero_research.cli",
                "--home",
                str(root),
                "--task",
                task,
                "mcp",
                "serve",
            ],
            env={
                "PYTHONUTF8": "1",
                "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "backend/src"),
            },
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(
                    "library_search", {"query": "中文", "offset": 2}
                )
                assert not result.is_error
                assert result.structured_content is None
                assert len(result.content) == 1
                assert json.loads(result.content[0].text)["query"] == "中文"

    asyncio.run(asyncio.wait_for(exercise(), timeout=25))
    assert calls[0][0].endswith("/library_search?task_id=" + task)
    assert calls[0][1]["offset"] == 2


@pytest.mark.parametrize("target", ["codex", "claude", "antigravity"])
def test_client_config_is_parseable_secret_free_and_pins_profile(
    loopback_backend, target
):
    root, _ = loopback_backend
    text = connection_config(ToolClient(root=root), target)
    config = tomllib.loads(text) if target == "codex" else json.loads(text)
    entry = config["mcp_servers" if target == "codex" else "mcpServers"][
        "agent_for_research"
    ]
    assert Path(entry["command"]).is_absolute()
    assert "mcp-test-profile" in entry["args"]
    assert entry["env"]["ZRA_HOME"] == str(root.resolve())
    assert "fixture-pairing-token" not in text


def test_cli_routes_and_diagnostics_share_the_authenticated_client(
    loopback_backend, capsys
):
    _, calls = loopback_backend
    assert main(["--json", "library", "search", "中文"]) == 0
    assert json.loads(capsys.readouterr().out)["query"] == "中文"
    assert main(["doctor"]) == 0
    doctor = json.loads(capsys.readouterr().out)
    assert doctor["profile"] == "mcp-test-profile"
    assert "token" not in json.dumps(doctor)
    assert len(calls) == 1
    assert main(["tools", "call", "library_list", "--arguments", "[]"]) == 1
    assert capsys.readouterr().out == ""


def test_multiple_profiles_require_explicit_selection(loopback_backend):
    root, _ = loopback_backend
    other = root / "profiles" / "other-profile"
    other.mkdir()
    (other / "sources.sqlite3").touch()
    with pytest.raises(BackendUnavailable, match="profile_required"):
        ToolClient(root=root).selected_profile()
    assert ToolClient("other-profile", root).selected_profile() == "other-profile"
    with pytest.raises(ValueError, match="invalid_profile"):
        ToolClient("../../private", root)


def test_legacy_research_never_silently_ignores_a_zotero_profile(capsys):
    assert main(["--profile", "mcp-test-profile", "research", "ask", "question"]) == 1
    assert "standalone_commands_use_their_own_configuration" in capsys.readouterr().err


def test_pairing_discovery_rejects_untrusted_values(loopback_backend):
    root, _ = loopback_backend
    atomic_json(
        root / "endpoint.json",
        {
            "service": SERVICE_ID,
            "protocol": PROTOCOL,
            "port": True,
            "url": "https://example.invalid",
        },
    )
    with pytest.raises(BackendUnavailable, match="backend_not_ready"):
        ToolClient(root=root).connection()


def test_http_redirect_does_not_forward_pairing_token(loopback_backend, monkeypatch):
    root, _ = loopback_backend
    seen = []
    original = httpx.AsyncClient

    def redirect(request):
        seen.append(str(request.url))
        return httpx.Response(302, headers={"Location": "https://example.invalid"})

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(redirect), **kw),
    )
    with pytest.raises(BackendUnavailable, match="backend_request_failed"):
        asyncio.run(ToolClient(root=root).health())
    assert len(seen) == 1 and seen[0].startswith("http://127.0.0.1:")


@pytest.mark.parametrize("command", ["rag", "research", "chunk"])
def test_unified_cli_forwards_legacy_help(command, tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "zotero_research.cli", command, "--help"],
        env={**os.environ, "ZRA_HOME": str(tmp_path)},
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=25,
    )
    assert result.returncode == 0, result.stderr
    assert "usage:" in result.stdout
