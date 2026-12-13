"""Real directory exports for the macOS Chromium picker; no signed-in files."""

import base64
import json
import os
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace

import pytest

from zotero_research import browser_install


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    home = tmp_path / "用户"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(sys, "platform", "darwin")
    root = tmp_path / "Agent for Research.app" / "Contents" / "Resources"
    root.mkdir(parents=True)
    source = Path(__file__).resolve().parents[1] / "browser-extension"
    shutil.copytree(source, root / "browser-extension")
    host = root / "browser-host"
    host.write_text("#!/bin/sh\nexit 0\n")
    host.chmod(0o755)
    return root, home / "Agent for Research" / "browser-extension"


def snapshot(directory):
    return {
        str(p.relative_to(directory)): p.read_bytes()
        for p in directory.rglob("*")
        if p.is_file()
    }


def update_source(root):
    source = root / "browser-extension"
    for name in ("adapter.js", "background.js"):
        (source / name).write_text("// replacement for " + name)
    (source / "a-new.js").write_text("// new asset")
    path = source / "manifest.json"
    value = json.loads(path.read_text())
    value["version"] = "0.2.3"
    path.write_text(json.dumps(value))


@pytest.mark.parametrize("preexisting_empty", [False, True])
def test_mac_export_is_a_real_stable_folder_with_same_identity(
    bundle, preexisting_empty
):
    root, destination = bundle
    if preexisting_empty:
        destination.mkdir(parents=True)
    result = browser_install.install(root)
    assert Path(result["extension_path"]) == destination
    assert destination.is_dir() and not destination.is_symlink()
    assert not any(p.is_symlink() for p in destination.rglob("*"))
    assert snapshot(destination) == snapshot(root / "browser-extension")
    key = json.loads((destination / "manifest.json").read_text())["key"]
    assert result["extension_id"] == browser_install.extension_id(key)
    for path in browser_install.mac_manifest_paths():
        host = json.loads(path.read_text())
        assert host["path"] == str(root / "browser-host")
        assert host["allowed_origins"] == browser_install.allowed_origins(key)
    assert not list(destination.parent.glob(".browser-extension-*"))


def test_repeated_preparation_keeps_export_path_and_unchanged_files(bundle):
    root, destination = bundle
    first = browser_install.install(root)
    timestamps = {
        p: p.stat().st_mtime_ns for p in destination.rglob("*") if p.is_file()
    }
    second = browser_install.install(root)
    assert second == first
    assert timestamps == {p: p.stat().st_mtime_ns for p in timestamps}
    assert snapshot(destination) == snapshot(root / "browser-extension")
    assert not list(destination.parent.glob(".browser-extension-*"))


def test_export_path_follows_each_users_home_instead_of_a_fixed_account(
    bundle, tmp_path, monkeypatch
):
    root, _ = bundle
    results = []
    for name in ("alice", "另一位用户 with spaces"):
        user_home = tmp_path / name
        user_home.mkdir()
        monkeypatch.setattr(Path, "home", lambda: user_home)
        result = browser_install.install(root)
        expected = user_home / "Agent for Research" / "browser-extension"
        assert Path(result["extension_path"]) == expected
        assert snapshot(expected) == snapshot(root / "browser-extension")
        results.append(result)
    assert results[0]["extension_path"] != results[1]["extension_path"]
    assert results[0]["extension_id"] == results[1]["extension_id"]


def test_upgrade_replaces_assets_before_manifest_and_preserves_extension_id(
    bundle, monkeypatch
):
    root, destination = bundle
    first = browser_install.install(root)
    update_source(root)
    published = []
    replace = os.replace

    def record(source, target):
        if Path(target).is_relative_to(destination):
            published.append(str(Path(target).relative_to(destination)))
        return replace(source, target)

    monkeypatch.setattr(browser_install.os, "replace", record)
    updated = browser_install.install(root)
    assert updated == first
    assert published[-1] == "manifest.json"
    assert set(published) == {
        "adapter.js",
        "background.js",
        "a-new.js",
        "manifest.json",
    }
    assert snapshot(destination) == snapshot(root / "browser-extension")


