"""Packager tests use fake tiny files and never compile or start an app."""

import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import types
import zipfile

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def module(name):
    spec = importlib.util.spec_from_file_location(
        "test_release_" + name, SCRIPTS / (name + ".py")
    )
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def test_windows_release_verifier_reads_formatted_integrity_pins():
    verifier = module("release_runtime_checks")
    source = (SCRIPTS.parent / "plugin/runtime-installer.js").read_text("utf-8")
    windows = source.split("    win: {", 1)[1].split("\n    }", 1)[0]
    for name in ("sha256", "launcherHash", "manifestHash"):
        value = verifier.string_pin(windows, name)
        assert len(value) == 64
        int(value, 16)
    assert verifier.string_pin("asset: \n  'runtime.zip'", "asset") == "runtime.zip"
    with pytest.raises(ValueError, match="missing or duplicated"):
        verifier.string_pin("asset: 'a', asset: 'b'", "asset")
    with pytest.raises(ValueError, match="missing or duplicated"):
        verifier.string_pin("", "sha256")


def fixture(root):
    files = {
        "versions.json": json.dumps(
            {
                "backend": "0.3.50",
                "zotero_plugin": "0.3.30",
                "browser_extension": "0.2.2",
            }
        ),
        "backend/pyproject.toml": '[project]\nversion="0.3.50"\n',
        "plugin/manifest.json": json.dumps({"version": "0.3.30"}),
        "browser-extension/manifest.json": json.dumps(
            {
                "version": "0.2.2",
                "key": "public-test-key",
                "permissions": ["storage"],
                "custom_release_field": True,
            },
            indent=3,
        ),
        "browser-extension/public-key.txt": "public-test-key\n",
        "backend/src/zotero_research/launcher.py": "# synthetic launcher\n",
        "SOURCE_MANIFEST.json": json.dumps({"old_current_manifest": True}),
        "docs/WINDOWS_HANDOFF_MANIFEST.json": json.dumps(
            {"historical_windows_manifest": True}
        ),
        "README.md": "Public install guide\n",
        "LICENSE": "test license\n",
        ".gitignore": "work/\n",
        ".runtime/pythonw.exe": "fake Python Windows executable",
        ".runtime/python312.dll": "fake Python library",
        ".runtime/Lib/site-packages/torch/__init__.py": "# optional OCR fixture",
        ".runtime/Lib/site-packages/cv2/__init__.py": "# optional OCR fixture",
        ".runtime/Lib/site-packages/docling/__init__.py": "# optional OCR fixture",
        ".runtime/Lib/site-packages/rapidocr/__init__.py": "# optional OCR fixture",
        "assets/branding/agent.ico": "fake icon",
        "scripts/Launcher.cs": "// fake launcher",
        "scripts/BrowserHost.cs": "// fake browser host",
        "ui/strings.json": '{"界面语言":"Interface language"}',
        "ui/runtime.js": "const strings = __ZRA_STRINGS__;",
    }
    for relative, text in files.items():
        p = root / relative
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def test_source_versions_manifest_hashes_and_private_exclusions(tmp_path):
    root = fixture(tmp_path / "source")
    for rel in [
        "work/secret.txt",
        "outputs/private.json",
        ".local/settings.json",
        "dist/old.zip",
        "node_modules/private.js",
        ".ruff_cache/private",
        ".env",
        "profile.sqlite3",
        ".DS_Store",
        "backend/__pycache__/cached.pyc",
    ]:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("not for release")
    (root / ".env.example").write_text("API_KEY=your-key\n")
    external = tmp_path / "private"
    external.write_text("private outside tree")
    try:
        (root / "external-link").symlink_to(external)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
    packer = module("package_macos_source")
    output = tmp_path / "source.zip"
    result = packer.package_source(output, root)
    prefix = "Agent-for-Research-0.3.50/"
    with zipfile.ZipFile(output) as z:
        names = z.namelist()
        assert all(n.startswith(prefix) for n in names)
        manifest = json.loads(z.read(prefix + "SOURCE_MANIFEST.json"))
        assert manifest["versions"] == json.loads((root / "versions.json").read_text())
        for rel, record in manifest["files"].items():
            data = z.read(prefix + rel)
            assert len(data) == record["bytes"]
            assert hashlib.sha256(data).hexdigest() == record["sha256"]
        assert json.loads(z.read(prefix + "docs/WINDOWS_HANDOFF_MANIFEST.json")) == {
            "historical_windows_manifest": True
        }
        assert prefix + ".env.example" in names
        assert not any(
            "private" in n
            or ".runtime/" in n
            or "work/" in n
            or "dist/" in n
            or "__pycache__" in n
            or "sqlite3" in n
            for n in names
        )
        assert (
            prefix + "outputs/private.json" not in names
            and prefix + ".local/settings.json" not in names
        )
        assert prefix + ".env" not in names and prefix + "external-link" not in names
        assert (
            z.read(prefix + "SOURCE_MANIFEST.json")
            == (root / "SOURCE_MANIFEST.json").read_bytes()
        )
    assert result["sha256"] == hashlib.sha256(output.read_bytes()).hexdigest()


