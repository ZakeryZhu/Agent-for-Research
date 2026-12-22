"""Per-user, reversible native-host registration. No browser-profile editing."""

import base64
import hashlib
import json
import logging
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from .paths import atomic_json

HOST = "org.zoteroresearchagent.browser"
STORE_EXTENSION_ID = "kicpmaiahhhhnebkneanhnfhfagnbgil"
EDGE_STORE_EXTENSION_ID = "ljjlhhokbinopdkjeioeodejpmhibdbg"
REGISTRY_ROOTS = (
    "Software\\Google\\Chrome\\NativeMessagingHosts\\",
    "Software\\Microsoft\\Edge\\NativeMessagingHosts\\",
)
_MAC_EXPORT_LOCK = threading.Lock()


def mac_manifest_paths(user_home=None):
    support = Path(user_home or Path.home()) / "Library" / "Application Support"
    return [
        support / browser / "NativeMessagingHosts" / (HOST + ".json")
        for browser in ("Google/Chrome", "Microsoft Edge")
    ]


def linux_manifest_paths():
    config = Path(os.environ.get("XDG_CONFIG_HOME", ""))
    if not config.is_absolute():
        config = Path.home() / ".config"
    return [
        config / browser / "NativeMessagingHosts" / (HOST + ".json")
        for browser in ("google-chrome", "chromium", "microsoft-edge")
    ]


def _manifest_paths():
    return linux_manifest_paths() if sys.platform == "linux" else mac_manifest_paths()


def bundle_root(root=None):
    return Path(
        root or os.environ.get("ZRA_BUNDLE_ROOT") or Path(__file__).resolve().parents[3]
    ).resolve()


def extension_id(public_key):
    value = hashlib.sha256(base64.b64decode(public_key, validate=True)).hexdigest()[:32]
    return "".join(chr(ord("a") + int(char, 16)) for char in value)


def allowed_origins(public_key):
    """Trust only our bundled development identity and verified store identities."""
    return [
        "chrome-extension://" + ident + "/"
        for ident in dict.fromkeys(
            (extension_id(public_key), STORE_EXTENSION_ID, EDGE_STORE_EXTENSION_ID)
        )
    ]


def export_mac_extension(source, public_key):
    """Export to the same visible user folder on Windows and macOS.

    The historical name remains for API/test compatibility. This does not alter
    any browser profile or move an already loaded unpacked extension.
    """
    destination = Path.home() / "Agent for Research" / "browser-extension"
    parent = destination.parent
    with _MAC_EXPORT_LOCK:
        if parent.is_symlink() or destination.is_symlink():
            raise ValueError("扩展导出位置不能是符号链接，请移走该链接后重试。")
        if destination.exists() and not destination.is_dir():
            raise ValueError("扩展导出位置已被其他文件占用，请移走该文件后重试。")
        if destination.is_dir() and any(destination.iterdir()):
            if any(p.is_symlink() for p in destination.rglob("*")):
                raise ValueError("扩展导出文件夹中含有符号链接，未覆盖现有文件。")
            try:
                previous = json.loads(
                    (destination / "manifest.json").read_text("utf-8")
                )
            except (OSError, ValueError):
                raise ValueError(
                    "扩展导出文件夹已被其他内容占用，未覆盖现有文件。"
                ) from None
            if not isinstance(previous, dict) or previous.get("key") != public_key:
                raise ValueError("扩展导出文件夹属于其他扩展，未覆盖现有文件。")
        if any(p.is_symlink() for p in source.rglob("*")):
            raise ValueError("安装包中的浏览器扩展不能包含符号链接。")
        parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix=".browser-extension-", dir=parent
        ) as temporary:
            temporary = Path(temporary)
            prepared, backup = temporary / "prepared", temporary / "backup"
            # Read/copy every source file before changing the usable export.
            shutil.copytree(source, prepared)
            staged_manifest = json.loads(
                (prepared / "manifest.json").read_text("utf-8")
            )
            if staged_manifest.get("key") != public_key:
                raise ValueError("浏览器扩展文件在准备过程中发生变化，请重试。")
            if not destination.exists() or not any(destination.iterdir()):
                # A first install can publish the whole prepared directory in
                # one rename, leaving no half-installed folder on failure.
                # Windows cannot replace an existing directory, even if empty.
                was_empty = destination.exists()
                if was_empty:
                    destination.rmdir()  # Empty only; never remove user files.
                try:
                    os.replace(prepared, destination)
                except Exception:
                    if was_empty:
                        destination.mkdir(exist_ok=True)
                    raise
                return destination
            files = sorted(
                (p.relative_to(prepared) for p in prepared.rglob("*") if p.is_file()),
                key=lambda p: (p == Path("manifest.json"), str(p)),
            )
            changed = []
            for relative in files:
                target = destination / relative
                if target.exists():
                    if not target.is_file():
                        raise ValueError("扩展导出位置存在同名文件夹，未覆盖现有文件。")
                    if target.read_bytes() == (prepared / relative).read_bytes():
                        continue
                    saved = backup / relative
                    saved.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(target, saved)
                changed.append(relative)
            replaced = []
            try:
                for relative in changed:
                    target = destination / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(prepared / relative, target)
                    replaced.append(relative)
            except Exception:
                # All replacements are local renames; restore the old version
                # if publishing any file fails. The manifest is published last.
                for relative in reversed(replaced):
                    target, saved = destination / relative, backup / relative
                    if saved.exists():
                        os.replace(saved, target)
                    else:
                        target.unlink(missing_ok=True)
                raise
    return destination


