"""Locate a desktop WorkBuddy installation without inspecting its login data."""

import os
from pathlib import Path
import re
import sys

MISSING = "未找到 WorkBuddy 内置组件，请更新桌面端或选择 WorkBuddy 程序。"


def _windows():
    if sys.platform != "win32":
        return
    import winreg

    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(
                hive, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
            ) as key:
                for i in range(winreg.QueryInfoKey(key)[0]):
                    try:
                        with winreg.OpenKey(key, winreg.EnumKey(key, i)) as item:
                            title = winreg.QueryValueEx(item, "DisplayName")[0]
                            if not re.fullmatch(r"WorkBuddy(?: [\d.]+)?", title, re.I):
                                continue
                            icon = winreg.QueryValueEx(item, "DisplayIcon")[0]
                            yield Path(re.sub(r",\s*-?\d+$", "", icon).strip('"'))
                    except OSError:
                        continue
        except OSError:
            continue


def candidates():
    if sys.platform == "win32":
        yield from _windows()
        for key in ("LOCALAPPDATA", "ProgramFiles"):
            if root := os.getenv(key):
                yield Path(root) / "Programs/WorkBuddy/WorkBuddy.exe"
                yield Path(root) / "WorkBuddy/WorkBuddy.exe"
    elif sys.platform == "darwin":
        for root in (Path("/Applications"), Path.home() / "Applications"):
            yield root / "WorkBuddy.app/Contents/MacOS/WorkBuddy"
    else:
        for root in (
            Path("/opt/WorkBuddy"),
            Path("/opt/workbuddy"),
            Path.home() / ".local/share/WorkBuddy",
        ):
            yield root / "workbuddy"


def _versions(folder: Path):
    def order(p):
        return tuple(map(int, re.findall(r"\d+", p.name)))

    return sorted(
        (p for p in folder.glob("*") if re.fullmatch(r"\d+(?:[.-]\d+)+", p.name)),
        key=order,
        reverse=True,
    )


def bundle(app: Path) -> Path | None:
    if not app.is_absolute() or not app.is_file():
        return None
    root = app.parent
    roots = [root / "resources", root.parent / "Resources"]
    if app.name.lower() == "workbuddy.exe":
        roots.extend(v / "resources" for v in _versions(root / "versions"))
    for resources in roots:
        cli = resources / "app.asar.unpacked/cli"
        script = cli / "dist/codebuddy-lite-wb.mjs"
        if script.is_file() and (cli / "product.json").is_file():
            return script
    return None
