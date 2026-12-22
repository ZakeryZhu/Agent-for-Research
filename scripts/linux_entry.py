"""Linux desktop launcher. The interpreter, libraries and model cache are bundled."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / "backend/src"), str(ROOT / "vendor")]


def main():
    os.umask(0o077)
    os.environ["ZRA_BUNDLE_ROOT"] = str(ROOT)
    if sys.argv[1:2] == ["--native-host"]:
        del sys.argv[1]
        from zotero_research.mac_browser_host import main as host

        return host()
    from zotero_research.paths import home, atomic_json

    if sys.argv[1:2] == ["--uninstall-browser"]:
        from zotero_research.browser_install import uninstall

        uninstall(ROOT)
        return 0
    if sys.argv[1:2] == ["--foreground"]:
        from zotero_research.launcher import main as serve

        serve()
        return 0
    if sys.argv[1:]:
        raise ValueError("Unknown launcher argument")
    data = home()
    config = data / "runtime.json"
    if config.exists() and "ZRA_PDF_DEVICE" not in os.environ:
        device = json.loads(config.read_text("utf-8")).get("pdf_device", "auto")
        if device not in ("auto", "cpu", "cuda"):
            raise ValueError("Invalid Linux PDF device")
        os.environ["ZRA_PDF_DEVICE"] = device
    # Keep tokenizer setup offline. Never replace files in an existing cache.
    cache = data / "tokenizer-cache"
    cache.mkdir(mode=0o700, exist_ok=True)
    for item in (ROOT / "vendor/llama_index/core/_static/tiktoken_cache").iterdir():
        if item.is_file() and len(item.name) == 40:
            try:
                with (cache / item.name).open("xb") as dest, item.open("rb") as src:
                    shutil.copyfileobj(src, dest)
            except FileExistsError:
                pass
    launcher = ROOT / "zra-launcher"
    atomic_json(
        data / "installation.json",
        {
            "service": "zotero-research-agent",
            "protocol": 1,
            "launcher": str(launcher),
            "sha256": hashlib.sha256(launcher.read_bytes()).hexdigest(),
            "platform": "linux-x86_64",
        },
    )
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
                "-B",
                "-S",
                str(ROOT / "linux_entry.py"),
                "--foreground",
            ],
            env=dict(os.environ, ZRA_HOME=str(data)),
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            start_new_session=True,
            close_fds=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
