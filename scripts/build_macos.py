"""Build a self-contained arm64 .app from the verified local Python environment."""

import argparse
import hashlib
import json
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import sys
import sysconfig
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def ignored(directory, names):
    return [
        n
        for n in names
        if n in {"__pycache__", ".pytest_cache", "site-packages"}
        or n.endswith((".pyc", ".pyo"))
        or n.startswith("__editable__")
        or n == "direct_url.json"
    ]


def build(target):
    if sys.platform != "darwin" or platform.machine() != "arm64":
        raise RuntimeError(
            "Build on Apple Silicon using the tested Python 3.12 environment"
        )
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from build_i18n import build as build_i18n

    build_i18n(root=ROOT)
    target = Path(target).resolve()
    if target.exists():
        raise FileExistsError("Choose a new build directory: " + str(target))
    contents = target / "Contents"
    resources = contents / "Resources"
    macos = contents / "MacOS"
    resources.mkdir(parents=True)
    macos.mkdir()
    runtime = resources / "runtime"
    shutil.copytree(sys.base_prefix, runtime, symlinks=True, ignore=ignored)
    # Some standalone Python distributions retain absolute build-time links.
    for relative, link_target in [
        ("lib/pkgconfig/python3.pc", "python-3.12.pc"),
        ("lib/pkgconfig/python3-embed.pc", "python-3.12-embed.pc"),
        ("share/man/man1/python3.1", "python3.12.1"),
    ]:
        path = runtime / relative
        if path.is_symlink():
            path.unlink()
            path.symlink_to(link_target)
    site = runtime / "lib/python3.12/site-packages"
    from ocr_bundle import build as build_ocr, optional

    version = tomllib.loads((ROOT / "backend/pyproject.toml").read_text())["project"][
        "version"
    ]
    descriptor = build_ocr(
        sysconfig.get_path("purelib"), ROOT / "dist", version, "macOS-arm64"
    )

    def base_libraries(directory, names):
        return list(
            set(ignored(directory, names))
            | {n for n in names if optional(Path(directory) / n)}
        )

    shutil.copytree(
        sysconfig.get_path("purelib"), site, symlinks=True, ignore=base_libraries
    )
    (resources / "ocr-component.json").write_text(
        json.dumps(descriptor, indent=2), "utf8"
    )
    for name in ("backend/src", "browser-extension", "plugin"):
        shutil.copytree(ROOT / name, resources / name, ignore=ignored)
    shutil.copy2(
        ROOT / "assets/branding/agent.icns", resources / "AgentForResearch.icns"
    )
    shutil.copy2(ROOT / "scripts/mac_entry.py", resources / "mac_entry.py")
    shutil.copy2(
        ROOT / "scripts/mac_desktop_acceptance.py",
        resources / "mac_desktop_acceptance.py",
    )
    shutil.copytree(ROOT / "tests/mac_fixtures", resources / "acceptance-fixtures")
    with zipfile.ZipFile(
        resources / "acceptance-source.zip", "w", zipfile.ZIP_DEFLATED
    ) as archive:
        for folder in ("scripts", "plugin", "ui"):
            for path in (ROOT / folder).rglob("*"):
                if path.is_file() and "__pycache__" not in path.parts:
                    archive.write(path, path.relative_to(ROOT))
        archive.write(ROOT / "versions.json", "versions.json")
    for name in ("LICENSE", "versions.json"):
        shutil.copy2(ROOT / name, resources / name)
    if (ROOT / "docs").exists():
        shutil.copytree(ROOT / "docs", resources / "docs")
    launcher = """#!/bin/sh
set -eu
umask 077
ZRA_RESOURCES=$(CDPATH= cd -- "$(dirname -- "$0")/../Resources" && pwd)
unset PYTHONHOME PYTHONPATH
exec "$ZRA_RESOURCES/runtime/bin/python3.12" -I "$ZRA_RESOURCES/mac_entry.py" "$@"
"""
    native = """#!/bin/sh
set -eu
umask 077
ZRA_RESOURCES=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
unset PYTHONHOME PYTHONPATH
exec "$ZRA_RESOURCES/runtime/bin/python3.12" -I "$ZRA_RESOURCES/mac_entry.py" --native-host "$@"
"""
    for path, text in (
        (macos / "zra-launcher", launcher),
        (resources / "browser-host", native),
    ):
        path.write_text(text, "utf-8")
        path.chmod(0o755)
    version = tomllib.loads((ROOT / "backend/pyproject.toml").read_text())["project"][
        "version"
    ]
    with (contents / "Info.plist").open("wb") as stream:
        plistlib.dump(
            {
                "CFBundleName": "Agent for Research",
                "CFBundleDisplayName": "Agent for Research",
                "CFBundleIdentifier": "org.zoteroresearchagent.mac",
                "CFBundleExecutable": "zra-launcher",
                "CFBundlePackageType": "APPL",
                "CFBundleShortVersionString": version,
                "CFBundleVersion": version,
                "CFBundleIconFile": "AgentForResearch.icns",
                "LSMinimumSystemVersion": "15.0",
                "LSUIElement": True,
                "LSArchitecturePriority": ["arm64"],
            },
            stream,
        )
    files = [
        macos / "zra-launcher",
        resources / "browser-host",
        resources / "mac_entry.py",
        resources / "mac_desktop_acceptance.py",
        resources / "acceptance-source.zip",
        resources / "AgentForResearch.icns",
        resources / "ocr-component.json",
        runtime / "bin/python3.12",
    ]
    files += [
        p
        for base in ("backend/src", "browser-extension")
        for p in (resources / base).rglob("*")
        if p.is_file()
    ]
    (resources / "runtime-manifest.json").write_text(
        json.dumps({str(p.relative_to(contents)): digest(p) for p in files}, indent=2),
        "utf-8",
    )
    subprocess.run(
        [
            str(runtime / "bin/python3.12"),
            "-I",
            "-c",
            'import platform,chromadb,pypdfium2,keyring; assert platform.machine()=="arm64"; print("arm64 base bundle imports passed")',
        ],
        check=True,
        cwd=resources,
    )
    print(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output", default=str(ROOT / "work/mac-build/Agent for Research.app")
    )
    build(parser.parse_args().output)
