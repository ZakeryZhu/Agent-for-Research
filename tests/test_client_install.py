"""Offline installer, discovery, and API regression tests for both release targets."""

from contextlib import contextmanager
from dataclasses import replace
import hashlib
import io
import json
from pathlib import Path
import tarfile
from types import SimpleNamespace
from urllib.parse import urlsplit
import zipfile

from fastapi.testclient import TestClient
import httpx
import pytest

from zotero_research import (
    client_harness,
    client_install,
    client_packages,
    client_settings,
    workbuddy_install,
)
from zotero_research.api import create_app
from zotero_research.client_process import ClientError, JsonProcess
from zotero_research.paths import home_path


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(client_settings.shutil, "which", lambda name: None)
    monkeypatch.setattr(client_harness, "candidates", lambda: [])
    # Platform cases use a temporary filesystem, never the host registry.
    monkeypatch.setattr(workbuddy_install, "_windows", lambda: ())
    monkeypatch.setattr(client_settings.sys, "platform", "darwin")
    monkeypatch.setattr(client_packages.platform, "machine", lambda: "arm64")
    is_file = Path.is_file
    monkeypatch.setattr(
        Path, "is_file", lambda p: p.is_relative_to(tmp_path) and is_file(p)
    )
    # No test may contact an upstream package registry.
    monkeypatch.setattr(
        httpx, "stream", lambda *a, **kw: pytest.fail("unexpected download")
    )
    return tmp_path


def payload(package):
    data = io.BytesIO()
    if package.url.endswith(".exe"):
        return b"binary"
    if package.url.endswith(".whl"):
        with zipfile.ZipFile(data, "w") as wheel:
            for name in package.files:
                wheel.writestr(package.prefix + name, b"binary")
            wheel.writestr("../outside", b"unexpected")
    else:
        with tarfile.open(fileobj=data, mode="w:gz") as bundle:
            for name in [*package.files, "../outside"]:
                item = tarfile.TarInfo(package.prefix + name)
                item.size = 6
                bundle.addfile(item, io.BytesIO(b"binary"))
    return data.getvalue()


def mock_source(monkeypatch, package, contents, status=200):
    calls = []

    @contextmanager
    def stream(method, url, **kwargs):
        assert method == "GET" and url == package.url
        assert kwargs["follow_redirects"] is False
        assert "Authorization" not in kwargs["headers"]
        calls.append(url)
        yield httpx.Response(
            status,
            request=httpx.Request(method, url),
            stream=httpx.ByteStream(contents),
        )

    monkeypatch.setattr(httpx, "stream", stream)
    return calls


@pytest.mark.parametrize("platform,machine", [("darwin", "arm64"), ("win32", "AMD64")])
def test_install_offers_match_every_combination_of_existing_clients(
    isolated, monkeypatch, platform, machine
):
    monkeypatch.setattr(client_settings.sys, "platform", platform)
    monkeypatch.setattr(client_packages.platform, "machine", lambda: machine)
    monkeypatch.setenv("LOCALAPPDATA", str(isolated / "Local"))
    kinds = ("codex", "claude", "antigravity", "deepseek")
    directory = isolated / ".local/bin"
    directory.mkdir(parents=True)
    suffix = ".exe" if platform == "win32" else ""
    for mask in range(1 << len(kinds)):
        present = {kind for i, kind in enumerate(kinds) if mask & (1 << i)}
        for kind in kinds:
            path = directory / (client_settings.COMMANDS[kind] + suffix)
            if kind in present:
                path.touch()
                path.chmod(0o700)
            else:
                path.unlink(missing_ok=True)
        rows = client_settings.public(isolated)["clients"]
        assert {k for k, row in rows.items() if "install" in row} == set(
            kinds
        ) - present
        assert {k for k, row in rows.items() if row["installed"]} == present
        assert all(
            row["permission_mode"] == "follow" and row["permission_policy_version"] == 3
            for row in rows.values()
        )
    assert not (isolated / "clients.json").exists()


@pytest.mark.parametrize("platform,kind", client_packages.PACKAGES)
def test_all_pinned_packages_install_once_and_detect_last(
    isolated, monkeypatch, platform, kind
):
    monkeypatch.setattr(client_settings.sys, "platform", platform)
    monkeypatch.setattr(
        client_packages.platform,
        "machine",
        lambda: "AMD64" if platform == "win32" else "arm64",
    )
    package = client_packages.package_for(kind)
    source = urlsplit(package.url)
    assert source.scheme == "https" and source.hostname in {
        "registry.npmjs.org",
        "storage.googleapis.com",
        "files.pythonhosted.org",
    }
    assert len(bytes.fromhex(package.digest)) in {32, 64}
    assert 0 < package.size < 512 * 1024**2
    assert all(
        not Path(name).is_absolute() and ".." not in Path(name).parts
        for name in package.files
    )
    data = payload(package)
    digest = hashlib.sha256 if len(package.digest) == 64 else hashlib.sha512
    package = replace(package, digest=digest(data).hexdigest(), size=len(data))
    monkeypatch.setitem(client_packages.PACKAGES, (platform, kind), package)
    calls = mock_source(monkeypatch, package, data)
    directory = client_settings.managed_directory(kind)
    assert client_settings.public(isolated)["clients"][kind]["install"] == {
        "version": package.version,
        "size": len(data),
    }
    assert not home_path().exists() and not calls
    cfg = client_install.install(isolated, kind)
    assert cfg["installed"] and "install" not in cfg and not cfg["executable"]
    assert cfg["login_supported"] == (kind != "deepseek")
    assert cfg["detected"] == str(directory / package.files[0])
    assert all((directory / name).read_bytes() == b"binary" for name in package.files)
    assert not list(isolated.rglob("outside"))
    assert client_install.install(isolated, kind) == cfg
    assert calls == [package.url] and not (isolated / "clients.json").exists()
    user_path = isolated / ("custom.exe" if platform == "win32" else "custom")
    user_path.write_bytes(b"existing")
    user_path.chmod(0o700)
    monkeypatch.setattr(client_settings.shutil, "which", lambda name: str(user_path))
    assert client_settings.executable(kind) == str(user_path.resolve())
    assert client_settings.executable(kind, str(isolated / "missing")) is None


