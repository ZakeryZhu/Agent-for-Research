"""Exercise the actual pipe transport and owned-process cleanup on every OS."""

import sys
import threading
import time

import psutil
import pytest

from zotero_research.client_process import (
    ClientCancelled,
    ClientError,
    JsonProcess,
    client_environment,
)


def test_rpc_unicode_interleaved_server_requests_and_shutdown(tmp_path):
    script = """import json,sys
r=json.loads(sys.stdin.buffer.readline())
print(json.dumps({"method":"progress","params":{"text":"中文"}}),flush=True)
print(json.dumps({"id":99,"method":"write_file","params":{}}),flush=True)
denied=json.loads(sys.stdin.buffer.readline())
assert denied["error"]["code"]==-32601
print(json.dumps({"id":r["id"],"result":{"echo":r["params"]}}),flush=True)
sys.stdin.buffer.read()
"""
    seen = []
    with JsonProcess(
        [sys.executable, "-u", "-c", script], tmp_path, threading.Event()
    ) as process:
        process.notification = seen.append
        assert process.request("echo", {"value": "你好"}) == {"echo": {"value": "你好"}}
        assert seen[0]["params"]["text"] == "中文"
    assert process.process.poll() is not None
    assert not process.reader.is_alive()


@pytest.mark.parametrize(
    "output",
    ["not-json", "[]", '"x"', "x" * (4 * 1024 * 1024 + 1)],
    ids=["malformed", "array", "scalar", "oversize"],
)
def test_invalid_output_fails_bounded(tmp_path, output):
    fixture = tmp_path / "wire.bin"
    fixture.write_bytes((output + "\n").encode())
    with JsonProcess(
        [
            sys.executable,
            "-u",
            "-c",
            "import sys;sys.stdout.buffer.write(open(sys.argv[1],'rb').read())",
            str(fixture),
        ],
        tmp_path,
        threading.Event(),
    ) as process:
        with pytest.raises(ClientError):
            process.receive(time.monotonic() + 10)


def test_cancel_kills_only_owned_process_tree(tmp_path):
    script = "import subprocess,sys,json,time;p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);print(json.dumps({'child':p.pid}),flush=True);time.sleep(60)"
    cancel = threading.Event()
    with JsonProcess([sys.executable, "-u", "-c", script], tmp_path, cancel) as process:
        child = psutil.Process(process.receive(time.monotonic() + 10)["child"])
        cancel.set()
        with pytest.raises(ClientCancelled):
            process.receive(time.monotonic() + 10)
    assert process.process.poll() is not None
    assert not child.is_running() or child.status() == psutil.STATUS_ZOMBIE
    assert psutil.Process().is_running()


def test_request_timeout_and_upstream_errors_do_not_leak_secrets(tmp_path):
    with JsonProcess(
        [sys.executable, "-c", "import time;time.sleep(60)"],
        tmp_path,
        threading.Event(),
    ) as process:
        with pytest.raises(ClientError, match="超时"):
            process.request("never", {}, timeout=0.1)
    script = "import json,sys;r=json.loads(sys.stdin.buffer.readline());print(json.dumps({'id':r['id'],'error':{'code':9,'message':'secret-token'}}),flush=True)"
    with JsonProcess(
        [sys.executable, "-u", "-c", script], tmp_path, threading.Event()
    ) as process:
        with pytest.raises(ClientError) as caught:
            process.request("fail", {})
        assert "secret-token" not in str(caught.value)


def test_backend_credentials_are_not_forwarded(monkeypatch):
    for key in (
        "OPENAI_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
    ):
        monkeypatch.setenv(key, "private")
    monkeypatch.setenv("PATH", "ordinary-path")
    env = client_environment()
    assert "private" not in env.values()
    assert env["PATH"] == "ordinary-path"
    assert env["PYTHONIOENCODING"] == "utf-8"
