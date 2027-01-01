"""Rebuild a verified platform runtime on its native OS, then test its final ZIP.

The pinned base provides the existing Python/native libraries. Only shared
application files and explicitly pinned crypto/MCP dependencies change.
No user installation, configuration, documents or credentials are read.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from urllib.request import urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[1]
BASE_VERSION = "0.3.59"
BASE = {
    "win": {
        "label": "Windows-x64",
        "archive": "8ea6c1e3c38fa54fb502abd9f6a6930cbc84205bd63ad6877fdfd8d7ca86dec7",
        "ocr": "db410792358a28e74669567764d1399520a9f77272481f0ce7e84f7774b02450",
    },
    "mac": {
        "label": "macOS-arm64",
        "archive": "3a1eb335a9e8e7d7fb2663ff662e5f0ac5463e933659a848e2846a2f44a97d09",
        "ocr": "acb5f1e8946b4825b94a095f35ecaa3f3c6d9bae1bfa3c481eaf52f2eb02d555",
    },
}
CRYPTO = ("cryptography==51.0.1", "cffi==2.1.1", "pycparser==3.12")
# The remaining SDK dependencies already exist in both verified base archives.
# Keep these additions explicit: resolving the whole environment again could
# replace its native libraries or split the matching OpenTelemetry packages.
MCP = (
    "mcp==2.3.0",
    "mcp-types==2.3.0",
    "PyJWT==2.15.1",
    "python-multipart==0.0.34",
    "sse-starlette==3.7.1",
)


def digest(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def download(name, expected):
    cache = ROOT / "work/release-base"
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / name
    if target.exists() and digest(target) == expected:
        return target
    url = (
        "https://github.com/ZakeryZhu/Agent-for-Research/releases/download/v"
        + BASE_VERSION
        + "/"
        + name
    )
    temporary = target.with_suffix(".partial")
    for attempt in range(3):
        try:
            with urlopen(url, timeout=60) as response, temporary.open("wb") as stream:
                shutil.copyfileobj(response, stream)
            if digest(temporary) != expected:
                raise ValueError("Base archive SHA-256 mismatch: " + name)
            temporary.replace(target)
            return target
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2)


def copy_tree(source, target):
    for p in source.rglob("*"):
        if not p.is_file() or "__pycache__" in p.parts or p.suffix in (".pyc", ".pyo"):
            continue
        destination = target / p.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, destination)


def update_pin(which, pin):
    from assemble_release import replace_platform_pin

    path = ROOT / "plugin/runtime-installer.js"
    text = path.read_text("utf8")
    path.write_text(replace_platform_pin(text, which, pin), encoding="utf8")


def check_runtime(python, resources):
    code = """import sys,io,platform
sys.path.insert(0,sys.argv[1])
import cryptography,cffi,pypdf,chromadb,pypdfium2,keyring
from zotero_research import VERSION
from zotero_research.mcp_server import create_server
from zotero_research.tool_client import ToolClient
from zotero_research.client_adapters import RUNNERS
from zotero_research import codex_host, codex_desktop
from websocket import create_connection
import zstandard, yaml, defusedxml.ElementTree
from importlib.metadata import version
from pathlib import Path
from pypdf import PdfWriter,PdfReader
assert version('mcp') == version('mcp-types') == '2.3.0'
assert callable(create_connection) and callable(codex_host.connect)
if sys.platform == 'win32':
    try:
        from distlib import scripts
    except ImportError:
        from pip._vendor.distlib import scripts
    launcher = 't64-arm.exe' if platform.machine().lower() == 'arm64' else 't64.exe'
    assert Path(scripts.__file__).with_name(launcher).is_file(), launcher
