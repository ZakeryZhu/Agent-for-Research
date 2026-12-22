"""Assemble one release after verifying all native archives."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "ZakeryZhu/Agent-for-Research"
ADDON_ID = "research-agent@zra.local"
UPDATE_URL = f"https://github.com/{REPOSITORY}/releases/latest/download/updates.json"


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def versions(root):
    from package_macos_source import release_versions

    value = release_versions(root)
    if any(
        not re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", v)
        for v in value.values()
    ):
        raise ValueError("Release versions must be stable three-part versions")
    source = (root / "backend/src/zotero_research/__init__.py").read_text("utf8")
    if not re.search(r'VERSION\s*=\s*"' + re.escape(value["backend"]) + '"', source):
        raise ValueError("Backend import version differs from package version")
    return value


def update_manifest(xpi, version):
    if xpi.name != f"zotero-research-agent-{version['zotero_plugin']}.xpi":
        raise ValueError("XPI filename differs from release")
    with zipfile.ZipFile(xpi) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
        installer = bundle.read("runtime-installer.js").decode("utf8")
    addon = manifest["applications"]["zotero"]
    if (
        manifest["version"] != version["zotero_plugin"]
        or addon["id"] != ADDON_ID
        or addon["update_url"] != UPDATE_URL
    ):
        raise ValueError("XPI identity, version or update URL differs from release")
    if not re.search(r"  version: '" + re.escape(version["backend"]) + "'", installer):
        raise ValueError("XPI runtime version differs from release")
    compatibility = {
        key: addon[key] for key in ("strict_min_version", "strict_max_version")
    }
    if not all(isinstance(v, str) and v for v in compatibility.values()):
        raise ValueError("Missing Zotero compatibility bounds")
    return {
        "addons": {
            ADDON_ID: {
                "updates": [
                    {
                        "version": manifest["version"],
                        "update_link": f"https://github.com/{REPOSITORY}/releases/download/v{version['backend']}/{xpi.name}",
                        "update_hash": "sha256:" + digest(xpi),
                        "applications": {"zotero": compatibility},
                    }
                ]
            }
        }
    }


def verified_pins(out, version, commit):
    pins = {}
    for platform, label in [("win", "Windows-x64"), ("mac", "macOS-arm64")]:
        record = json.loads((out / f"pins-{platform}.json").read_text("utf8"))
        if record.get("commit") != commit or record["platform"] != platform:
            raise ValueError("Platform packages were built from different commits")
        pin, ocr = record["runtime"], record["ocr"]
        expected_payload = (
            "Agent for Research.app"
            if platform == "mac"
            else f"Agent-for-Research-{version}-Windows-x64"
        )
        if pin["payload"] != expected_payload:
            raise ValueError("Unexpected archive root")
        for asset, prefix in [
            (pin, "Agent-for-Research"),
            (ocr, "Agent-for-Research-OCR"),
        ]:
            expected = f"{prefix}-{version}-{label}.zip"
            if (
                asset["asset"] != expected
                or asset["size"] != (out / expected).stat().st_size
                or digest(out / expected) != asset["sha256"]
            ):
                raise ValueError(
                    "Platform archive size/hash/name mismatch: " + expected
                )
        if ocr["version"] != version:
            raise ValueError("OCR version differs from release")
        with zipfile.ZipFile(out / pin["asset"]) as bundle:
            resources = pin["payload"] + (
                "/Contents/Resources/" if platform == "mac" else "/"
            )
            launcher = pin["payload"] + (
                "/Contents/MacOS/zra-launcher"
                if platform == "mac"
                else "/启动科研助手.exe"
            )
            if hashlib.sha256(bundle.read(launcher)).hexdigest() != pin["launcherHash"]:
                raise ValueError("Launcher digest mismatch")
            if (
                hashlib.sha256(
                    bundle.read(resources + "runtime-manifest.json")
                ).hexdigest()
                != pin["manifestHash"]
            ):
                raise ValueError("Runtime manifest digest mismatch")
            if (
                json.loads(bundle.read(resources + "versions.json"))["backend"]
                != version
            ):
                raise ValueError("Packaged runtime version mismatch")
            if json.loads(bundle.read(resources + "ocr-component.json")) != ocr:
                raise ValueError("Packaged OCR descriptor mismatch")
        pins[platform] = pin
    return pins


def replace_platform_pin(source, platform, pin):
    match = re.search(
        r"    " + re.escape(platform) + r": \{(.*?)\n    \}", source, re.S
    )
    if not match:
        raise ValueError("Installer platform block missing")
    block = match[0]
    for key in ("asset", "sha256", "payload", "launcherHash", "manifestHash"):
        if not isinstance(pin[key], str) or not re.fullmatch(
            r"[A-Za-z0-9 ._-]+", pin[key]
        ):
            raise ValueError("Invalid runtime pin")
        # Preserve the formatter's spaces/newlines between a key and its value.
        block, count = re.subn(
            r"(\b" + key + r"\s*:\s*)'[^']+'",
            lambda found: found[1] + "'" + pin[key] + "'",
            block,
        )
        if count != 1:
            raise ValueError("Installer pin field missing or duplicated")
    if (
        not isinstance(pin["size"], int)
        or isinstance(pin["size"], bool)
        or pin["size"] <= 0
    ):
        raise ValueError("Invalid runtime size")
    block, count = re.subn(
        r"(\bsize\s*:\s*)\d+", lambda found: found[1] + str(pin["size"]), block
    )
    if count != 1:
        raise ValueError("Installer size missing or duplicated")
    return source[: match.start()] + block + source[match.end() :]


def apply_pins(path, version, pins):
    source = path.read_text("utf8")
    for platform, pin in pins.items():
        source = replace_platform_pin(source, platform, pin)
    source, count = re.subn(
        r"  version: '[^']+'", "  version: '" + version + "'", source
    )
    if count != 1:
        raise ValueError("Installer version missing or duplicated")
    path.write_text(source, encoding="utf8")


STORE_ARCHIVE_SHA256 = (
    "438844983ed74b7195bcfb5c712f7e45fc6fa80fc1214b26440b93d672861bbc"
)


def verify_store_archive(root, browser):
    """v0.3.72 supplied this archive. Reuse its exact ZIP and public sources."""
    if digest(browser) != STORE_ARCHIVE_SHA256:
        raise ValueError("Unexpected browser 0.2.11 archive")
    base = root / "browser-extension"
    files = {p.relative_to(base).as_posix(): p for p in base.rglob("*") if p.is_file()}
    with zipfile.ZipFile(browser) as bundle:
        if sorted(bundle.namelist()) != sorted(files) or any(
            bundle.read(n) != p.read_bytes() for n, p in files.items()
        ):
            raise ValueError("Browser sources differ from the released 0.2.11 archive")


def assemble(root=ROOT):
    value = versions(root)
    out = root / "dist"
    commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=root, text=True
    ).strip()
    pins = verified_pins(out, value["backend"], commit)
    from check_linux import verify as verify_linux

    pins["linux"] = verify_linux(out, value["backend"])
    apply_pins(root / "plugin/runtime-installer.js", value["backend"], pins)
    from build_i18n import build as i18n

    i18n(root=root)
    xpi = out / f"zotero-research-agent-{value['zotero_plugin']}.xpi"
    with zipfile.ZipFile(xpi, "w", zipfile.ZIP_DEFLATED) as bundle:
        for path in sorted((root / "plugin").rglob("*")):
            if path.is_file():
                bundle.write(path, path.relative_to(root / "plugin"))
    feed = out / "updates.json"
    feed.write_text(
        json.dumps(update_manifest(xpi, value), indent=2) + "\n", encoding="utf8"
    )
    browser = out / f"agent-for-research-browser-{value['browser_extension']}.zip"
    if value["browser_extension"] == "0.2.11":
        verify_store_archive(root, browser)
    else:
        with zipfile.ZipFile(browser, "w", zipfile.ZIP_DEFLATED) as bundle:
            for path in sorted((root / "browser-extension").rglob("*")):
                if path.is_file():
                    bundle.write(path, path.relative_to(root / "browser-extension"))
    from package_macos_source import package_source

    source = out / f"Agent-for-Research-{value['backend']}-source.zip"
    package_source(source, root)
    assets = [
        xpi,
        feed,
        browser,
        source,
        *[out / pin["asset"] for pin in pins.values()],
        *[
            out / f"Agent-for-Research-OCR-{value['backend']}-{label}.zip"
            for label in ("Windows-x64", "macOS-arm64")
        ],
    ]
    info = out / "build-info.json"
    info.write_text(
        json.dumps(
            {
                "commit": commit,
                "versions": value,
                "assets": {
                    path.name: {"size": path.stat().st_size, "sha256": digest(path)}
                    for path in assets
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf8",
    )
    assets.append(info)
    checksums = out / "SHA256SUMS.txt"
    checksums.write_text(
        "".join(f"{digest(path)}  {path.name}\n" for path in sorted(assets)),
        encoding="utf8",
    )
    assets.append(checksums)
    return assets


def draft(tag):
    value = json.loads(
        subprocess.check_output(
            [
                "gh",
                "release",
                "view",
                tag,
                "--repo",
                REPOSITORY,
                "--json",
                "isDraft,targetCommitish",
            ],
            text=True,
        )
    )
    if not value["isDraft"]:
        raise ValueError("Refusing to overwrite a published release")
    return value


def upload(assets):
    tag = "v" + versions(ROOT)["backend"]
    value = draft(tag)
    commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    if value["targetCommitish"] != commit:
        raise ValueError("Draft release targets another commit")
    subprocess.run(
        [
            "gh",
            "release",
            "upload",
            tag,
            *map(str, assets),
            "--repo",
            REPOSITORY,
            "--clobber",
        ],
        check=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upload", action="store_true")
    args = parser.parse_args()
    assets = assemble()
    if args.upload:
        upload(assets)
    print(json.dumps({"assets": [p.name for p in assets]}, indent=2))
