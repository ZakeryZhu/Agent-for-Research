"""Relocatable macOS bundle bootstrap. No dependency on a shell profile or Codex."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
CONTENTS = ROOT.parent
NATIVE = "--native-host" in sys.argv


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify():
    records = json.loads((ROOT / "runtime-manifest.json").read_text("utf-8"))
    for name, expected in records.items():
        path = (CONTENTS / name).resolve()
        if not path.is_relative_to(CONTENTS.resolve()) or digest(path) != expected:
            raise ValueError("运行文件校验失败，请重新安装匹配的 Mac 运行组件。")


def main():
    os.umask(0o077)
    verify()
    sys.path.insert(0, str(ROOT / "backend/src"))
    os.environ["ZRA_BUNDLE_ROOT"] = str(ROOT)
    if "--native-host" in sys.argv:
        sys.argv.remove("--native-host")
        from zotero_research.mac_browser_host import main as native

        return native()
    from zotero_research.paths import home, atomic_json
    from zotero_research.browser_install import install, uninstall

    data = home()
    if "--self-test" in sys.argv:
        for key, part in [
            ("HF_HOME", "models"),
            ("TIKTOKEN_CACHE_DIR", "tokenizer-cache"),
        ]:
            os.environ[key] = str(data / part)
        import runpy

        module = runpy.run_path(str(ROOT / "mac_desktop_acceptance.py"))
        return module["main"](ROOT)
    config = data / "runtime.json"
    if config.exists() and "ZRA_PDF_DEVICE" not in os.environ:
        value = json.loads(config.read_text("utf-8")).get("pdf_device", "auto")
        if value not in ("auto", "cpu", "mps", "cuda"):
            raise ValueError("PDF 计算设备设置无效")
        os.environ["ZRA_PDF_DEVICE"] = value
    launcher = CONTENTS / "MacOS/zra-launcher"
    if "--uninstall-browser" in sys.argv:
        uninstall(ROOT)
        return 0
    atomic_json(
        data / "installation.json",
        {
            "service": "zotero-research-agent",
            "protocol": 1,
            "launcher": str(launcher),
            "sha256": digest(launcher),
            "platform": "darwin-arm64",
        },
    )
    # Running the app again after moving it updates both browser registrations.
    if "--no-browser-register" not in sys.argv:
        install(ROOT)
    if "--register-only" in sys.argv:
        return 0
    if "--foreground" in sys.argv:
        from zotero_research.launcher import main as serve

        serve()
        return 0
    logs = data / "logs"
    logs.mkdir(mode=0o700, exist_ok=True)
    logfile = logs / "backend.log"
    if logfile.exists() and logfile.stat().st_size > 2 * 1024 * 1024:
        os.replace(logfile, logs / "backend.previous.log")
    with logfile.open("ab") as log:
        subprocess.Popen(
            [
                sys.executable,
                "-I",
                str(ROOT / "mac_entry.py"),
                "--foreground",
                "--no-browser-register",
            ],
            cwd=ROOT,
            env=dict(os.environ, ZRA_HOME=str(data)),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            start_new_session=True,
            close_fds=True,
        )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        # Native stdout is reserved exclusively for length-prefixed JSON frames.
        print(
            "Agent for Research: " + type(exc).__name__ + ": " + str(exc),
            file=sys.stderr,
        )
        if not NATIVE:
            subprocess.run(
                [
                    "/usr/bin/osascript",
                    "-e",
                    'display alert "Agent for Research 启动失败" message "请查看运行组件完整性和本机数据目录权限，然后重新安装匹配版本。" as critical',
                ],
                check=False,
            )
        raise SystemExit(1)