create_server(ToolClient(root=Path(sys.argv[1])))
assert set(RUNNERS) == {'codex', 'claude', 'antigravity','deepseek','workbuddy'}
w=PdfWriter();w.add_blank_page(120,180);w.encrypt('',algorithm='AES-256')
b=io.BytesIO();w.write(b);r=PdfReader(b);out=PdfWriter();out.add_page(r.pages[0]);out.write(io.BytesIO())
assert VERSION==sys.argv[2]
print('Packaged crypto roundtrip:',VERSION,platform.machine(),cryptography.__version__)
print('Packaged MCP server:',version('mcp'))
"""
    subprocess.run(
        [
            str(python),
            "-I",
            "-X",
            "utf8",
            "-c",
            code,
            str(resources / "backend/src"),
            json.loads((ROOT / "versions.json").read_text("utf8"))["backend"],
        ],
        check=True,
        timeout=90,
    )


def build(which):
    assert (which == "win" and sys.platform == "win32") or (
        which == "mac" and sys.platform == "darwin" and platform.machine() == "arm64"
    )
    from build_i18n import build as i18n

    i18n()
    versions = json.loads((ROOT / "versions.json").read_text("utf8"))
    version = versions["backend"]
    base = BASE[which]
    work = ROOT / "work" / ("release-" + which)
    work.mkdir(parents=True, exist_ok=True)
    destination = work / "extracted"
    if destination.exists():
        raise FileExistsError("Choose a fresh CI workspace for the release build")
    destination.mkdir()
    archive = download(
        f"Agent-for-Research-{BASE_VERSION}-{base['label']}.zip", base["archive"]
    )
    if which == "mac":
        subprocess.run(
            ["/usr/bin/ditto", "-xk", str(archive), str(destination)], check=True
        )
    else:
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(destination)
    if which == "win":
        old = destination / f"Agent-for-Research-{BASE_VERSION}-Windows-x64"
        package = destination / f"Agent-for-Research-{version}-Windows-x64"
        old.rename(package)
        resources = contents = package
        python = package / ".runtime/python.exe"
        site = package / ".runtime/Lib/site-packages"
        launcher = package / "启动科研助手.exe"
        manifest = package / "runtime-manifest.json"
    else:
        package = destination / "Agent for Research.app"
        contents = package / "Contents"
        resources = contents / "Resources"
        python = resources / "runtime/bin/python3.12"
        site = resources / "runtime/lib/python3.12/site-packages"
        launcher = contents / "MacOS/zra-launcher"
        manifest = resources / "runtime-manifest.json"
        info = contents / "Info.plist"
        value = plistlib.loads(info.read_bytes())
        value.update(CFBundleShortVersionString=version, CFBundleVersion=version)
        info.write_bytes(plistlib.dumps(value))
    # Replace only these packages inside the disposable extracted runtime.
    for p in list(site.iterdir()):
        if p.name in ("cryptography", "cffi", "pycparser") or p.name.startswith(
            ("distlib-", "cryptography-", "cffi-", "pycparser-", "_cffi_backend.")
        ):
            assert p.resolve().is_relative_to(destination.resolve())
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p)
            else:
                p.unlink()
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--only-binary=:all:",
            "--no-deps",
            "--target",
            str(site),
            *CRYPTO,
            *MCP,
            *(["distlib==0.4.0"] if which == "win" else []),
        ],
        check=True,
    )
    for folder in ("backend/src", "browser-extension", "docs"):
        copy_tree(ROOT / folder, resources / folder)
    for name in ("versions.json", "LICENSE", "README.md"):
        shutil.copy2(ROOT / name, resources / name)
    if which == "mac":
        copy_tree(ROOT / "plugin", resources / "plugin")
        for name in ("mac_entry.py", "mac_desktop_acceptance.py"):
            shutil.copy2(ROOT / "scripts" / name, resources / name)
        with zipfile.ZipFile(
            resources / "acceptance-source.zip", "w", zipfile.ZIP_DEFLATED
        ) as z:
            for folder in ("scripts", "plugin", "ui"):
                for p in (ROOT / folder).rglob("*"):
                    if p.is_file() and "__pycache__" not in p.parts:
                        z.write(p, p.relative_to(ROOT))
            z.write(ROOT / "versions.json", "versions.json")
    out = ROOT / "dist"
    out.mkdir(exist_ok=True)
    old_ocr = download(
        f"Agent-for-Research-OCR-{BASE_VERSION}-{base['label']}.zip", base["ocr"]
    )
    ocr = out / f"Agent-for-Research-OCR-{version}-{base['label']}.zip"
    shutil.copy2(old_ocr, ocr)
    descriptor = json.loads((resources / "ocr-component.json").read_text("utf8"))
    assert (
        descriptor["sha256"] == base["ocr"] and descriptor["size"] == ocr.stat().st_size
    )
    descriptor.update(version=version, asset=ocr.name)
    (resources / "ocr-component.json").write_text(
        json.dumps(descriptor, indent=2), encoding="utf8"
    )
    records = json.loads(manifest.read_text("utf8"))
    for name in list(records):
        p = contents / name
        if not p.exists():
            raise FileNotFoundError("Base manifest file missing: " + name)
        records[name] = digest(p)
    paths = [
        p
        for folder in ("backend/src", "browser-extension")
        for p in (resources / folder).rglob("*")
        if p.is_file()
    ]
    paths += [resources / "versions.json", resources / "ocr-component.json"]
    if which == "mac":
        paths.append(contents / "Info.plist")
    for p in site.iterdir():
        if p.name in (
            "distlib",
            "cryptography",
            "cffi",
            "pycparser",
        ) or p.name.startswith(
            ("distlib-", "cryptography-", "cffi-", "pycparser-", "_cffi_backend.")
        ):
            paths.extend(
                [p] if p.is_file() else [f for f in p.rglob("*") if f.is_file()]
            )
    for p in paths:
        if "__pycache__" not in p.parts and p.suffix not in (".pyc", ".pyo"):
            records[p.relative_to(contents).as_posix()] = digest(p)
    manifest.write_text(json.dumps(records, indent=2), encoding="utf8")
    check_runtime(python, resources)
    asset = out / f"Agent-for-Research-{version}-{base['label']}.zip"
    if which == "mac":
        subprocess.run(
            [
                "/usr/bin/ditto",
                "-c",
                "-k",
                "--sequesterRsrc",
                "--keepParent",
                str(package),
                str(asset),
            ],
            check=True,
        )
    else:
        with zipfile.ZipFile(asset, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for p in sorted(package.rglob("*")):
                if (
                    p.is_file()
                    and "__pycache__" not in p.parts
                    and p.suffix not in (".pyc", ".pyo")
                ):
                    z.write(p, Path(package.name) / p.relative_to(package))
    pin = {
        "asset": asset.name,
        "size": asset.stat().st_size,
        "sha256": digest(asset),
        "payload": package.name,
        "launcherHash": digest(launcher),
        "manifestHash": digest(manifest),
    }
    update_pin(which, pin)
    commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    (out / f"pins-{which}.json").write_text(
        json.dumps(
            {"platform": which, "commit": commit, "runtime": pin, "ocr": descriptor},
            indent=2,
        ),
        encoding="utf8",
    )
    (work / "locations.json").write_text(
        json.dumps(
            {
                "python": str(python),
                "resources": str(resources),
                "package": str(package),
            }
        ),
        encoding="utf8",
    )
    print(json.dumps(pin), flush=True)
    return asset


def test_packaged(which):
    work = ROOT / "work" / ("release-" + which)
    locations = json.loads((work / "locations.json").read_text("utf8"))
    python = Path(locations["python"])
    resources = Path(locations["resources"])
    descriptor = json.loads((resources / "ocr-component.json").read_text("utf8"))
    ocr_site = work / "optional-ocr/site-packages"
    if not ocr_site.exists():
        with zipfile.ZipFile(ROOT / "dist" / descriptor["asset"]) as z:
            z.extractall(ocr_site.parent)
    env = {
        **os.environ,
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        "PYTHONPATH": os.pathsep.join((str(resources / "backend/src"), str(ocr_site))),
        "ANONYMIZED_TELEMETRY": "False",
    }
    code = """import sys
