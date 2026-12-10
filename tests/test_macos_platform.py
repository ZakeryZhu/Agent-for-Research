"""Cross-platform contracts; synthetic directories and credentials only."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from zotero_research import paths, browser_install
from zotero_research.launcher import acquire_lock, remove_own_endpoint
from zotero_research.settings import Vault
from rag_chunking.accelerator import parser_device


@pytest.mark.parametrize("registered", [True, False])
def test_mac_install_does_not_replace_registered_old_plugin_without_registration(
    tmp_path, monkeypatch, registered
):
    import importlib.util
    import zipfile

    spec = importlib.util.spec_from_file_location(
        "mac_install", Path(__file__).parents[1] / "scripts/install_macos.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    app = tmp_path / "bundle.app"
    launcher = app / "Contents/MacOS/zra-launcher"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("test fixture")
    profile = tmp_path / "profile"
    profile.mkdir()
    (profile / "prefs.js").write_text("untouched preferences")
    extension = profile / "extensions/research-agent@zra.local.xpi"
    extension.parent.mkdir()
    extension.write_bytes(b"old plugin")
    if registered:
        (profile / "extensions.json").write_text(
            json.dumps(
                {
                    "addons": [
                        {
                            "id": "research-agent@zra.local",
                            "version": "0.3.22",
                            "active": True,
                        }
                    ]
                }
            )
        )
    xpi = tmp_path / "new-plugin.xpi"
    with zipfile.ZipFile(xpi, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"version": "0.3.23"}))
    data = tmp_path / "data"
    monkeypatch.setenv("ZRA_HOME", str(data))
    monkeypatch.setattr(module.subprocess, "run", lambda *a, **kw: None)
    module.install(app, xpi, profile, destination=tmp_path / "Applications")
    receipt = json.loads((data / "install-receipt.json").read_text())
    assert receipt["requires_plugin_install"] is registered
    assert Path(receipt["plugin_package"]).read_bytes() == xpi.read_bytes()
    assert extension.read_bytes() == (b"old plugin" if registered else xpi.read_bytes())
    assert (profile / "prefs.js").read_text() == "untouched preferences"
    assert Path(receipt["backups"][0]).read_bytes() == b"old plugin"


@pytest.mark.parametrize(
    "platform,folder",
    [("darwin", "Library/Application Support"), ("win32", "LocalAppData")],
)
def test_platform_default_and_explicit_home(tmp_path, monkeypatch, platform, folder):
    monkeypatch.delenv("ZRA_HOME")
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))
    assert paths.home() == tmp_path / folder / "ZoteroResearchAgent"
    override = tmp_path / "中文 空格"
    monkeypatch.setenv("ZRA_HOME", str(override))
    assert paths.home() == override


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions and flock")
def test_private_files_and_competing_process(tmp_path, monkeypatch):
    root = paths.home()
    paths.atomic_json(root / "pairing.json", {"token": "synthetic"})
    assert root.stat().st_mode & 0o777 == 0o700
    assert (root / "pairing.json").stat().st_mode & 0o777 == 0o600
    lock = acquire_lock(root)
    try:
        process = subprocess.run(
            [
                sys.executable,
                "-c",
                "from zotero_research.paths import home; from zotero_research.launcher import acquire_lock; print(acquire_lock(home()) is None)",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        assert process.stdout.strip() == "True"
    finally:
        lock.close()
    released = acquire_lock(root)
    assert released is not None
    released.close()


def test_mac_registration_uses_stable_identity_and_owned_uninstall(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "user")
    root = tmp_path / "中文 Bundle"
    (root / "browser-extension").mkdir(parents=True)
    manifest = Path(__file__).resolve().parents[1] / "browser-extension/manifest.json"
    (root / "browser-extension/manifest.json").write_bytes(manifest.read_bytes())
    (root / "browser-host").write_text("#!/bin/sh\nexit 0\n")
    (root / "browser-host").chmod(0o755)
    result = browser_install.install(root)
    expected = browser_install.extension_id(json.loads(manifest.read_text())["key"])
    assert result["extension_id"] == expected
    chrome, edge = browser_install.mac_manifest_paths()
    for p in (chrome, edge):
        value = json.loads(p.read_text())
        assert value["path"] == str(root / "browser-host")
        assert value["allowed_origins"] == [
            "chrome-extension://" + expected + "/",
            "chrome-extension://kicpmaiahhhhnebkneanhnfhfagnbgil/",
            "chrome-extension://ljjlhhokbinopdkjeioeodejpmhibdbg/",
        ]
    # An old uninstaller must not remove a registration belonging to a newer bundle.
    edge.write_text(json.dumps(value | {"path": str(tmp_path / "new/browser-host")}))
    browser_install.uninstall(root)
    assert not chrome.exists() and edge.exists()


def test_mac_host_rejects_untrusted_origin_before_discovery(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("ZRA_BUNDLE_ROOT", str(root))
    for args in ([], ["chrome-extension://not-the-extension/"]):
        result = subprocess.run(
            [sys.executable, "-m", "zotero_research.mac_browser_host", *args],
            capture_output=True,
        )
        assert result.returncode == 2 and not result.stdout


@pytest.mark.parametrize("store", ["development", "chrome", "edge"])
def test_mac_host_accepts_only_exact_known_origins(monkeypatch, store):
    from zotero_research import browser_host, mac_browser_host

    root = Path(__file__).resolve().parents[1]
    key = json.loads((root / "browser-extension/manifest.json").read_text())["key"]
    ident = {
        "chrome": "kicpmaiahhhhnebkneanhnfhfagnbgil",
        "edge": "ljjlhhokbinopdkjeioeodejpmhibdbg",
        "development": browser_install.extension_id(key),
    }[store]
    origin = "chrome-extension://" + ident + "/"
    called = []
    monkeypatch.setenv("ZRA_BUNDLE_ROOT", str(root))
    monkeypatch.setattr(browser_host, "main", lambda: called.append(True))
    monkeypatch.setattr(sys, "argv", ["browser-host", origin])
    assert mac_browser_host.main() == 0 and called == [True]
    for invalid in (origin.rstrip("/"), origin + "extra", "https://" + ident + "/"):
        monkeypatch.setattr(sys, "argv", ["browser-host", invalid])
        assert mac_browser_host.main() == 2
    assert called == [True]


def test_keychain_denial_is_visible_and_never_falls_back_to_json(tmp_path):
    class Denied:
        def get_password(self, *args):
            raise PermissionError("sensitive provider diagnostic")

        def set_password(self, *args):
            raise PermissionError("sensitive provider diagnostic")

        def delete_password(self, *args):
            raise PermissionError("sensitive provider diagnostic")

    vault = Vault("synthetic-mac", Denied())
    assert vault.get("example") is None and "拒绝读取" in vault.last_error
    with pytest.raises(ValueError, match="保存失败"):
        vault.put("example", "synthetic")
    with pytest.raises(ValueError, match="清除失败"):
        vault.clear("example")
    assert vault.put("example", "synthetic", session_only=True) == "session"
    assert vault.get("example") == "synthetic"
    assert not (tmp_path / "settings.json").exists()


@pytest.mark.parametrize(
    "module,accepted",
    [
        ("keyring.backends.macOS", True),
        ("keyrings.alt.file", False),
        ("keyring.backends.fail", False),
    ],
)
def test_only_trusted_macos_backend_is_selected(monkeypatch, module, accepted):
    import keyring

    monkeypatch.setattr(sys, "platform", "darwin")
    backend = type("Keyring", (), {"__module__": module})()
    monkeypatch.setattr(keyring, "get_keyring", lambda: backend)
    assert (Vault("synthetic").backend is backend) == accepted


def test_mps_is_explicit_and_cuda_default_is_preserved(monkeypatch):
    import torch

    monkeypatch.delenv("ZRA_PDF_DEVICE", raising=False)
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    monkeypatch.setattr(torch.backends.mps, "is_available", lambda: True)
    assert parser_device() == "cpu"
    assert parser_device("mps") == "mps"
    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
    assert parser_device() == "cuda"
    monkeypatch.setattr(torch.backends.mps, "is_available", lambda: False)
    with pytest.raises(ValueError, match="不可用"):
        parser_device("mps")


def test_invalid_device_is_rejected():
    with pytest.raises(ValueError, match="计算设备"):
        parser_device("unknown")


def test_shutdown_removes_only_the_exiting_process_endpoint(tmp_path):
    endpoint = tmp_path / "endpoint.json"
    endpoint.write_text(json.dumps({"pid": os.getpid() + 1}))
    remove_own_endpoint(tmp_path)
    assert endpoint.exists()
    endpoint.write_text(json.dumps({"pid": os.getpid()}))
    remove_own_endpoint(tmp_path)
    assert not endpoint.exists()
    remove_own_endpoint(tmp_path)
