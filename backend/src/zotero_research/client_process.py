"""Bounded UTF-8 subprocess transport for local agent clients."""

from contextlib import suppress
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
import time
from typing import Any, Callable

import psutil


class ClientError(ValueError):
    pass


class ClientCancelled(Exception):
    pass


def cancelled_request(message: dict) -> dict:
    if message.get("method") == "session/request_permission":
        return {"result": {"outcome": {"outcome": "cancelled"}}}
    return {"error": {"code": -32800, "message": "Turn ended"}}


def client_environment(executable: str = "") -> dict[str, str]:
    # Use the official client's own login. Backend API credentials must never
    # turn a subscription-client selection into an unrelated API request.
    excluded = {
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "OPENAI_BASE_URL",
        "ANTHROPIC_BASE_URL",
        "CLAUDECODE",
        "ELECTRON_RUN_AS_NODE",
    }
    return (
        {k: v for k, v in os.environ.items() if k not in excluded}
        | {
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
        }
        | (
            {"ELECTRON_RUN_AS_NODE": "1"}
            if Path(executable).stem == "DeepSeek Harness"
            else {}
        )
    )


class JsonProcess:
    def __init__(self, command: list[str], cwd: Path, cancelled: threading.Event):
        self.cancelled = cancelled
        self.messages: queue.Queue[dict[str, Any] | None] = queue.Queue(2048)
        self.counter = 0
        self.pending: dict[int, dict] = {}
        self.on_tick: Callable[[], None] | None = None
        self.notification: Callable[[dict], None] = lambda value: None
        self.server_request: Callable[[dict], dict] = lambda value: {
            "error": {"code": -32601, "message": "Unsupported client request"}
        }
        self.process = subprocess.Popen(
            command,
            cwd=cwd,
            env=client_environment(command[0]),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.identity = psutil.Process(self.process.pid)
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        assert self.process.stdout is not None
        try:
            while line := self.process.stdout.readline(4 * 1024 * 1024 + 1):
                if len(line) > 4 * 1024 * 1024:
                    break
                try:
                    value = json.loads(line)
                except (ValueError, UnicodeError):
                    break
                if not isinstance(value, dict):
                    break
                self.messages.put(value, timeout=2)
        except (OSError, queue.Full):
            pass
        finally:
            try:
                self.messages.put(None, timeout=1)
            except queue.Full:
                pass

    def send(self, value: dict):
        assert self.process.stdin is not None
        try:
            self.process.stdin.write(
                (json.dumps(value, ensure_ascii=False) + "\n").encode()
            )
            self.process.stdin.flush()
        except (OSError, ValueError):
            raise ClientError(
                "客户端连接已断开，请检查客户端登录状态后重试。"
            ) from None

    def receive(self, deadline: float) -> dict:
        while True:
            if self.cancelled.is_set():
                raise ClientCancelled()
            if self.on_tick:
                self.on_tick()
            if time.monotonic() >= deadline:
                raise ClientError("客户端等待超时，已结束本次任务；可以重试。")
            try:
                message = self.messages.get(timeout=0.1)
            except queue.Empty:
                continue
            if message is None:
                raise ClientError("客户端进程已退出，请检查登录、用量和客户端版本。")
            return message

    def dispatch(self, message: dict):
        if "method" in message:
            if "id" in message:
                reply = {"jsonrpc": "2.0", "id": message["id"]}
                try:
                    response = self.server_request(message)
                except (ClientCancelled, ClientError):
                    # Release a blocked approval before sending the interrupt.
                    with suppress(ClientError):
                        self.send({**reply, **cancelled_request(message)})
                    raise
                self.send({**reply, **response})
            else:
                self.notification(message)
        elif isinstance(message.get("id"), int):
            self.pending[message["id"]] = message

    def request(self, method: str, params: dict, timeout: float = 45) -> dict:
        self.counter += 1
        request_id = self.counter
        self.send(
            {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        )
        deadline = time.monotonic() + timeout
        while request_id not in self.pending:
            self.dispatch(self.receive(deadline))
        result = self.pending.pop(request_id)
        if "error" in result:
            # Upstream errors can contain tokens, private paths, or server bodies.
            error = result["error"]
            if (
                method in {"session/new", "session/load"}
                and isinstance(error, dict)
                and error.get("code") == -32000
                and error.get("message") == "Authentication required"
            ):
                raise ClientError("客户端需要授权，请先登录后再检查连接。")
            raise ClientError(
                "客户端拒绝了请求，请检查登录、用量、模型及会话是否仍然可用。"
            )
        value = result.get("result", {})
        return value if isinstance(value, dict) else {}

    def notify(self, method: str, params: dict):
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    def drain(self, finished: Callable[[dict], bool], timeout: float = 1.5):
        """Wait for a terminal event without running any further user work."""
        deadline = time.monotonic() + timeout
        while True:
            try:
                message = self.receive(deadline)
                if finished(message):
                    return True
                if "id" in message and "method" in message:
                    self.dispatch(message)
            except ClientError:
                return False

    def close(self):
        # Capture descendants while the owned parent is still alive. psutil's
        # identity checks prevent acting on a reused PID on either Windows/macOS.
        try:
            children = self.identity.children(recursive=True)
        except psutil.Error:
            children = []
        try:
            if self.process.stdin:
                self.process.stdin.close()
            self.process.wait(timeout=1.5)
        except (OSError, subprocess.TimeoutExpired):
            pass
        # A CLI can exit as soon as stdin closes while its tool hosts are still
        # releasing resources. Give those children their own grace period.
        if children:
            _, children = psutil.wait_procs(children, timeout=0.8)
        owned = [*reversed(children), self.identity]
        for process in owned:
            try:
                process.terminate()
            except psutil.Error:
                pass
        _, alive = psutil.wait_procs(owned, timeout=2)
        for process in alive:
            try:
                process.kill()
            except psutil.Error:
                pass
        self.reader.join(timeout=1)
        if self.process.stdout:
            self.process.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