sys.path[:0]=sys.argv[1:5]
import torch,cv2,rapidocr,docling
print('Optional OCR imports:',torch.__version__,cv2.__version__,flush=True)
import pytest
raise SystemExit(pytest.main(sys.argv[5:]))
"""
    tests = [
        "tests/test_mineru_partial_tables.py",
        "tests/test_native_first_processing.py",
        "tests/test_staged_index.py",
        "tests/test_index_upgrade.py",
        "tests/test_partial_pdf_text.py",
        "tests/test_ocr_components.py",
        "tests/test_release_packaging.py",
        "tests/test_macos_platform.py",
        "tests/test_runtime_upgrade.py",
        "tests/test_launcher_upgrade.py",
        "tests/test_update_manifest.py",
        "tests/test_mcp_cli.py",
        "tests/test_research_tools.py",
        "tests/test_client_process.py",
        "tests/test_client_adapters.py",
        "tests/test_client_interaction.py",
        "tests/test_client_permissions.py",
        "tests/test_client_actions.py",
        "tests/test_client_workspace.py",
        "tests/test_client_install.py",
    ]
    subprocess.run(
        [
            str(python),
            "-I",
            "-X",
            "utf8",
            "-c",
            code,
            str(resources / "backend/src"),
            str(ROOT / "tests"),
            str(ROOT / "tests/core"),
            str(ocr_site),
            *tests,
            "-q",
            "--tb=short",
            "--maxfail=3",
            "--basetemp=" + str(work / ("pytest-" + uuid.uuid4().hex)),
            "--junitxml=" + str(work / "pytest.xml"),
        ],
        cwd=ROOT,
        env=env,
        check=True,
        timeout=600,
    )
    for script in ("scripts/i18n_checks.cjs", "scripts/managed_runtime_checks.cjs"):
        subprocess.run(["node", script], cwd=ROOT, env=env, check=True, timeout=120)
    pin = json.loads((ROOT / "dist" / f"pins-{which}.json").read_text("utf8"))[
        "runtime"
    ]
    archive = ROOT / "dist" / pin["asset"]
    if which == "win":
        subprocess.run(
            [
                sys.executable,
                "scripts/release_runtime_checks.py",
                "--archive",
                str(archive),
            ],
            cwd=ROOT,
            env=env,
            check=True,
            timeout=600,
        )
    else:
        with tempfile.TemporaryDirectory(prefix="zra-final-") as name:
            target = Path(name) / "用户's Agent for Research"
            target.mkdir()
            subprocess.run(
                ["/usr/bin/ditto", "-xk", str(archive), str(target)], check=True
            )
            app = target / pin["payload"]
            contents = app / "Contents"
            r = contents / "Resources"
            assert digest(r / "runtime-manifest.json") == pin["manifestHash"]
            assert digest(contents / "MacOS/zra-launcher") == pin["launcherHash"]
            for relative, h in json.loads(
                (r / "runtime-manifest.json").read_text("utf8")
            ).items():
                p = (contents / relative).resolve()
                assert p.is_relative_to(contents.resolve()) and digest(p) == h, relative
            tracked = (
                subprocess.check_output(
                    ["git", "ls-files", "-z", "--", "backend/src", "browser-extension"],
                    cwd=ROOT,
                )
                .decode()
                .split("\0")
            )
            for relative in filter(None, tracked):
                assert (ROOT / relative).read_bytes().replace(b"\r\n", b"\n") == (
                    r / relative
                ).read_bytes().replace(b"\r\n", b"\n"), relative
            assert json.loads((r / "versions.json").read_text("utf8")) == json.loads(
                (ROOT / "versions.json").read_text("utf8")
            )
            assert (
                plistlib.loads((contents / "Info.plist").read_bytes())[
                    "CFBundleShortVersionString"
                ]
                == json.loads((ROOT / "versions.json").read_text("utf8"))["backend"]
            )
            check_runtime(r / "runtime/bin/python3.12", r)
            subprocess.run(
                [
                    sys.executable,
                    "scripts/mac_portable_smoke.py",
                    "--app",
                    str(app),
                    "--directory",
                    str(work / "portable-smoke"),
                ],
                cwd=ROOT,
                env=env,
                check=True,
                timeout=600,
            )
        (work / "archive-validation.json").write_text(
            json.dumps(
                {
                    "passed": True,
                    "manifest": True,
                    "source_matches": True,
                    "platform": "arm64",
                    "version_checked": True,
                    "crypto_roundtrip": True,
                }
            ),
            encoding="utf8",
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--platform", choices=["win", "mac"], required=True)
    parser.add_argument("--test-only", action="store_true")
    args = parser.parse_args()
    if not args.test_only:
        build(args.platform)
    test_packaged(args.platform)
