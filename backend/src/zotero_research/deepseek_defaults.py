"""Read the desktop profile's new-session setting, separately from a live DSH session."""

import os
from pathlib import Path
from threading import RLock
import hashlib
import json
import secrets

from .client_native import MODES
from .client_process import ClientError

MODES_DSH = MODES["deepseek"]
lock = RLock()
STALE = "DeepSeek 权限已在其他窗口更新，请刷新后重试。"


def home():
    return Path(os.environ.get("DSH_HOME") or Path.home() / ".dsh")


def profile():
    return home() / "profiles/desktop/cordis.patch.yml"


def supported(command):
    return (
        bool(command)
        and Path(command).stem.lower() in ("deepseek harness", "dsh", "bin")
        and profile().is_file()
    )


def _field(node, key):
    if not node or node.id != "mapping":
        return None
    pairs = [v for k, v in node.value if k.value == key]
    if len(pairs) > 1:
        raise ClientError("DeepSeek 权限配置包含重复项，请在客户端检查。")
    return pairs[0] if pairs else None


def _parse(text):
    # Compose rather than load. No JS tags or arbitrary YAML constructors run.
    import yaml

    try:
        root = yaml.compose(text, Loader=yaml.BaseLoader)
    except yaml.YAMLError:
        raise ClientError("无法读取 DeepSeek 的默认权限，请检查客户端配置。") from None
    if root and root.id != "sequence":
        raise ClientError("DeepSeek 配置格式不受支持。")
    matches = [
        node
        for node in (root.value if root else [])
        if getattr(_field(node, "id"), "value", None) == "permission"
    ]
    if len(matches) > 1:
        raise ClientError("DeepSeek 配置中存在多个权限定义。")
    cfg = _field(matches[0], "config") if matches else None
    field = _field(cfg, "defaultPreset")
    return root, cfg, field


def _state():
    p = profile()
    try:
        data = p.read_bytes()
        override = home() / "cordis.patch.yml"
        overlay = override.read_bytes() if override.is_file() else b""
        root, cfg, default = _parse(data.decode("utf8"))
        _, higher, value = _parse(overlay.decode("utf8"))
    except (OSError, UnicodeError):
        raise ClientError("无法访问 DeepSeek 权限配置。") from None
    node = value if higher is not None else default
    mode = (
        node.value if node else os.environ.get("DSH_PERMISSION_MODE", "workspace-write")
    )
    if mode not in MODES_DSH:
        raise ClientError("DeepSeek 当前使用自定义预设，请在客户端选择权限。")
    rev = hashlib.sha256(data + b"\0" + overlay + b"\0" + mode.encode()).hexdigest()
    return mode, rev, data, root, cfg, default, higher


def current():
    with lock:
        return _state()[:2]


def _modified(data, root, cfg, field, mode):
    text = data.decode("utf8")
    if field is not None:
        if field.id != "scalar" or field.start_mark.index >= field.end_mark.index:
            raise ClientError("请在 DeepSeek 的设置中更改默认权限。")
        start, end = field.start_mark.index, field.end_mark.index
        if text[start:end].strip("'\"") not in MODES_DSH:
            raise ClientError("请在 DeepSeek 的设置中更改此预设。")
        text = text[:start] + mode + text[end:]
    elif cfg is not None:
        if cfg.id != "mapping" or not cfg.value or cfg.flow_style:
            raise ClientError("请在 DeepSeek 的设置中更改此配置。")
        anchor = cfg.value[0][0].start_mark
        nl = "\r\n" if "\r\n" in text else "\n"
        text = (
            text[: anchor.index]
            + "defaultPreset: "
            + mode
            + nl
            + " " * anchor.column
            + text[anchor.index :]
        )
    else:
        # Cordis overlays replace the full config. Include the three stock
        # Desktop presets from dsh-base; the package alone has only two.
        import yaml

        row = {
            "id": "permission",
            "name": "@deepseek-ai/dsh-permission-presets",
            "config": {
                "presets": {
                    k: {
                        "sandbox": k,
                        "approval": "never" if k == "danger-full-access" else "ask",
                    }
                    for k in MODES_DSH
                },
                "defaultPreset": mode,
            },
        }
        if root and root.flow_style:
            pos = root.end_mark.index - 1
            text = (
                text[:pos] + (", " if root.value else "") + json.dumps(row) + text[pos:]
            )
        else:
            nl = "\r\n" if "\r\n" in text else "\n"
            if text and not text.endswith("\n"):
                text += nl
            text += yaml.safe_dump([row], sort_keys=False, line_break=nl)
    new = text.encode("utf8")
    if getattr(_parse(text)[2], "value", None) != mode:
        raise ClientError("DeepSeek 权限写入校验未通过。")
    return new


def _replace(data, original):
    p = profile()
    if p.is_symlink():
        p = p.resolve()
    temp = p.with_name(".afr-permission-" + secrets.token_hex(12) + ".tmp")
    try:
        with temp.open("xb") as out:
            os.chmod(temp, 0o600)
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        if p.read_bytes() != original:
            raise ClientError(STALE)
        os.replace(temp, p)
    finally:
        temp.unlink(missing_ok=True)


def update(mode, revision, confirmed):
    """Only called for a deliberate default change, never a model/settings refresh."""
    with lock:
        old, rev, data, root, cfg, field, higher = _state()
        if revision != rev:
            raise ClientError(STALE)
        if old == mode:
            return None
        if mode not in MODES_DSH:
            raise ClientError("请选择 DeepSeek 提供的权限。")
        if mode == "danger-full-access" and confirmed is not True:
            raise ClientError("请确认是否启用 DeepSeek 完全权限。")
        if higher is not None:
            raise ClientError("当前默认权限由 DeepSeek 的全局配置指定。")
        new = _modified(data, root, cfg, field, mode)
        _replace(new, data)
        try:
            if current()[0] != mode:
                raise ClientError(STALE)
        except BaseException:
            _replace(data, new)
            raise
        return (data, new)


def rollback(change):
    if change is not None:
        _replace(*change)
