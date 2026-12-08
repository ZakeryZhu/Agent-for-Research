"""Double-click entry point for the user's local research UI."""

from __future__ import annotations

import ctypes
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path


URL = "http://127.0.0.1:7860/"
PROJECT_ROOT = Path(__file__).resolve().parents[2]
PAGE_TITLE = "博士论文agent"


def server_state() -> str:
    try:
        with urllib.request.urlopen(URL, timeout=2) as response:
            page = response.read(120_000).decode("utf-8", errors="replace")
            return (
                "ours" if response.status == 200 and PAGE_TITLE in page else "occupied"
            )
    except urllib.error.HTTPError:
        return "occupied"
    except (urllib.error.URLError, TimeoutError, ConnectionError):
        return "down"


def alert(message: str) -> None:
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(0, message, PAGE_TITLE, 0x10)
    else:
        print(message, file=sys.stderr)


def main() -> int:
    state = server_state()
    if state == "occupied":
        alert("本机 7860 端口已被其他服务占用。请关闭占用该端口的程序后重试。")
        return 1
    if state == "down":
        try:
            process = subprocess.Popen(
                [sys.executable, "-m", "thesis_research.serve"],
                cwd=PROJECT_ROOT,
                creationflags=subprocess.CREATE_NO_WINDOW
                if sys.platform == "win32"
                else 0,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )
        except OSError:
            alert(
                "无法启动研究系统。请检查 Python 虚拟环境是否仍在 D:\\RAGDev\\docling-py312。"
            )
            return 1
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            state = server_state()
            if state == "ours":
                break
            if state == "occupied" or process.poll() is not None:
                alert(
                    "研究系统启动失败，或 7860 端口已被占用。请查看项目 README 中的命令行启动方法。"
                )
                return 1
            time.sleep(0.5)
        else:
            alert("研究系统启动超时。请查看项目 README 中的命令行启动方法。")
            return 1
    webbrowser.open(URL, new=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
