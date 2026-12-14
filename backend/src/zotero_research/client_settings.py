"""Client discovery and per-profile preferences; never reads login secrets."""

from collections.abc import Iterator
from itertools import chain
import json
import os
from pathlib import Path
import re
import shutil
import sys

from .paths import atomic_json, home_path
from .client_packages import package_for
from .client_permissions import LEGACY_MODES, MODES
from .client_process import ClientError

CLIENTS = {
    "codex": "Codex",
    "claude": "Claude Code",
    "antigravity": "Antigravity",
    "deepseek": "DeepSeek Harness",
}
COMMANDS = {
    "codex": "codex",
    "claude": "claude",
    "antigravity": "agy",
    "deepseek": "dsh",
}


def _mac_fallbacks(kind: str) -> Iterator[Path]:
    """Only consulted after the original search, without running a login shell."""
    home = Path.home()
    apps = (Path("/Applications"), home / "Applications")
    if kind == "codex":
        for root in apps:
            for name in ("ChatGPT.app", "Codex.app"):
                resources = root / name / "Contents/Resources"
                if root == home / "Applications":
                    yield resources / "codex"
                yield resources / "codex-cli/bin/codex"
                yield resources / "codex-cli/CodexCLI.app/Contents/MacOS/codex"
    elif kind == "claude":
        yield home / ".claude/local/claude"
        yield home / ".npm-global/bin/claude"
        # Newer Node versions may lack the package. Try each installed version.
        versions = home / ".nvm/versions/node"
        try:
            releases = [
                p
                for p in versions.iterdir()
                if re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", p.name)
            ]
        except OSError:
            return
        for release in sorted(
            releases, key=lambda p: tuple(map(int, p.name[1:].split("."))), reverse=True
        ):
            yield release / "bin/claude"
    elif kind == "antigravity":
        yield home / "bin/agy"
        for root in apps:
            yield root / "Antigravity.app/Contents/Resources/bin/agy"
    elif kind == "deepseek":
        for root in apps:
            yield root / "DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"


def missing_hint(kind: str, override: str) -> str | None:
    if sys.platform == "darwin" and kind == "antigravity" and not override:
        # The desktop application and its helpers cannot serve `agy acp`.
        for root in (Path("/Applications"), Path.home() / "Applications"):
            if (root / "Antigravity.app/Contents/MacOS/Antigravity").is_file():
                return "已找到 Antigravity 桌面版，但未找到 agy。请安装 Antigravity CLI 或在高级设置中指定 agy 的完整路径。"
    return None


def managed_directory(kind: str) -> Path:
    return home_path().resolve() / "client-tools" / kind


def _managed_candidates(kind: str) -> Iterator[Path]:
    if package := package_for(kind):
        try:
            directory = managed_directory(kind)
            path = directory / package.files[0]
            if path.is_file() and path.resolve() == path:
                yield path
        except OSError:
            return


def executable(kind: str, override: str = "") -> str | None:
    if kind not in CLIENTS:
        raise ClientError("不支持的客户端。")
    candidates: list[Path] = []
    if override:
        path = Path(override).expanduser()
        if not path.is_absolute():
            raise ClientError("请填写客户端可执行文件的完整路径。")
        candidates.append(path)
    else:
        command = COMMANDS[kind]
        found = shutil.which(command)
        if found:
            candidates.append(Path(found))
        user = Path.home()
        if kind == "deepseek":
            from .client_harness import candidates as harness_candidates

            candidates.extend(harness_candidates())
        if sys.platform == "win32":
            local = Path(os.environ.get("LOCALAPPDATA", user / "AppData/Local"))
            candidates.extend(
                [
                    user / ".local/bin" / (command + ".exe"),
                    local / "ZoteroResearchAgent/client-tools" / (command + ".exe"),
                ]
            )
            if kind == "codex":
                candidates.extend(
                    sorted(
                        (local / "OpenAI/Codex/bin").glob("*/codex.exe"),
                        key=lambda p: p.stat().st_mtime,
                        reverse=True,
                    )
                )
            if kind == "antigravity":
                candidates.extend(
                    [
                        local / "agy/bin/agy.exe",
                        user / ".antigravity/bin/agy.exe",
                        local / "Programs/Antigravity/bin/agy.exe",
                    ]
                )
        else:
            candidates.extend(
                Path(base) / command
                for base in (
                    str(user / ".local/bin"),
                    str(user / ".antigravity/bin"),
                    "/opt/homebrew/bin",
                    "/usr/local/bin",
                    "/usr/bin",
                )
            )
            if kind == "codex":
                candidates.extend(
                    [
                        Path("/Applications/Codex.app/Contents/Resources/codex"),
                        Path("/Applications/ChatGPT.app/Contents/Resources/codex"),
                    ]
                )
    extra = _mac_fallbacks(kind) if sys.platform == "darwin" and not override else ()
    managed = _managed_candidates(kind) if not override else ()
    for path in chain(candidates, extra, managed):
        if path.is_file() and (
            (kind == "deepseek" and path.suffix == ".js" and shutil.which("node"))
            or (
                path.suffix.lower() == ".exe"
                if sys.platform == "win32"
                else os.access(path, os.X_OK)
            )
        ):
            return str(path.resolve())
    return None


