import hashlib
import json
import re
import subprocess
import zipfile

import pytest
from test_release_packaging import module, SCRIPTS


@pytest.mark.parametrize("builder", ["assemble_release", "rebuild_release_runtime"])
@pytest.mark.parametrize("multiline", [True, False])
def test_runtime_pins_survive_formatted_installer(
    tmp_path, monkeypatch, builder, multiline
):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    template = (SCRIPTS.parent / "plugin/runtime-installer.js").read_text("utf8")
    if not multiline:
        template = re.sub(r"(sha256|launcherHash|manifestHash):\s+", r"\1: ", template)
    path = tmp_path / "plugin/runtime-installer.js"
    path.parent.mkdir()
    path.write_text(template, encoding="utf8")
    pins = {
        host: dict(
            asset=f"fixture-{host}.zip",
            size=123,
            sha256="a" * 64,
            payload=f"fixture-{host}",
            launcherHash="b" * 64,
            manifestHash="c" * 64,
        )
        for host in ("win", "mac")
    }
    script = module(builder)
    if builder == "assemble_release":
        script.apply_pins(path, "0.3.61", pins)
    else:
        monkeypatch.setattr(script, "ROOT", tmp_path)
        for host, pin in pins.items():
            script.update_pin(host, pin)
    # Evaluate the real installer object to check both syntax and every pin value.
    code = "const fs=require('node:fs'),vm=require('node:vm');console.log(vm.runInNewContext(fs.readFileSync(process.argv[1],'utf8')+';JSON.stringify(ZRARuntime.packages)'));"
    installed = json.loads(
        subprocess.check_output(
            ["node", "-e", code, str(path)], text=True, encoding="utf8"
        )
    )
    for host, pin in pins.items():
        assert {key: installed[host][key] for key in pin} == pin


@pytest.fixture
def release(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    script = module("assemble_release")
    versions = {
        "backend": "0.3.61",
        "zotero_plugin": "0.3.47",
        "browser_extension": "0.2.7",
    }
    manifest = {
        "version": "0.3.47",
        "applications": {
            "zotero": {
                "id": script.ADDON_ID,
                "update_url": script.UPDATE_URL,
                "strict_min_version": "10.0",
                "strict_max_version": "10.0.*",
            }
        },
    }
    xpi = tmp_path / "zotero-research-agent-0.3.47.xpi"

    def build(value=manifest, runtime="0.3.61"):
        with zipfile.ZipFile(xpi, "w") as bundle:
            bundle.writestr("manifest.json", json.dumps(value))
            bundle.writestr(
                "runtime-installer.js",
                f"var ZRARuntime = {{\n  version: '{runtime}'\n}};",
            )
        return xpi

    return script, versions, manifest, build


def test_feed_matches_exact_xpi_bytes_identity_and_compatibility(release):
    script, versions, manifest, build = release
    xpi = build()
    update = script.update_manifest(xpi, versions)["addons"][script.ADDON_ID][
        "updates"
    ][0]
    assert update["version"] == manifest["version"]
    assert (
        update["update_hash"]
        == "sha256:" + hashlib.sha256(xpi.read_bytes()).hexdigest()
    )
    assert (
        update["update_link"]
        == f"https://github.com/{script.REPOSITORY}/releases/download/v0.3.61/{xpi.name}"
    )
    assert update["applications"]["zotero"] == {
        "strict_min_version": "10.0",
        "strict_max_version": "10.0.*",
    }


@pytest.mark.parametrize(
    "field,bad",
    [("id", "another-addon"), ("update_url", "http://invalid.test/updates.json")],
)
def test_feed_rejects_wrong_plugin_identity_or_channel(release, field, bad):
    script, versions, manifest, build = release
    manifest["applications"]["zotero"][field] = bad
    with pytest.raises(ValueError, match="identity"):
        script.update_manifest(build(), versions)


def test_feed_rejects_mixed_runtime_version(release):
    script, versions, _, build = release
    with pytest.raises(ValueError, match="runtime version"):
        script.update_manifest(build(runtime="0.3.60"), versions)


def make_archives(script, out, commit="checked-commit"):
    for platform, label in [("win", "Windows-x64"), ("mac", "macOS-arm64")]:
        payload = (
            "Agent for Research.app"
            if platform == "mac"
            else "Agent-for-Research-0.3.61-Windows-x64"
        )
        ocr = out / f"Agent-for-Research-OCR-0.3.61-{label}.zip"
        ocr.write_bytes(b"verified optional fixture")
        descriptor = {
            "version": "0.3.61",
            "asset": ocr.name,
            "sha256": script.digest(ocr),
            "size": ocr.stat().st_size,
        }
        archive = out / f"Agent-for-Research-0.3.61-{label}.zip"
        launcher = payload + (
            "/Contents/MacOS/zra-launcher" if platform == "mac" else "/启动科研助手.exe"
        )
        resources = payload + ("/Contents/Resources/" if platform == "mac" else "/")
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr(launcher, b"launcher")
            bundle.writestr(resources + "runtime-manifest.json", b"{}")
            bundle.writestr(
                resources + "versions.json", json.dumps({"backend": "0.3.61"})
            )
            bundle.writestr(resources + "ocr-component.json", json.dumps(descriptor))
        pin = {
            "asset": archive.name,
            "size": archive.stat().st_size,
            "sha256": script.digest(archive),
            "payload": payload,
            "launcherHash": hashlib.sha256(b"launcher").hexdigest(),
            "manifestHash": hashlib.sha256(b"{}").hexdigest(),
        }
        (out / f"pins-{platform}.json").write_text(
            json.dumps(
                {
                    "platform": platform,
                    "commit": commit,
                    "runtime": pin,
                    "ocr": descriptor,
                }
            ),
            encoding="utf8",
        )


def test_assembly_rejects_mixed_commits_and_tampered_archive(tmp_path):
    script = module("assemble_release")
    make_archives(script, tmp_path)
    pins = script.verified_pins(tmp_path, "0.3.61", "checked-commit")
    assert set(pins) == {"win", "mac"}
    with pytest.raises(ValueError, match="different commits"):
        script.verified_pins(tmp_path, "0.3.61", "another-commit")
    (tmp_path / pins["mac"]["asset"]).write_bytes(b"incomplete download")
    with pytest.raises(ValueError, match="mismatch"):
        script.verified_pins(tmp_path, "0.3.61", "checked-commit")