@pytest.mark.parametrize(
    "status,body",
    [(200, b"bad"), (200, b"extra bytes"), (200, b""), (302, b""), (500, b"")],
)
def test_failed_download_has_no_partial_install_and_can_retry(
    isolated, monkeypatch, status, body
):
    key = ("darwin", "antigravity")
    original = client_packages.PACKAGES[key]
    pkg = replace(original, size=3, digest=hashlib.sha512(b"abc").hexdigest())
    monkeypatch.setitem(client_packages.PACKAGES, key, pkg)
    mock_source(monkeypatch, pkg, body, status)
    with pytest.raises(ClientError, match="校验失败|无法下载"):
        client_install.install(isolated, "antigravity")
    target = client_settings.managed_directory("antigravity")
    assert not list(target.parent.iterdir())
    data = payload(pkg)
    monkeypatch.setitem(
        client_packages.PACKAGES,
        key,
        replace(pkg, size=len(data), digest=hashlib.sha512(data).hexdigest()),
    )
    mock_source(monkeypatch, pkg, data)
    assert client_install.install(isolated, "antigravity")["installed"]


def test_install_respects_manual_path_and_platform(isolated, monkeypatch):
    cfg = {"clients": {"claude": {"executable": str(isolated / "missing")}}}
    (isolated / "clients.json").write_text(json.dumps(cfg))
    assert "install" not in client_settings.public(isolated)["clients"]["claude"]
    with pytest.raises(ClientError, match="已指定"):
        client_install.install(isolated, "claude")
    monkeypatch.setattr(client_packages.platform, "machine", lambda: "x86_64")
    assert "install" not in client_settings.public(isolated)["clients"]["codex"]
    with pytest.raises(ClientError, match="当前系统"):
        client_install.install(isolated, "codex")
    with pytest.raises(ClientError, match="不支持的客户端"):
        client_install.install(isolated, "../codex")


def test_install_race_and_concurrent_settings_change(isolated, monkeypatch):
    def download(pkg, archive):
        with pytest.raises(ClientError, match="正在安装"):
            client_install.install(isolated, "antigravity")
        archive.write_bytes(payload(pkg))
        (isolated / "clients.json").write_text(
            json.dumps(
                {"clients": {"antigravity": {"executable": str(isolated / "other")}}}
            )
        )

    monkeypatch.setattr(client_install, "_download", download)
    with pytest.raises(ClientError, match="已指定"):
        client_install.install(isolated, "antigravity")
    assert not list(client_settings.managed_directory("antigravity").parent.iterdir())


def test_no_overwrite_of_unrecognized_directory(isolated):
    target = client_settings.managed_directory("codex")
    target.mkdir(parents=True)
    (target / "keep").write_text("old")
    with pytest.raises(ClientError, match="占用"):
        client_install.install(isolated, "codex")
    assert (target / "keep").read_text() == "old"


def test_install_route_is_authenticated_and_only_passes_kind(monkeypatch):
    calls = []

    def install(directory, kind):
        calls.append((directory, kind))
        return {"installed": True}

    monkeypatch.setattr(client_install, "install", install)
    app = create_app(
        "token",
        runtime_factory=lambda directory, ns: SimpleNamespace(
            directory=directory, worker=SimpleNamespace(close=lambda: None)
        ),
    )
    with TestClient(app) as client:
        route = "/v1/test-profile/clients/antigravity/install"
        assert client.post(route).status_code == 401
        assert not calls
        client.headers["Authorization"] = "Bearer token"
        assert client.get(route).status_code == 405
        assert client.post(
            route, json={"url": "https://example.invalid", "path": "elsewhere"}
        ).json() == {"installed": True}
        assert calls == [
            (home_path().resolve() / "profiles/test-profile", "antigravity")
        ]


def test_acp_auth_error_is_localized_without_echoing_upstream_data():
    proc = JsonProcess.__new__(JsonProcess)
    proc.counter = 0
    proc.send = lambda value: None
    proc.pending = {
        1: {
            "error": {
                "code": -32000,
                "message": "Authentication required",
                "data": "secret",
            }
        }
    }
    with pytest.raises(ClientError, match="请先登录") as err:
        proc.request("session/new", {})
    assert "secret" not in str(err.value)