def read(directory: Path) -> dict:
    path = directory / "clients.json"
    data = json.loads(path.read_text("utf-8")) if path.exists() else {}
    return {
        "default": data.get("default", "api"),
        "clients": {
            kind: {
                "enabled": True,
                "executable": "",
                "model": "",
                "effort": "",
                "permission_mode": "native"
                if kind in data.get("clients", {})
                else "ask",
                **data.get("clients", {}).get(kind, {}),
            }
            for kind in CLIENTS
        },
    }


def public(directory: Path) -> dict:
    data = read(directory)
    for kind, cfg in data["clients"].items():
        found = executable(kind, cfg["executable"])
        if not found and (hint := missing_hint(kind, cfg["executable"])):
            cfg["missing_hint"] = hint
        if not found and not cfg["executable"] and (package := package_for(kind)):
            cfg["install"] = {"version": package.version, "size": package.size}
        cfg.update(
            name=CLIENTS[kind],
            permission_modes=list(MODES),
            detected=found,
            installed=bool(found),
            login_supported=not is_harness_runtime(kind, found),
            model_options_supported=True,
        )
    return data


def is_harness_runtime(kind: str, command: str | None) -> bool:
    return kind == "deepseek" and Path(command or "").stem.startswith(
        "deepseek-harness-sdk-runtime-"
    )


def save(directory: Path, payload: dict) -> dict:
    default = payload.get("default", "api")
    if default not in {"api", *CLIENTS} or not isinstance(payload.get("clients"), dict):
        raise ClientError("客户端设置无效。")
    result: dict = {"default": default, "clients": {}}
    previous = read(directory)["clients"]
    for kind in CLIENTS:
        item = payload["clients"].get(kind, {})
        if not isinstance(item, dict) or type(item.get("enabled", True)) is not bool:
            raise ClientError("客户端启用选项无效。")
        cfg: dict = {"enabled": item.get("enabled", True)}
        # An older XPI may update model settings without sending this field.
        mode = item.get("permission_mode", previous[kind]["permission_mode"])
        if mode not in MODES + LEGACY_MODES:
            raise ClientError("客户端授权偏好无效。")
        cfg["permission_mode"] = mode
        for field, limit in (("executable", 2048), ("model", 180), ("effort", 64)):
            value = item.get(field, "")
            if (
                not isinstance(value, str)
                or len(value) > limit
                or any(ord(c) < 32 for c in value)
            ):
                raise ClientError("客户端路径或模型设置无效。")
            cfg[field] = value.strip()
        validate_selection(cfg["model"], cfg["effort"])
        if cfg["executable"] and not executable(kind, str(cfg["executable"])):
            raise ClientError(
                "未找到可执行文件，请选择客户端程序本身，不要填写命令行参数。"
            )
        if (
            mode == "full"
            and (
                previous[kind]["permission_mode"] != "full"
                or previous[kind]["executable"] != cfg["executable"]
            )
            and item.get("confirm_full_access") is not True
        ):
            raise ClientError("请在该客户端的工具授权设置中确认完全访问。")
        result["clients"][kind] = cfg
    if default != "api" and not result["clients"][default]["enabled"]:
        raise ClientError("默认客户端必须处于启用状态。")
    atomic_json(directory / "clients.json", result)
    return public(directory)


def validate_selection(model: str, effort: str) -> None:
    for value, limit in ((model, 180), (effort, 64)):
        if value and (
            len(value) > limit or not value.isprintable() or value.startswith("-")
        ):
            raise ClientError("客户端模型或推理强度无效。")
