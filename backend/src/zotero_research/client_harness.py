"""Launch the installed official Harness desktop CLI without a command shell."""

import os
from pathlib import Path
import shutil
import sys

from .client_process import ClientError


def candidates() -> list[Path]:
    home = Path.home()
    if sys.platform == "win32":
        import winreg

        found = []
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(
                    hive, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
                ) as key:
                    for index in range(winreg.QueryInfoKey(key)[0]):
                        with winreg.OpenKey(key, winreg.EnumKey(key, index)) as item:
                            try:
                                name = winreg.QueryValueEx(item, "DisplayName")[0]
                                if name.startswith("DeepSeek Harness"):
                                    location = winreg.QueryValueEx(
                                        item, "InstallLocation"
                                    )[0]
                                    found.append(
                                        Path(location) / "DeepSeek Harness.exe"
                                    )
                            except OSError:
                                continue
            except OSError:
                continue
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local"))
        found.extend(
            [
                local / "Programs/DeepSeek Harness/DeepSeek Harness.exe",
                Path(os.environ.get("APPDATA", home / "AppData/Roaming"))
                / "npm/node_modules/@deepseek-ai/dsh/lib/bin.js",
            ]
        )
        return found
    return [
        Path("/Applications/DeepSeek Harness.app/Contents/MacOS/DeepSeek Harness"),
        home / "Applications/DeepSeek Harness.app/Contents/MacOS/DeepSeek Harness",
    ]


def command(executable: str, *args: str) -> list[str]:
    path = Path(executable)
    if path.stem == "DeepSeek Harness":
        resources = (
            path.parent / "resources"
            if sys.platform == "win32"
            else path.parent.parent / "Resources"
        )
        cli = (
            resources
            / "app.asar/dsh/node_modules/@deepseek-ai/dsh-desktop-host/lib/cli.js"
        )
        if not (resources / "app.asar").is_file():
            raise ClientError("DeepSeek Harness 安装不完整，请重新安装客户端。")
        return [str(path), "--expose-internals", str(cli), *args]
    if path.suffix == ".js":
        node = shutil.which("node")
        if not node:
            raise ClientError(
                "DeepSeek Harness CLI 需要 Node.js，请安装官方桌面客户端或 Node.js。"
            )
        return [node, str(path), *args]
    return [str(path), *args]
