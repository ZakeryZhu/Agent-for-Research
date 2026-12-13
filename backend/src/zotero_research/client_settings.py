"""Client discovery and per-profile preferences; never reads login secrets."""

import json
import os
from pathlib import Path
import shutil
import sys

from .paths import atomic_json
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
    for path in candidates:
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
                **data.get("clients", {}).get(kind, {}),
            }
            for kind in CLIENTS
        },
    }


def public(directory: Path) -> dict:
    data = read(directory)
    for kind, cfg in data["clients"].items():
        found = executable(kind, cfg["executable"])
        cfg.update(
            name=CLIENTS[kind],
            detected=found,
            installed=bool(found),
            login_supported=True,
            model_options_supported=True,
        )
    return data


def save(directory: Path, payload: dict) -> dict:
    default = payload.get("default", "api")
    if default not in {"api", *CLIENTS} or not isinstance(payload.get("clients"), dict):
        raise ClientError("客户端设置无效。")
    result: dict = {"default": default, "clients": {}}
    for kind in CLIENTS:
        item = payload["clients"].get(kind, {})
        if not isinstance(item, dict) or type(item.get("enabled", True)) is not bool:
            raise ClientError("客户端启用选项无效。")
        cfg: dict = {"enabled": item.get("enabled", True)}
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
