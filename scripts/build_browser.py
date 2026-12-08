"""Build optional browser bridge using only Windows' bundled .NET compiler."""

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def build(destination=None):
    dest = Path(destination or ROOT / "work")
    dest.mkdir(parents=True, exist_ok=True)
    key = (ROOT / "browser-extension/public-key.txt").read_text("utf-8").strip()
    # The checked-in extension is the release authority. Building a Windows
    # native host must not downgrade its version or replace its permissions.
    manifest = json.loads((ROOT / "browser-extension/manifest.json").read_text("utf-8"))
    expected = json.loads((ROOT / "versions.json").read_text("utf-8"))[
        "browser_extension"
    ]
    if manifest.get("version") != expected or manifest.get("key") != key:
        raise ValueError("Browser extension manifest/version/key mismatch")
    compiler = Path("C:/Windows/Microsoft.NET/Framework64/v4.0.30319/csc.exe")
    subprocess.run(
        [
            str(compiler),
            "/nologo",
            "/target:winexe",
            "/reference:System.Web.Extensions.dll",
            "/out:" + str(dest / "BrowserHost.exe"),
            str(ROOT / "scripts/BrowserHost.cs"),
        ],
        check=True,
    )
    return dest / "BrowserHost.exe"


if __name__ == "__main__":
    print(build())
