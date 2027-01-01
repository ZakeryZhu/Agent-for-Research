"""Launch official interactive sign-in flows without handling OAuth data."""

from dataclasses import dataclass
from pathlib import Path
import subprocess
import threading
import uuid

from .client_process import ClientError, client_environment
from .client_settings import executable, read
from .workbuddy import SignIn

LOGIN_ARGS = {
    "codex": ("login",),
    "claude": ("auth", "login"),
    "antigravity": ("acp", "--login"),
}


@dataclass
class Login:
    namespace: str
    id: str
    process: subprocess.Popen | SignIn
    timer: threading.Timer
    state: str = "pending"

    def status(self) -> dict:
        code = self.process.poll()
        if self.state == "pending" and code is not None:
            self.timer.cancel()
            self.state = "finished" if code == 0 else "failed"
        return {"id": self.id, "state": self.state}

    def stop(self, state: str) -> None:
        if self.status()["state"] != "pending":
            return
        self.timer.cancel()
        # Only stop the CLI we launched. The user's browser must stay open.
        self.process.terminate()
        try:
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.state = state


class ClientLogins:
    """Keep at most one browser sign-in per installed client across profiles."""

    def __init__(self):
        self.lock = threading.Lock()
        self.jobs: dict[str, Login] = {}

    def start(self, directory: Path, ns: str, kind: str) -> dict:
        if kind == "deepseek":
            command = executable(kind, read(directory)["clients"][kind]["executable"])
            if command and Path(command).stem == "DeepSeek Harness":
                try:
                    subprocess.Popen(
                        [command],
                        env=client_environment(),
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                except OSError:
                    raise ClientError("无法启动登录，请检查客户端安装。") from None
                return {"state": "opened", "id": ""}
            raise ClientError("请打开 DeepSeek Harness 完成登录，然后点击“保存”。")
        if kind not in LOGIN_ARGS and kind != "workbuddy":
            raise ClientError("不支持的客户端。")
        with self.lock:
            current = self.jobs.get(kind)
            if current and current.status()["state"] == "pending":
                if current.namespace != ns:
                    raise ClientError("另一个 Zotero 配置正在登录此客户端。")
                return current.status()
            command = executable(kind, read(directory)["clients"][kind]["executable"])
            if not command:
                raise ClientError("未找到客户端，请先安装或在高级设置中指定程序路径。")
            cwd = directory / "client-workspaces/check"
            try:
                cwd.mkdir(parents=True, exist_ok=True)
                process = (
                    SignIn(command, cwd)
                    if kind == "workbuddy"
                    else subprocess.Popen(
                        [command, *LOGIN_ARGS[kind]],
                        cwd=cwd,
                        env=client_environment(),
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                )
            except OSError:
                raise ClientError("无法启动登录，请检查客户端安装。") from None
            login_id = uuid.uuid4().hex
            timer = threading.Timer(300, self.expire, args=(kind, login_id))
            timer.daemon = True
            job = self.jobs[kind] = Login(ns, login_id, process, timer)
            timer.start()
            return job.status()

    def expire(self, kind: str, login_id: str) -> None:
        with self.lock:
            job = self.jobs.get(kind)
            if job and job.id == login_id:
                job.stop("expired")

    def status(self, ns: str, kind: str, login_id: str, *, cancel=False) -> dict:
        with self.lock:
            job = self.jobs.get(kind)
            if not job or job.namespace != ns or job.id != login_id:
                raise ClientError("登录已结束，请重新登录。")
            if cancel:
                job.stop("cancelled")
            return job.status()

    def busy(self) -> bool:
        with self.lock:
            return any(job.status()["state"] == "pending" for job in self.jobs.values())

    def close(self) -> None:
        with self.lock:
            for job in self.jobs.values():
                job.stop("cancelled")
