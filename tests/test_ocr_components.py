import hashlib
import io
import json
import sys
import threading
import time
import zipfile

import pytest

from zotero_research import ocr_components as oc


def package(files=None):
    files = files or {"site-packages/ocr_fixture/__init__.py": b"loaded = True"}
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    raw = stream.getvalue()
    return raw, dict(
        asset="fixture.zip",
        version="0.3.56",
        sha256=hashlib.sha256(raw).hexdigest(),
        size=len(raw),
        unpacked_size=sum(map(len, files.values())),
    )


def test_verified_components_publish_atomically_and_reuse(tmp_path, monkeypatch):
    raw, pkg = package()
    installer = oc.ComponentInstaller(tmp_path, pkg, model_preparer=lambda: None)
    monkeypatch.setattr(oc, "libraries_present", lambda: installer.activate())
    monkeypatch.setattr(installer, "download", lambda path: path.write_bytes(raw))
    installer.prepare()
    try:
        assert installer.status()["state"] == "ready"
        assert (
            installer.destination / "site-packages/ocr_fixture/__init__.py"
        ).exists()
        assert (
            json.loads((installer.destination / "ready.json").read_text())["sha256"]
            == pkg["sha256"]
        )
        monkeypatch.setattr(
            installer,
            "download",
            lambda path: pytest.fail("Redownloaded ready component"),
        )
        installer.prepare()
    finally:
        sys.path.remove(str(installer.destination / "site-packages"))


@pytest.mark.parametrize(
    "malicious",
    ["../escape.py", "site-packages/../../escape.py", "site-packages/C:/escape.py"],
)
def test_reject_archive_traversal(tmp_path, malicious):
    raw, pkg = package({malicious: b"no"})
    installer = oc.ComponentInstaller(tmp_path, pkg)
    installer.root.mkdir()
    archive = installer.root / "fixture.part"
    archive.write_bytes(raw)
    with pytest.raises(ValueError):
        installer.extract(archive)
    assert not installer.destination.exists() and not (tmp_path / "escape.py").exists()


def test_reject_corruption_and_preserve_other_user_files(tmp_path):
    raw, pkg = package()
    installer = oc.ComponentInstaller(tmp_path, pkg)
    installer.root.mkdir()
    untouched = tmp_path / "research.sqlite3"
    untouched.write_bytes(b"user-history")
    archive = installer.root / "fixture.part"
    archive.write_bytes(raw + b"corrupt")
    with pytest.raises(ValueError, match="checksum"):
        installer.extract(archive)
    assert not installer.destination.exists() and not archive.exists()
    assert untouched.read_bytes() == b"user-history"


def test_download_can_resume_and_checks_range(tmp_path, monkeypatch):
    import requests

    raw, pkg = package()
    installer = oc.ComponentInstaller(tmp_path, pkg)
    installer.root.mkdir()
    archive = installer.root / "fixture.part"
    archive.write_bytes(raw[:17])

    class Response:
        status_code = 206
        headers = {"Content-Range": f"bytes 17-{len(raw) - 1}/{len(raw)}"}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def raise_for_status(self):
            pass

        def iter_content(self, n):
            yield raw[17:]

    def get(self, url, **kwargs):
        assert kwargs["headers"] == {"Range": "bytes=17-"}
        assert url.startswith(
            "https://github.com/ZakeryZhu/Agent-for-Research/releases/download/"
        )
        return Response()

    monkeypatch.setattr(requests.Session, "get", get)
    installer.download(archive)
    assert archive.read_bytes() == raw
    archive.write_bytes(raw[:17])
    Response.headers = {"Content-Range": "bytes 0-1/2"}
    with pytest.raises(ValueError, match="range"):
        installer.download(archive)
    assert archive.read_bytes() == raw[:17]


def test_background_download_does_not_block_health_or_chat_setup(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from zotero_research.api import create_app

    raw, pkg = package()
    started, release = threading.Event(), threading.Event()

    def pending(self, path):
        started.set()
        release.wait(5)
        raise OSError("Offline")

    monkeypatch.setattr(oc, "descriptor", lambda: pkg)
    monkeypatch.setattr(oc, "home", lambda: tmp_path)
    monkeypatch.setattr(oc, "libraries_present", lambda: False)
    monkeypatch.setattr(oc.ComponentInstaller, "download", pending)
    monkeypatch.setattr(oc, "_manager", None)
    monkeypatch.setattr(oc, "_failure", False)
    try:
        before = time.monotonic()
        with TestClient(create_app("fixture")) as client:
            assert started.wait(2)
            response = client.get(
                "/v1/health", headers={"Authorization": "Bearer fixture"}
            )
            assert response.status_code == 200 and time.monotonic() - before < 2
            assert oc.status()["state"] == "downloading" and not oc.local_ready()
            assert not list(
                tmp_path.rglob("sources.sqlite3")
            )  # no automatic document authorization
    finally:
        release.set()


def test_invalid_optional_descriptor_never_breaks_chat(tmp_path, monkeypatch):
    monkeypatch.setattr(oc, "_failure", False)
    monkeypatch.setattr(oc, "_manager", None)
    monkeypatch.setattr(
        oc, "descriptor", lambda: (_ for _ in ()).throw(ValueError("broken"))
    )
    assert oc.start_background() is None
    assert oc.status()["state"] == "unavailable" and not oc.local_ready()
