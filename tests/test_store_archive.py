"""Keep the published browser build unchanged during a desktop-only release."""

import hashlib
from pathlib import Path
import zipfile

import pytest


def test_archive_and_sources_must_match(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import assemble_release as release

    browser = tmp_path / "browser-extension"
    browser.mkdir()
    source = browser / "manifest.json"
    source.write_bytes(b"{}")
    archive = tmp_path / "example.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.write(source, "manifest.json")
    with pytest.raises(ValueError, match="Unexpected browser"):
        release.verify_store_archive(tmp_path, archive)
    monkeypatch.setattr(
        release,
        "STORE_ARCHIVE_SHA256",
        hashlib.sha256(archive.read_bytes()).hexdigest(),
    )
    release.verify_store_archive(tmp_path, archive)
    source.write_bytes(b"changed")
    with pytest.raises(ValueError, match="Browser sources differ"):
        release.verify_store_archive(tmp_path, archive)
