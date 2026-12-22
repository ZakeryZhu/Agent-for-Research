import os
import re
import sys
from pathlib import Path


def default_home() -> Path:
    if sys.platform == "linux":
        base = Path(os.environ.get("XDG_DATA_HOME", ""))
        if not base.is_absolute():
            base = Path.home() / ".local" / "share"
        return base / "ZoteroResearchAgent"
    return (
        Path.home() / "Library" / "Application Support"
        if sys.platform == "darwin"
        else Path(os.environ.get("LOCALAPPDATA", Path.home()))
    ) / "ZoteroResearchAgent"


def home_path() -> Path:
    """Locate the data directory without creating it or changing permissions."""
    return Path(os.environ.get("ZRA_HOME") or default_home()).expanduser()


def home() -> Path:
    root = home_path()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        root.chmod(0o700)
    return root.resolve()


def validate_namespace(namespace: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9-]{8,80}", namespace):
        raise ValueError("invalid_profile_namespace")
    return namespace


def profile(namespace: str) -> Path:
    validate_namespace(namespace)
    path = home() / "profiles" / namespace
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def atomic_json(path, value):
    import json
    from uuid import uuid4

    path = Path(path)
    tmp = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        with os.fdopen(
            os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
            "w",
            encoding="utf-8",
        ) as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
