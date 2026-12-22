"""Build a reproducible x86-64 Linux archive with a private CPython and locked wheels."""

import argparse
import gzip
import hashlib
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PYTHON_SHA256 = "482ab7e324d42b0701f9ae88a8a86e9591b84a9a89d69e91d760796474609aad"
PYTHON_URL = (
    "https://github.com/astral-sh/python-build-standalone/releases/download/20261215/"
    "cpython-3.12.16%2B20261215-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"
)


def digest(path):
    with path.open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest()


def build(archive, target, uv):
    if (
        sys.platform != "linux"
        or platform.machine() != "x86_64"
        or sys.version_info[:2] != (3, 12)
    ):
        raise RuntimeError("Build with Python 3.12 on Linux x86-64")
    if digest(archive) != PYTHON_SHA256:
        raise ValueError("Expected CPython archive from " + PYTHON_URL)
    versions = json.loads((ROOT / "versions.json").read_text())
    name = f"Agent-for-Research-{versions['backend']}-Linux-x86_64"
    target.mkdir(parents=True, exist_ok=True)
    out = target / (name + ".tar.gz")
    with tempfile.TemporaryDirectory() as temp:
        parent = Path(temp)
        base = parent / name
        base.mkdir()
        with tarfile.open(archive, "r:gz") as tar:
            for item in tar:
                p = item.name
                if item.isfile() and (
                    p == "python/bin/python3.12"
                    or (
                        p.startswith("python/lib/")
                        and "/site-packages/" not in p
                        and "/pkgconfig/" not in p
                        and "/__pycache__/" not in p
                    )
                ):
                    tar.extract(item, base, filter="data")
        law = ROOT / "backend/requirements-linux-x86_64-lock.txt"
        subprocess.run(
            [
                str(uv),
                "pip",
                "install",
                "--python",
                str(base / "python/bin/python3.12"),
                "--target",
                str(base / "vendor"),
                "--only-binary",
                ":all:",
                "--require-hashes",
                "--no-config",
                "--link-mode",
                "copy",
                "-r",
                str(law),
            ],
            check=True,
        )
        # Generated CLI scripts contain build-machine paths and aren't used.
        scripts = base / "vendor/bin"
        if scripts.is_dir():
            shutil.rmtree(scripts)
        for rel in ("backend/src", "browser-extension"):
            shutil.copytree(
                ROOT / rel,
                base / rel,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"),
            )
        for rel in (
            "scripts/linux_entry.py",
            "LICENSE",
            "versions.json",
            "backend/requirements-linux-x86_64-lock.txt",
        ):
            dest = base / Path(rel).name
            dest.write_bytes((ROOT / rel).read_bytes().replace(b"\r\n", b"\n"))
        for tree in ("backend/src", "browser-extension"):
            for path in (base / tree).rglob("*"):
                if path.is_file() and path.suffix in {
                    ".py",
                    ".js",
                    ".md",
                    ".json",
                    ".txt",
                    ".html",
                    ".css",
                }:
                    path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n"))
        data = {}
        for path in sorted(base.rglob("*")):
            if path.is_symlink():
                raise ValueError("Unexpected link " + str(path))
            if path.is_file():
                key = path.relative_to(base).as_posix()
                if any(c in key for c in "\n\r\\"):
                    raise ValueError("Unsafe name in the manifest")
                data[key] = digest(path)
        manifest = base / "runtime.sha256"
        manifest.write_text("".join(f"{v}  {k}\n" for k, v in data.items()), "utf-8")
        for exe, mode in (("zra-launcher", ""), ("browser-host", "--native-host ")):
            path = base / exe
            path.write_text(
                "#!/bin/sh\nset -eu\numask 077\n"
                'cd -P -- "$(/usr/bin/dirname -- "$0")"\n'
                f"echo '{digest(manifest)}  runtime.sha256' | /usr/bin/sha256sum --check --strict --quiet\n"
                "/usr/bin/sha256sum --check --strict --quiet runtime.sha256\n"
                'exec "$PWD/python/bin/python3.12" -I -B -S "$PWD/linux_entry.py" '
                + mode
                + '"$@"\n',
                "utf-8",
            )
            path.chmod(0o755)
        with (
            out.open("wb") as f,
            gzip.GzipFile(
                filename="", fileobj=f, mode="wb", compresslevel=5, mtime=0
            ) as gz,
        ):
            with tarfile.open(mode="w|", fileobj=gz, format=tarfile.GNU_FORMAT) as tar:
                for path in sorted(base.rglob("*")):
                    if not path.is_file():
                        continue
                    info = tarfile.TarInfo(path.relative_to(parent).as_posix())
                    info.mode = (
                        0o755
                        if path
                        in (
                            base / "zra-launcher",
                            base / "browser-host",
                            base / "python/bin/python3.12",
                        )
                        else 0o644
                    )
                    info.size = path.stat().st_size
                    with path.open("rb") as fp:
                        tar.addfile(info, fp)
        pins = {
            "asset": out.name,
            "size": out.stat().st_size,
            "sha256": digest(out),
            "payload": name,
            "launcher": ["zra-launcher"],
            "launcherHash": digest(base / "zra-launcher"),
            "manifest": [manifest.name],
            "manifestHash": digest(manifest),
        }
        (target / "linux-pins.json").write_text(json.dumps(pins, indent=2) + "\n")
        print(out.name, pins["size"], pins["sha256"], len(data), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--python-archive", required=True, type=Path)
    parser.add_argument("--target", type=Path, default=ROOT / "dist")
    parser.add_argument("--uv", default="uv")
    args = parser.parse_args()
    build(args.python_archive, args.target, args.uv)
