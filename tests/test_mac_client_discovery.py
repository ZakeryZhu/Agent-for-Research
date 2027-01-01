"""Discover only callable client entry points, even outside a shell session."""

from pathlib import Path

import pytest

from zotero_research import client_settings, client_workspace


@pytest.fixture
def mac(tmp_path, monkeypatch):
    monkeypatch.setattr(client_settings.sys, "platform", "darwin")
    monkeypatch.setattr(client_settings.shutil, "which", lambda name: None)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    # Never pick up a real Homebrew binary or app on the developer's Mac.
    is_file = Path.is_file
    monkeypatch.setattr(
        Path, "is_file", lambda p: p.is_relative_to(tmp_path) and is_file(p)
    )

    def install(relative):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("fixture")
        path.chmod(0o700)
        return str(path.resolve())

    return install


CHATGPT = "Applications/ChatGPT.app/Contents/Resources/codex-cli/"
AGY_DESKTOP = "Applications/Antigravity.app/Contents/MacOS/Antigravity"


@pytest.mark.parametrize(
    "kind,path",
    [
        ("codex", CHATGPT + "bin/codex"),
        ("codex", CHATGPT + "CodexCLI.app/Contents/MacOS/codex"),
        ("codex", "Applications/Codex.app/Contents/Resources/codex"),
        ("claude", ".npm-global/bin/claude"),
        ("claude", ".claude/local/claude"),
        ("antigravity", "bin/agy"),
        ("antigravity", "Applications/Antigravity.app/Contents/Resources/bin/agy"),
        (
            "deepseek",
            "Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh",
        ),
    ],
)
def test_mac_fallback_only_after_existing_locations(mac, monkeypatch, kind, path):
    fallback = mac(path)
    assert client_settings.executable(kind) == fallback
    previous = mac(".local/bin/" + client_settings.COMMANDS[kind])
    assert client_settings.executable(kind) == previous
    on_path = mac("shell/bin/client")
    monkeypatch.setattr(client_settings.shutil, "which", lambda name: on_path)
    assert client_settings.executable(kind) == on_path
    override = mac("user choice/client")
    assert client_settings.executable(kind, override) == override
    assert client_settings.executable(kind, override + "-missing") is None


def test_codex_prefers_launcher_and_does_not_persist_discovery(mac, tmp_path):
    mac(CHATGPT + "CodexCLI.app/Contents/MacOS/codex")
    launcher = mac(CHATGPT + "bin/codex")
    settings = client_settings.public(tmp_path)
    codex = settings["clients"]["codex"]
    assert codex["installed"] and codex["detected"] == launcher
    assert codex["executable"] == ""
    assert settings["default"] == "api"
    assert not (tmp_path / "clients.json").exists()


def test_unusable_launcher_falls_through_to_native_codex(mac, monkeypatch):
    launcher = mac(CHATGPT + "bin/codex")
    native = mac(CHATGPT + "CodexCLI.app/Contents/MacOS/codex")
    monkeypatch.setattr(
        client_settings.os, "access", lambda path, mode: str(path.resolve()) != launcher
    )
    assert client_settings.executable("codex") == native


def test_desktop_harness_keeps_precedence_over_bundled_dsh(mac):
    base = "Applications/DeepSeek Harness.app/Contents/"
    mac(base + "Resources/runtime/cli/bin/dsh")
    desktop = mac(base + "MacOS/DeepSeek Harness")
    assert client_settings.executable("deepseek") == desktop


def test_claude_nvm_uses_numeric_order_and_skips_invalid_versions(mac):
    base = ".nvm/versions/node/"
    mac(base + "v9.20.1/bin/claude")
    expected = mac(base + "v22.10.0/bin/claude")
    mac(base + "v22.9.0/bin/claude")
    mac(base + "v25.0.1/bin/node")
    mac(base + "vlatest/bin/claude")
    assert client_settings.executable("claude") == expected


def test_desktop_is_not_an_acp_server(mac, tmp_path):
    mac(AGY_DESKTOP)
    mac("Applications/Antigravity.app/Contents/Resources/bin/agy-desktop-helper")
    item = client_settings.public(tmp_path)["clients"]["antigravity"]
    assert not item["installed"] and not item["detected"]
    result = client_workspace.check_client(tmp_path, "antigravity")
    assert not result["ready"] and not result["installed"]
    assert "agy" in result["message"] == item["missing_hint"]
    mac(".local/bin/agy")
    assert (
        "missing_hint" not in client_settings.public(tmp_path)["clients"]["antigravity"]
    )


@pytest.mark.parametrize("platform", ["win32", "linux"])
def test_other_platforms_do_not_use_mac_fallbacks(mac, monkeypatch, platform):
    mac(CHATGPT + "bin/codex")
    mac(AGY_DESKTOP)
    mac("bin/agy")
    mac(".npm-global/bin/claude")
    monkeypatch.setattr(client_settings.sys, "platform", platform)
    for kind in ("codex", "claude", "antigravity"):
        assert client_settings.executable(kind) is None


def test_mac_codex_server_uses_bundled_binary_without_rewriting_launcher(
    mac, monkeypatch
):
    from zotero_research import codex_host

    launcher = mac(CHATGPT + "bin/codex")
    assert codex_host._desktop_server_cli(launcher) == launcher
    native = mac(CHATGPT + "CodexCLI.app/Contents/MacOS/codex")
    assert client_settings.executable("codex") == launcher
    assert codex_host._desktop_server_cli(launcher) == native
    assert codex_host._desktop_server_cli(native) == native
    assert client_settings.executable("codex") == launcher
    monkeypatch.setattr(codex_host.sys, "platform", "win32")
    assert codex_host._desktop_server_cli(launcher) == launcher


def test_mac_codex_server_preserves_nonbundle_paths_and_unusable_targets(
    mac, monkeypatch
):
    from zotero_research import codex_host

    folder = CHATGPT.replace("ChatGPT.app", "Other.app")
    custom = mac(folder + "bin/codex")
    mac(folder + "CodexCLI.app/Contents/MacOS/codex")
    assert codex_host._desktop_server_cli(custom) == custom
    launcher = mac(CHATGPT + "bin/codex")
    native = mac(CHATGPT + "CodexCLI.app/Contents/MacOS/codex")
    monkeypatch.setattr(codex_host.os, "access", lambda path, mode: str(path) != native)
    assert codex_host._desktop_server_cli(launcher) == launcher
