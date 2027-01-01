"""Start the WorkBuddy installation's own sandbox service for this CLI session."""

import json
from pathlib import Path
import subprocess
import sys
import time
import uuid

from .client_process import ClientError
from .workbuddy_install import _versions


def prepare(args, env, mode):
    if sys.platform != "win32" or mode != "default-sandbox":
        return None
    vendor = Path(args[1]).parents[1] / "vendor" / "sandbox"
    center = next(
        (
            path / "sandbox-center.exe"
            for path in _versions(vendor)
            if (path / "sandbox-center.exe").is_file()
            and (path / "sandbox-cli.exe").is_file()
        ),
        None,
    )
    if center is None:
        raise ClientError("找不到 WorkBuddy 原生沙箱组件，请更新 WorkBuddy。")
    env["SANDBOX_CENTER_IPC_ADDRESS"] = (
        r"\\.\pipe\WorkBuddy_SandboxCenter_" + uuid.uuid4().hex
    )
    env["CODEBUDDY_SANDBOX_CENTER_START_MODE"] = "connect-only"
    args.extend(["--settings", json.dumps({"sandbox": {"enabled": True}})])
    return center


def start(center, env, account):
    if sys.platform != "win32":
        raise ClientError("WorkBuddy 原生沙箱仅供 Windows 使用。")
    import ctypes

    uid = account.get("uid")
    if not uid:
        raise ClientError("WorkBuddy 登录信息不完整，无法启动原生沙箱。")
    pipe = env["SANDBOX_CENTER_IPC_ADDRESS"]
    home = env["WORKBUDDY_CONFIG_DIR"]
    cfg = dict(
        appHome=home, ipcAddress=pipe, cipher=dict(detectMaxFileSizeBytes=1048576)
    )
    child = subprocess.Popen(
        [str(center), "--config", json.dumps(cfg), "--app_home", home],
        cwd=center.parent,
        env={**env, "SANDBOX_CENTER_UID": str(uid)},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    wait = ctypes.windll.kernel32.WaitNamedPipeW
    until = time.monotonic() + 10
    while child.poll() is None and time.monotonic() < until:
        if wait(pipe, 100):
            return child
        time.sleep(0.05)
    stop(child)
    raise ClientError("WorkBuddy 原生安全沙箱未启动。")


def stop(child):
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(3)
        except subprocess.TimeoutExpired:
            child.kill()
