"""Record the installed independent runtime without credentials or machine paths."""

import importlib.metadata as md
import argparse
import json
import platform
import shutil
import sysconfig
from pathlib import Path

root = Path(__file__).resolve().parents[1]
p = argparse.ArgumentParser()
p.add_argument(
    "--platform",
    choices=["windows", "macos-arm64"],
    default="macos-arm64" if platform.system() == "Darwin" else "windows",
)
target_platform = p.parse_args().platform
inventory = (
    "THIRD_PARTY_MACOS.json" if target_platform == "macos-arm64" else "THIRD_PARTY.json"
)
records = []
for dist in sorted(md.distributions(), key=lambda d: d.metadata["Name"].lower()):
    name, version = dist.metadata["Name"], dist.version
    if name == "zotero-research-agent":
        continue
    licenses = []
    for entry in dist.files or []:
        if ".dist-info/" in str(entry) and (
            "license" in entry.name.lower() or "notice" in entry.name.lower()
        ):
            src = Path(dist.locate_file(entry))
            if src.is_file():
                relative = (
                    Path(
                        "licenses-macos"
                        if target_platform == "macos-arm64"
                        else "licenses"
                    )
                    / (name + "-" + version)
                    / Path(*entry.parts[1:])
                )
                target = root / "docs" / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, target)
                licenses.append(relative.as_posix())
    records.append(
        {
            "name": name,
            "version": version,
            "license": dist.metadata.get("License-Expression")
            or (dist.metadata.get("License") or "")[:180],
            "license_files": licenses,
        }
    )
(root / "docs" / inventory).write_text(
    json.dumps(records, ensure_ascii=False, indent=2), "utf-8"
)
header = (
    "# macOS arm64, Python " + platform.python_version() + "; Apple Silicon runtime.\n"
    if target_platform == "macos-arm64"
    else "# Windows x64, Python 3.12.10; CPU torch uses the official PyTorch CPU wheel index.\n"
)
(root / "backend" / ("requirements-" + target_platform + "-lock.txt")).write_text(
    header + "\n".join(r["name"] + "==" + r["version"] for r in records) + "\n", "utf-8"
)
python_license = (
    Path(sysconfig.get_path("stdlib")) / "LICENSE.txt"
    if target_platform == "macos-arm64"
    else root / ".runtime/LICENSE.txt"
)
if python_license.exists():
    target = (
        root
        / "docs"
        / ("licenses-macos" if target_platform == "macos-arm64" else "licenses")
        / "Python.txt"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(python_license, target)
print(
    json.dumps(
        {
            "dependencies": len(records),
            "license_files": sum(len(r["license_files"]) for r in records),
            "python_license": python_license.exists(),
        }
    )
)
