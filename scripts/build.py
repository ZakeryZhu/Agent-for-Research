"""Reproducible local packager: never reads original Agent or user databases."""

import argparse, hashlib, json, shutil, subprocess, zipfile, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def package(plugin_only=False, stage_only=False, from_stage=False):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from build_i18n import build as build_i18n

    build_i18n(root=ROOT)
    out = ROOT / "dist"
    out.mkdir(exist_ok=True)
    versions = json.loads((ROOT / "versions.json").read_text("utf-8"))
    version = json.loads((ROOT / "plugin/manifest.json").read_text("utf-8"))["version"]
    if version != versions["zotero_plugin"]:
        raise ValueError("Zotero plugin manifest/version mismatch")
    backend_version = versions["backend"]
    with zipfile.ZipFile(
        out / f"zotero-research-agent-{version}.xpi", "w", zipfile.ZIP_DEFLATED
    ) as z:
        for p in (ROOT / "plugin").rglob("*"):
            if p.is_file():
                z.write(p, p.relative_to(ROOT / "plugin"))
    if plugin_only:
        return
    csc = Path("C:/Windows/Microsoft.NET/Framework64/v4.0.30319/csc.exe")
    (ROOT / "work").mkdir(exist_ok=True)
    launcher = ROOT / "work" / "启动科研助手.exe"
    subprocess.run(
        [
            str(csc),
            "/nologo",
            "/target:winexe",
            "/win32icon:" + str(ROOT / "assets/branding/agent.ico"),
            "/reference:System.Windows.Forms.dll",
            "/reference:System.Web.Extensions.dll",
            "/out:" + str(launcher),
            str(ROOT / "scripts/Launcher.cs"),
        ],
        check=True,
    )
    manifest = {
        ".runtime/pythonw.exe": digest(ROOT / ".runtime/pythonw.exe"),
        ".runtime/python312.dll": digest(ROOT / ".runtime/python312.dll"),
        "backend/src/zotero_research/launcher.py": digest(
            ROOT / "backend/src/zotero_research/launcher.py"
        ),
    }
    stage = ROOT / "work/runtime-stage"
    stage.mkdir(parents=True, exist_ok=True)
    # Windows embedded Python does not automatically add the script directory.
    sys.path.insert(0, str(ROOT / "scripts"))
    from build_browser import build as build_browser

    build_browser(stage)
    shutil.copy2(launcher, stage / "启动科研助手.exe")
    shutil.copy2(launcher, stage / "安装并启动.exe")
    (stage / "runtime-manifest.json").write_text(
        json.dumps(manifest, indent=2), "utf-8"
    )
    for base in (
        ["backend/src", "docs", "browser-extension"]
        if from_stage
        else [".runtime", "backend/src", "docs", "browser-extension"]
    ):
        for p in (ROOT / base).rglob("*"):
            if not p.is_file() or any(
                part in {"__pycache__", ".pytest_cache"} for part in p.parts
            ):
                continue
            # pip-generated launchers contain this build machine's Python path.
            # The portable component invokes modules using its own pythonw.exe.
            if ".runtime/Scripts/" in p.relative_to(ROOT).as_posix():
                continue
            if (
                p.suffix in {".pyc", ".pyo"}
                or p.name.startswith("__editable__")
                or p.name == "direct_url.json"
            ):
                continue
            target = stage / p.relative_to(ROOT)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, target)
    for name in ["README.md", "LICENSE", "versions.json"]:
        if (ROOT / name).exists():
            shutil.copy2(ROOT / name, stage / name)
    if stage_only:
        print("Runtime staged for independent startup validation.")
        return
    from ocr_bundle import build as build_ocr, optional

    descriptor = build_ocr(
        stage / ".runtime/Lib/site-packages", out, backend_version, "Windows-x64"
    )
    (stage / "ocr-component.json").write_text(json.dumps(descriptor, indent=2), "utf8")
    manifest["ocr-component.json"] = digest(stage / "ocr-component.json")
    (stage / "runtime-manifest.json").write_text(json.dumps(manifest, indent=2), "utf8")
    prefix = f"Agent-for-Research-{backend_version}-Windows-x64"
    with zipfile.ZipFile(
        out / (prefix + ".zip"), "w", zipfile.ZIP_DEFLATED, compresslevel=6
    ) as z:
        for p in stage.rglob("*"):
            if (
                p.is_file()
                and "__pycache__" not in p.parts
                and p.suffix not in {".pyc", ".pyo"}
                and not optional(p)
            ):
                z.write(p, Path(prefix) / p.relative_to(stage))
    from package_macos_source import package_source

    package_source(out / f"Agent-for-Research-{backend_version}-source.zip", root=ROOT)
    print(
        json.dumps(
            {
                p.name: {"bytes": p.stat().st_size, "sha256": digest(p)}
                for p in out.iterdir()
                if p.is_file()
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--plugin-only", action="store_true")
    p.add_argument("--stage-only", action="store_true")
    p.add_argument("--from-stage", action="store_true")
    args = p.parse_args()
    package(args.plugin_only, args.stage_only, args.from_stage)
