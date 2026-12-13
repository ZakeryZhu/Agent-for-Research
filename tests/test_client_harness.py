"""Harness keeps native desktop login and ACP child processes separate."""

from unittest.mock import Mock

import pytest

from zotero_research import client_harness, client_login
from zotero_research.client_process import ClientError, client_environment


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_desktop_acp_uses_bundled_cli_and_node_environment(
    tmp_path, monkeypatch, platform
):
    monkeypatch.setattr(client_harness.sys, "platform", platform)
    executable = tmp_path / (
        "DeepSeek Harness.exe"
        if platform == "win32"
        else "DeepSeek Harness.app/Contents/MacOS/DeepSeek Harness"
    )
    resources = (
        executable.parent / "resources"
        if platform == "win32"
        else executable.parent.parent / "Resources"
    )
    resources.mkdir(parents=True)
    with pytest.raises(ClientError, match="安装不完整"):
        client_harness.command(str(executable), "acp")
    (resources / "app.asar").write_bytes(b"synthetic archive")
    command = client_harness.command(str(executable), "acp")
    assert command == [
        str(executable),
        "--expose-internals",
        str(
            resources
            / "app.asar/dsh/node_modules/@deepseek-ai/dsh-desktop-host/lib/cli.js"
        ),
        "acp",
    ]
    monkeypatch.setenv("ELECTRON_RUN_AS_NODE", "inherited")
    assert client_environment(str(executable))["ELECTRON_RUN_AS_NODE"] == "1"
    assert "ELECTRON_RUN_AS_NODE" not in client_environment()
    assert "ELECTRON_RUN_AS_NODE" not in client_environment("codex")


def test_node_cli_resolves_interpreter_without_shell(tmp_path, monkeypatch):
    script = str(tmp_path / "a directory with spaces/bin.js")
    monkeypatch.setattr(client_harness.shutil, "which", lambda name: None)
    with pytest.raises(ClientError, match="Node.js"):
        client_harness.command(script, "acp")
    monkeypatch.setattr(client_harness.shutil, "which", lambda name: "node path")
    assert client_harness.command(script, "acp") == ["node path", script, "acp"]


def test_harness_login_opens_desktop_and_reports_launch_failure(tmp_path, monkeypatch):
    executable = str(tmp_path / "DeepSeek Harness.exe")
    monkeypatch.setattr(client_login, "executable", lambda *args: executable)
    monkeypatch.setenv("ELECTRON_RUN_AS_NODE", "1")
    launch = Mock()
    monkeypatch.setattr(client_login.subprocess, "Popen", launch)
    manager = client_login.ClientLogins()
    assert manager.start(tmp_path, "profile", "deepseek") == {
        "state": "opened",
        "id": "",
    }
    args, kwargs = launch.call_args
    assert args == ([executable],)
    assert not kwargs.get("shell")
    assert "ELECTRON_RUN_AS_NODE" not in kwargs["env"]
    assert not manager.busy()
    launch.side_effect = OSError("synthetic inaccessible program")
    with pytest.raises(ClientError, match="无法启动登录"):
        manager.start(tmp_path, "profile", "deepseek")