@pytest.mark.parametrize("already_installed", [False, True])
def test_source_copy_failure_never_changes_existing_export(
    bundle, monkeypatch, already_installed
):
    root, destination = bundle
    if already_installed:
        browser_install.install(root)
    before = snapshot(destination)
    native_before = {
        p: p.read_bytes() for p in browser_install.mac_manifest_paths() if p.exists()
    }
    update_source(root)

    def partial_copy_then_fail(source, prepared):
        Path(prepared).mkdir()
        shutil.copy2(Path(source) / "manifest.json", Path(prepared) / "manifest.json")
        raise OSError("synthetic source read/copy failure")

    monkeypatch.setattr(browser_install.shutil, "copytree", partial_copy_then_fail)
    with pytest.raises(OSError, match="source read/copy"):
        browser_install.install(root)
    assert snapshot(destination) == before
    assert destination.exists() is already_installed
    assert native_before == {
        p: p.read_bytes() for p in browser_install.mac_manifest_paths() if p.exists()
    }
    assert not list(destination.parent.glob(".browser-extension-*"))


@pytest.mark.parametrize("failure_name", ["background.js", "manifest.json"])
def test_failed_publish_rolls_back_replaced_files_and_new_assets(
    bundle, monkeypatch, failure_name
):
    root, destination = bundle
    browser_install.install(root)
    before = snapshot(destination)
    update_source(root)
    replace = os.replace
    failed = False

    def fail_once(source, target):
        nonlocal failed
        if Path(target) == destination / failure_name and not failed:
            failed = True
            raise OSError("synthetic publish failure")
        return replace(source, target)

    monkeypatch.setattr(browser_install.os, "replace", fail_once)
    with pytest.raises(OSError, match="publish failure"):
        browser_install.install(root)
    assert failed and snapshot(destination) == before
    assert not list(destination.parent.glob(".browser-extension-*"))
    # A failed update is retryable without a reset or manual deletion.
    browser_install.install(root)
    assert snapshot(destination) == snapshot(root / "browser-extension")


@pytest.mark.parametrize(
    "foreign_manifest", [None, "malformed", "other-key", "non-object"]
)
def test_nonempty_foreign_directory_is_not_overwritten(bundle, foreign_manifest):
    root, destination = bundle
    destination.mkdir(parents=True)
    (destination / "personal.txt").write_text("leave this file alone")
    if foreign_manifest == "malformed":
        (destination / "manifest.json").write_text("not JSON")
    elif foreign_manifest == "other-key":
        (destination / "manifest.json").write_text(
            json.dumps({"key": base64.b64encode(b"other-extension").decode()})
        )
    elif foreign_manifest == "non-object":
        (destination / "manifest.json").write_text("[]")
    before = snapshot(destination)
    with pytest.raises(ValueError, match="未覆盖现有文件"):
        browser_install.install(root)
    assert snapshot(destination) == before
    assert not any(p.exists() for p in browser_install.mac_manifest_paths())


@pytest.mark.parametrize("location", ["parent", "destination", "asset"])
def test_export_does_not_write_through_symlinks(bundle, tmp_path, location):
    root, destination = bundle
    elsewhere = tmp_path / "unrelated"
    elsewhere.mkdir()
    (elsewhere / "personal.txt").write_text("untouched")
    try:
        if location == "parent":
            destination.parent.symlink_to(elsewhere, target_is_directory=True)
        elif location == "destination":
            destination.parent.mkdir()
            destination.symlink_to(elsewhere, target_is_directory=True)
        else:
            browser_install.install(root)
            (destination / "linked.txt").symlink_to(elsewhere / "personal.txt")
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("Windows account cannot create symbolic links")
        raise
    with pytest.raises(ValueError, match="符号链接"):
        browser_install.install(root)
    assert (elsewhere / "personal.txt").read_text() == "untouched"