def test_source_rejects_component_version_mismatch(tmp_path):
    root = fixture(tmp_path / "source")
    (root / "browser-extension/manifest.json").write_text('{"version":"0.2.1"}')
    with pytest.raises(ValueError, match="does not match"):
        module("package_macos_source").package_source(tmp_path / "bad.zip", root)
    assert not (tmp_path / "bad.zip").exists()


def test_source_output_inside_root_does_not_reinclude_old_archive(tmp_path):
    root = fixture(tmp_path / "source")
    out = root / "archive.zip"
    out.write_text("old zip")
    module("package_macos_source").package_source(out, root)
    with zipfile.ZipFile(out) as z:
        assert not any(n.endswith("/archive.zip") for n in z.namelist())


def test_browser_compile_preserves_exact_manifest(tmp_path, monkeypatch):
    root = fixture(tmp_path / "source")
    builder = module("build_browser")
    builder.ROOT = root
    calls = []
    before = (root / "browser-extension/manifest.json").read_bytes()

    def compile(args, check):
        calls.append(args)
        Path(next(a[5:] for a in args if a.startswith("/out:"))).write_bytes(
            b"fake exe"
        )

    monkeypatch.setattr(builder.subprocess, "run", compile)
    target = builder.build(root / "custom-stage")
    assert target.is_file() and len(calls) == 1
    assert (root / "browser-extension/manifest.json").read_bytes() == before


@pytest.mark.parametrize("field,value", [("key", "wrong-key"), ("version", "0.2.1")])
def test_browser_mismatch_fails_before_compiler(tmp_path, monkeypatch, field, value):
    root = fixture(tmp_path / "source")
    builder = module("build_browser")
    builder.ROOT = root
    p = root / "browser-extension/manifest.json"
    data = json.loads(p.read_text())
    data[field] = value
    p.write_text(json.dumps(data))
    monkeypatch.setattr(
        builder.subprocess, "run", lambda *a, **k: pytest.fail("compiler must not run")
    )
    with pytest.raises(ValueError, match="mismatch"):
        builder.build()


def test_windows_uses_backend_archive_version_and_creates_work(tmp_path, monkeypatch):
    root = fixture(tmp_path / "source")
    builder = module("build")
    builder.ROOT = root

    def compile(args, check):
        out = Path(next(a[5:] for a in args if a.startswith("/out:")))
        assert out.parent.is_dir()
        out.write_bytes(b"fake Windows executable")

    monkeypatch.setattr(builder.subprocess, "run", compile)

    def browser(stage):
        (stage / "BrowserHost.exe").write_bytes(b"fake browser executable")

    monkeypatch.setitem(
        sys.modules, "build_browser", types.SimpleNamespace(build=browser)
    )
    monkeypatch.setitem(
        sys.modules, "package_macos_source", module("package_macos_source")
    )
    builder.package()
    archive_path = root / "dist/Agent-for-Research-0.3.50-Windows-x64.zip"
    assert archive_path.is_file()
    assert not (root / "dist/Agent-for-Research-0.3.30-Windows-x64.zip").exists()
    with zipfile.ZipFile(archive_path) as archive:
        names = archive.namelist()
        assert not any("/site-packages/torch/" in name for name in names)
        descriptor = json.loads(
            archive.read("Agent-for-Research-0.3.50-Windows-x64/ocr-component.json")
        )
    ocr = root / "dist" / descriptor["asset"]
    assert ocr.stat().st_size == descriptor["size"]
    assert hashlib.sha256(ocr.read_bytes()).hexdigest() == descriptor["sha256"]
    with zipfile.ZipFile(ocr) as archive:
        assert "site-packages/torch/__init__.py" in archive.namelist()
    assert (root / "dist/zotero-research-agent-0.3.30.xpi").is_file()
    with zipfile.ZipFile(root / "dist/zotero-research-agent-0.3.30.xpi") as archive:
        assert b"Interface language" in archive.read("i18n.js")
    assert (root / "dist/Agent-for-Research-0.3.50-source.zip").is_file()


def test_plugin_only_does_not_need_runtime_or_compiler(tmp_path, monkeypatch):
    root = fixture(tmp_path / "source")
    builder = module("build")
    builder.ROOT = root
    monkeypatch.setattr(
        builder.subprocess, "run", lambda *a, **k: pytest.fail("compiler must not run")
    )
    builder.package(plugin_only=True)
    assert (root / "dist/zotero-research-agent-0.3.30.xpi").is_file()
    assert not (root / "work").exists()