def install(root=None, *, export_extension=True):
    if sys.platform not in {"win32", "darwin", "linux"}:
        raise ValueError("浏览器组件仅支持 Windows、macOS 和 Linux")
    root = bundle_root(root)
    extension = root / "browser-extension"
    manifest = json.loads((extension / "manifest.json").read_text("utf-8"))
    ident = extension_id(manifest["key"])
    executable = root / (
        "BrowserHost.exe" if sys.platform == "win32" else "browser-host"
    )
    if not executable.is_file() or (
        sys.platform != "win32" and not os.access(executable, os.X_OK)
    ):
        raise ValueError("此运行包尚未包含浏览器组件，请更新完整运行包")
    native = root / "browser-native-host.json"
    value = {
        "name": HOST,
        "description": "Zotero Research Agent local browser bridge",
        "path": str(executable),
        "type": "stdio",
        "allowed_origins": allowed_origins(manifest["key"]),
    }
    exported = (
        export_mac_extension(extension, manifest["key"]) if export_extension else None
    )
    atomic_json(native, value)
    if sys.platform in {"darwin", "linux"}:
        for path in _manifest_paths():
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_json(path, value)
        return {
            "extension_path": str(exported) if exported else None,
            "extension_id": ident,
            "registered": ["Chrome", "Edge", "Chromium"]
            if sys.platform == "linux"
            else ["Chrome", "Edge"],
            "store_ready": True,
        }
    import winreg

    for prefix in REGISTRY_ROOTS:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, prefix + HOST) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(native))
    return {
        "extension_path": str(exported) if exported else None,
        "extension_id": ident,
        "registered": ["Chrome", "Edge"],
        "store_ready": True,
    }


def prepare_bundled_host(root=None):
    """Prepare the local bridge at runtime startup, without exporting an extension."""
    if sys.platform not in {"win32", "darwin", "linux"}:
        return False
    if sys.platform == "linux":
        from .paths import default_home, home_path

        # A separate data directory must never take over the desktop bridge.
        if home_path().resolve() != default_home().resolve():
            return False
    root = bundle_root(root)
    executable = root / (
        "BrowserHost.exe" if sys.platform == "win32" else "browser-host"
    )
    if (
        not executable.is_file()
        or not (root / "browser-extension/manifest.json").is_file()
    ):
        return False
    try:
        install(root, export_extension=False)
    except (OSError, ValueError):
        logging.getLogger(__name__).warning(
            "Could not prepare the local browser bridge", exc_info=True
        )
        return False
    return True


def uninstall(root=None):
    if sys.platform not in {"win32", "darwin", "linux"}:
        raise ValueError("浏览器组件仅支持 Windows、macOS 和 Linux")
    root = bundle_root(root)
    if sys.platform in {"darwin", "linux"}:
        for path in _manifest_paths():
            try:
                value = json.loads(path.read_text("utf-8"))
                if (
                    value.get("name") == HOST
                    and Path(value.get("path", "")).resolve() == root / "browser-host"
                ):
                    path.unlink()
            except (FileNotFoundError, ValueError):
                pass
        return
    import winreg

    for prefix in REGISTRY_ROOTS:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, prefix + HOST) as key:
                current = winreg.QueryValueEx(key, "")[0]
            if Path(current).resolve() == root / "browser-native-host.json":
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, prefix + HOST)
        except FileNotFoundError:
            pass


if __name__ == "__main__":
    import sys

    if "--uninstall" in sys.argv:
        uninstall()
    else:
        print(json.dumps(install(), ensure_ascii=False))
