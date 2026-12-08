"""Export shared source and public fixtures, without runtimes or user data."""

import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED = {
    "work",
    "outputs",
    ".local",
    "dist",
    "build",
    ".venv",
    ".runtime",
    ".git",
    "__pycache__",
    ".pytest_cache",
    "node_modules",
    ".ruff_cache",
    ".import_linter_cache",
}


def release_versions(root):
    versions = json.loads((root / "versions.json").read_text("utf-8"))
    actual = {
        "backend": tomllib.loads((root / "backend/pyproject.toml").read_text("utf-8"))[
            "project"
        ]["version"],
        "zotero_plugin": json.loads((root / "plugin/manifest.json").read_text("utf-8"))[
            "version"
        ],
        "browser_extension": json.loads(
            (root / "browser-extension/manifest.json").read_text("utf-8")
        )["version"],
    }
    if versions != actual:
        raise ValueError("versions.json does not match component manifests")
    return actual


def package_source(output, root=ROOT):
    root, output = Path(root).resolve(), Path(output).resolve()
    versions = release_versions(root)
    files = {}
    for directory, subdirectories, names in os.walk(root):
        subdirectories[:] = sorted(
            name
            for name in subdirectories
            if name not in EXCLUDED
            and not name.endswith(".egg-info")
            and not (Path(directory) / name).is_symlink()
        )
        for name in sorted(names):
            path = Path(directory) / name
            relative = path.relative_to(root).as_posix()
            if (
                path.is_symlink()
                or path.resolve() == output
                or name == ".DS_Store"
                or path.suffix in {".pyc", ".pyo", ".log"}
                or ".sqlite" in name
                or (name.startswith(".env") and name != ".env.example")
                or relative == "SOURCE_MANIFEST.json"
            ):
                continue
            files[relative] = path.read_bytes()
    # A historical handoff, if already present in docs, is left untouched. The
    # current source manifest must never be relabelled as a Windows baseline.
    manifest = {
        "date": datetime.date.today().isoformat(),
        "purpose": "Shared Windows and Apple Silicon Mac source " + versions["backend"],
        "versions": versions,
        "files": {
            name: {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            for name, data in sorted(files.items())
        },
    }
    manifest_bytes = (
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    ).encode()
    files["SOURCE_MANIFEST.json"] = manifest_bytes
    prefix = "Agent-for-Research-" + versions["backend"] + "/"
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(files.items()):
            archive.writestr(prefix + name, data)
    with zipfile.ZipFile(output) as archive:
        if archive.testzip() is not None:
            raise ValueError("Source ZIP integrity verification failed")
        for name, record in manifest["files"].items():
            data = archive.read(prefix + name)
            assert (
                len(data) == record["bytes"]
                and hashlib.sha256(data).hexdigest() == record["sha256"]
            )
    # Keep the unpackaged release tree and archive on the same source manifest.
    (root / "SOURCE_MANIFEST.json").write_bytes(manifest_bytes)
    return {
        "file": str(output),
        "files": len(files),
        "bytes": output.stat().st_size,
        "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
        "versions": versions,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    print(json.dumps(package_source(parser.parse_args().output), ensure_ascii=False))
