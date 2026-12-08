"""Run isolated Zotero with the actual plugin; capture only its index controls."""

import json
import os
import shutil
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
d = Path(tempfile.mkdtemp(prefix="native-stages-", dir=ROOT / "work"))
profile = d / "zotero-profile"
extensions = profile / "extensions"
extensions.mkdir(parents=True)
data = d / "zotero-data"
data.mkdir()
runtime = d / "runtime-data"
runtime.mkdir()
shutil.copy2(ROOT / "work/synthetic.pdf", d / "synthetic.pdf")
prefs = {
    "extensions.zotero.useDataDir": True,
    "extensions.zotero.dataDir": str(data),
    "extensions.zotero.firstRun": False,
    "extensions.zotero.firstRun2": False,
    "extensions.zotero.sync.autoSync": False,
    "extensions.autoDisableScopes": 0,
    "extensions.enabledScopes": 15,
    "extensions.zra.namespace": "native-stages-test",
}
(profile / "user.js").write_text(
    "\n".join(
        "user_pref(" + json.dumps(k) + "," + json.dumps(v) + ");"
        for k, v in prefs.items()
    ),
    "utf-8",
)
shutil.copy2(
    ROOT / "dist/zotero-research-agent-0.2.0.xpi",
    extensions / "research-agent@zra.local.xpi",
)
manifest = {
    "manifest_version": 2,
    "name": "Isolated staged acceptance",
    "version": "0.1",
    "applications": {
        "zotero": {
            "id": "staged-test@local.invalid",
            "update_url": "https://updates.zra.invalid/test",
            "strict_min_version": "10.0",
            "strict_max_version": "10.0.*",
        }
    },
}
with zipfile.ZipFile(extensions / "staged-test@local.invalid.xpi", "w") as z:
    z.writestr("manifest.json", json.dumps(manifest))
    z.write(ROOT / "scripts/native_stages.js", "bootstrap.js")
# Use the same packaged model fixtures for offline parsing (no cloud text leaves this test).
env = dict(os.environ, ZRA_HOME=str(runtime), ZRA_TEST_DIR=str(d), HF_HUB_OFFLINE="1")
cache = runtime / "models"
cache.mkdir()
subprocess.run(
    [
        "powershell",
        "-NoProfile",
        "-Command",
        f"New-Item -ItemType Junction -Path '{cache}/hub' -Target '{ROOT}/work/parser-models/hub' | Out-Null",
    ],
    check=True,
)
shutil.copytree(
    ROOT / ".runtime/Lib/site-packages/llama_index/core/_static/tiktoken_cache",
    runtime / "tokenizer-cache",
)
startup = subprocess.STARTUPINFO()
startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
startup.wShowWindow = 0
backend = subprocess.Popen(
    [str(ROOT / ".runtime/pythonw.exe"), "-m", "zotero_research.launcher"],
    env=env,
    cwd=ROOT,
    startupinfo=startup,
)
zotero = None
try:
    for _ in range(80):
        if (runtime / "endpoint.json").is_file():
            break
        time.sleep(0.2)
    zotero = subprocess.Popen(
        [r"D:\zotero\zotero.exe", "-no-remote", "-profile", str(profile)],
        env=env,
        startupinfo=startup,
    )
    for _ in range(180):
        if (d / "native-results.json").exists():
            break
        time.sleep(1)
    result = json.loads((d / "native-results.json").read_text("utf-8"))
    print(d, result, flush=True)
    if result.get("screenshot"):
        shutil.copy2(d / "index-controls.png", ROOT / "docs/index-controls.png")
    (ROOT / "work/native-stages-results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), "utf-8"
    )
    if result.get("error") or not all(result.values()):
        raise RuntimeError("Native acceptance failed")
finally:
    for proc in (zotero, backend):
        if proc and proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=12)