@pytest.mark.parametrize("export_extension", [True, False])
def test_windows_exports_visible_folder_and_registers_bundled_host(
    bundle, monkeypatch, export_extension
):
    root, destination = bundle
    monkeypatch.setattr(sys, "platform", "win32")
    (root / "BrowserHost.exe").write_bytes(b"synthetic executable")
    registrations = []

    class Key:
        def __init__(self, path):
            self.path = path

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    registry = SimpleNamespace(
        HKEY_CURRENT_USER=1,
        REG_SZ=1,
        CreateKey=lambda hive, path: Key(path),
        SetValueEx=lambda key, name, reserved, kind, value: registrations.append(
            (key.path, value)
        ),
    )
    monkeypatch.setitem(sys.modules, "winreg", registry)
    result = browser_install.install(root, export_extension=export_extension)
    assert result["extension_path"] == (str(destination) if export_extension else None)
    assert result["store_ready"] is True
    assert len(registrations) == 2
    if export_extension:
        assert snapshot(destination) == snapshot(root / "browser-extension")
    else:
        assert not destination.exists()
    native = json.loads((root / "browser-native-host.json").read_text())
    key = json.loads((root / "browser-extension/manifest.json").read_text())["key"]
    assert native["allowed_origins"] == browser_install.allowed_origins(key)
    assert json.loads((root / "browser-native-host.json").read_text())["path"] == str(
        root / "BrowserHost.exe"
    )


def test_first_publish_failure_restores_preexisting_empty_directory(
    bundle, monkeypatch
):
    root, destination = bundle
    destination.mkdir(parents=True)

    def fail(*args):
        raise OSError("synthetic first publish failure")

    monkeypatch.setattr(browser_install.os, "replace", fail)
    with pytest.raises(OSError, match="synthetic first publish failure"):
        browser_install.install(root)
    assert destination.is_dir() and not list(destination.iterdir())
    assert not list(destination.parent.glob(".browser-extension-*"))


def test_automatic_host_setup_preserves_development_files(bundle):
    root, destination = bundle
    destination.mkdir(parents=True)
    (destination / "personal.txt").write_text("keep existing files")
    before = snapshot(destination)
    assert browser_install.prepare_bundled_host(root) is True
    assert snapshot(destination) == before
    for path in browser_install.mac_manifest_paths():
        value = json.loads(path.read_text())
        assert value["path"] == str(root / "browser-host")


def test_automatic_host_setup_failure_does_not_block_runtime(bundle, monkeypatch):
    root, _ = bundle

    def denied(*args, **kwargs):
        raise PermissionError("synthetic permission denial")

    monkeypatch.setattr(browser_install, "install", denied)
    assert browser_install.prepare_bundled_host(root) is False
    assert browser_install.prepare_bundled_host(root / "missing") is False


def test_store_setup_preserves_existing_development_folder(bundle):
    root, destination = bundle
    destination.mkdir(parents=True)
    (destination / "personal.txt").write_text("do not touch this folder")
    before = snapshot(destination)
    result = browser_install.install(root, export_extension=False)
    assert result["store_ready"] is True and result["extension_path"] is None
    assert snapshot(destination) == before
    for path in browser_install.mac_manifest_paths():
        value = json.loads(path.read_text())
        assert value["allowed_origins"] == [
            "chrome-extension://" + result["extension_id"] + "/",
            "chrome-extension://kicpmaiahhhhnebkneanhnfhfagnbgil/",
            "chrome-extension://ljjlhhokbinopdkjeioeodejpmhibdbg/",
        ]


@pytest.mark.parametrize(
    "ident",
    [
        "cpgcpmojhaijmklipejgccbaiflnjegl",
        "kicpmaiahhhhnebkneanhnfhfagnbgil",
        "ljjlhhokbinopdkjeioeodejpmhibdbg",
    ],
)
def test_mac_host_accepts_exact_identities_only(bundle, monkeypatch, ident):
    from zotero_research import browser_host, mac_browser_host

    root, _ = bundle
    monkeypatch.setenv("ZRA_BUNDLE_ROOT", str(root))
    calls = []
    monkeypatch.setattr(browser_host, "main", lambda: calls.append("connected"))
    origin = "chrome-extension://" + ident + "/"
    for candidate in (
        origin + "extra",
        origin.replace("chrome-", ""),
        origin.upper(),
        origin.replace(ident, ident + "a"),
    ):
        monkeypatch.setattr(sys, "argv", ["browser-host", candidate])
        assert mac_browser_host.main() == 2
        assert not calls
    monkeypatch.setattr(sys, "argv", ["browser-host", origin])
    assert mac_browser_host.main() == 0
    assert calls == ["connected"]
