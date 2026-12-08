"""Install only named application/plugin files; never modify research library databases."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import zipfile


def install(
    app, xpi, profile, model_cache=None, edge=None, destination=None, pdf_device=None
):
    app = Path(app).resolve()
    xpi = Path(xpi).resolve()
    profile = Path(profile).resolve()
    destination = Path(destination or Path.home() / "Applications")
    data = Path(
        os.environ.get("ZRA_HOME")
        or Path.home() / "Library/Application Support/ZoteroResearchAgent"
    )
    if not (app / "Contents/MacOS/zra-launcher").is_file():
        raise ValueError("Invalid Mac app bundle")
    if not (profile / "prefs.js").is_file():
        raise ValueError("Select the existing Zotero profile explicitly")
    with zipfile.ZipFile(xpi) as archive:
        plugin_version = json.loads(archive.read("manifest.json"))["version"]
    try:
        registered = next(
            (
                a
                for a in json.loads((profile / "extensions.json").read_text())["addons"]
                if a["id"] == "research-agent@zra.local"
            ),
            None,
        )
    except (OSError, ValueError, KeyError):
        registered = None
    stamp = time.strftime("%Y%m%d-%H%M%S")
    destination.mkdir(parents=True, exist_ok=True)
    data.mkdir(parents=True, exist_ok=True, mode=0o700)
    data.chmod(0o700)
    receipt = {"installed_at": stamp, "backups": []}
    target = destination / "Agent for Research.app"
    if target.exists():
        backup = target.with_name(target.name + ".backup-" + stamp)
        target.rename(backup)
        receipt["backups"].append(str(backup))
    shutil.copytree(app, target, symlinks=True)
    extension = profile / "extensions/research-agent@zra.local.xpi"
    extension.parent.mkdir(parents=True, exist_ok=True)
    if extension.exists():
        backup = data / ("previous-plugin-" + stamp + ".xpi")
        shutil.copy2(extension, backup)
        receipt["backups"].append(str(backup))
    package = data / "installer" / xpi.name
    package.parent.mkdir(exist_ok=True, mode=0o700)
    shutil.copy2(xpi, package)
    update_required = (
        registered is not None and registered.get("version") != plugin_version
    )
    # Zotero may skip profile-extension scans on ordinary restart. Preserve a
    # registered version until its built-in XPI installer commits the update.
    if not update_required:
        temp = extension.with_suffix(".xpi.install-tmp")
        shutil.copy2(xpi, temp)
        os.replace(temp, extension)
    if model_cache and not (data / "models").exists():
        shutil.copytree(Path(model_cache) / "models", data / "models", symlinks=True)
    if (
        model_cache
        and (Path(model_cache) / "tokenizer-cache").exists()
        and not (data / "tokenizer-cache").exists()
    ):
        shutil.copytree(Path(model_cache) / "tokenizer-cache", data / "tokenizer-cache")
    if pdf_device and not (data / "runtime.json").exists():
        (data / "runtime.json").write_text(
            json.dumps({"pdf_device": pdf_device}), "utf-8"
        )
        (data / "runtime.json").chmod(0o600)
    if edge:
        edge_target = destination / "Microsoft Edge.app"
        if edge_target.exists():
            raise FileExistsError("Existing Edge app will not be replaced")
        shutil.copytree(edge, edge_target, symlinks=True)
        receipt["edge"] = str(edge_target)
    launcher = target / "Contents/MacOS/zra-launcher"
    subprocess.run(
        [str(launcher), "--register-only"],
        check=True,
        env=dict(os.environ, ZRA_HOME=str(data)),
    )
    receipt.update(
        app=str(target),
        plugin=str(extension),
        plugin_package=str(package),
        plugin_version=plugin_version,
        registered_plugin_version=registered.get("version") if registered else None,
        requires_plugin_install=update_required,
        requires_plugin_enable=not registered or not registered.get("active"),
        data=str(data),
        requires_zotero_restart=not update_required,
    )
    if update_required:
        receipt["next_step"] = (
            "在 Zotero 的工具 → 插件 → 齿轮 → 从文件安装插件中选择 plugin_package；仅重启不会可靠地登记更新。"
        )
    (data / "install-receipt.json").write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2), "utf-8"
    )
    (data / "install-receipt.json").chmod(0o600)
    print(json.dumps(receipt, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--app", required=True)
    p.add_argument("--xpi", required=True)
    p.add_argument("--profile", required=True)
    p.add_argument("--model-cache")
    p.add_argument("--edge")
    p.add_argument("--destination")
    p.add_argument("--pdf-device", choices=["auto", "cpu", "mps"])
    install(**vars(p.parse_args()))
