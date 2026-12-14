"""Install only pinned, prebuilt client files on explicit user request."""

import hashlib
from pathlib import Path
import shutil
import tarfile
import tempfile
import threading
import time
from typing import IO
import zipfile

import httpx

from .client_packages import Package, package_for
from .client_process import ClientError
from .client_settings import CLIENTS, managed_directory, public

# Profiles share one client-tools directory. Never run two writers for a client.
_LOCKS = {kind: threading.Lock() for kind in CLIENTS}
_INVALID = "CLI 安装包校验失败，已停止安装。请重试或查看安装与登录说明。"


def _download(package: Package, archive: Path) -> None:
    digest = hashlib.sha512() if len(package.digest) == 128 else hashlib.sha256()
    deadline = time.monotonic() + 600
    with httpx.stream(
        "GET",
        package.url,
        headers={"Accept-Encoding": "identity"},
        follow_redirects=False,
        timeout=httpx.Timeout(45, connect=15),
    ) as response:
        response.raise_for_status()
        with archive.open("xb") as output:
            for chunk in response.iter_raw(256 * 1024):
                if time.monotonic() > deadline:
                    raise ClientError("CLI 下载超时，请检查网络后重试。")
                if output.tell() + len(chunk) > package.size:
                    raise ClientError(_INVALID)
                digest.update(chunk)
                output.write(chunk)
            if output.tell() != package.size or digest.hexdigest() != package.digest:
                raise ClientError(_INVALID)


def _copy(source: IO[bytes], dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("xb") as output:
        shutil.copyfileobj(source, output, length=256 * 1024)


def _unpack(package: Package, archive: Path, stage: Path) -> None:
    # Destination paths always come from the in-code allowlist, never the archive.
    if package.url.endswith(".exe"):
        archive.rename(stage / package.files[0])
    elif package.url.endswith(".whl"):
        with zipfile.ZipFile(archive) as wheel:
            for name in package.files:
                with wheel.open(package.prefix + name) as stream:
                    _copy(stream, stage / name)
    else:
        targets = {package.prefix + name: stage / name for name in package.files}
        with tarfile.open(archive, "r:gz") as bundle:
            for member in bundle:
                if member.name not in targets:
                    continue
                if not member.isfile():
                    raise ClientError(_INVALID)
                source = bundle.extractfile(member)
                if source is None:
                    raise ClientError(_INVALID)
                with source:
                    _copy(source, targets[member.name])
    for name in package.files:
        path = stage / name
        if not path.is_file() or not path.stat().st_size:
            raise ClientError(_INVALID)
        path.chmod(0o600 if path.suffix in {".json", ".md"} else 0o700)


def _current(directory: Path, kind: str) -> dict:
    cfg = public(directory)["clients"][kind]
    if cfg["executable"]:
        raise ClientError("已指定程序路径。请先清空路径并保存，再安装 CLI。")
    return cfg


def install(directory: Path, kind: str) -> dict:
    if kind not in CLIENTS:
        raise ClientError("不支持的客户端。")
    package = package_for(kind)
    if not package:
        raise ClientError("当前系统不支持一键安装，请查看安装与登录说明。")
    lock = _LOCKS[kind]
    if not lock.acquire(blocking=False):
        raise ClientError("正在安装此客户端，请稍后再检查连接。")
    try:
        current = _current(directory, kind)
        if current["installed"]:
            return current
        target = managed_directory(kind)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if (
            target.parent.resolve() != target.parent
            or target.exists()
            or target.is_symlink()
        ):
            raise ClientError(
                "CLI 安装目录已被占用，请检查程序路径或查看安装与登录说明。"
            )
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            archive = Path(tmp) / "download"
            stage = Path(tmp) / "stage"
            stage.mkdir(mode=0o700)
            _download(package, archive)
            _unpack(package, archive, stage)
            # Recheck after a long download in case another installation or
            # an explicit user choice became available in the meantime.
            current = _current(directory, kind)
            if current["installed"]:
                return current
            stage.rename(target)
        return public(directory)["clients"][kind]
    except httpx.HTTPError:
        raise ClientError(
            "无法下载官方 CLI，请检查网络后重试或查看安装与登录说明。"
        ) from None
    except (tarfile.TarError, zipfile.BadZipFile, KeyError, EOFError):
        raise ClientError(_INVALID) from None
    except OSError:
        raise ClientError("无法安装 CLI，请检查磁盘空间和目录权限后重试。") from None
    finally:
        lock.release()
