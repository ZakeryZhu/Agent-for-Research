"""Exercise the actual packaged server, including a fresh-process SQLite restart."""

import argparse
import json
import os
import plistlib
from pathlib import Path
import subprocess
import time
import uuid
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, ProxyHandler

p = argparse.ArgumentParser()
p.add_argument("--app", required=True)
p.add_argument("--directory", required=True)
args = p.parse_args()
app = Path(args.app).resolve()
home = Path(args.directory).resolve() / uuid.uuid4().hex
home.mkdir(parents=True)
launcher = app / "Contents/MacOS/zra-launcher"
report = {"checks": [], "cloud_model_requests": 0}
process = None
endpoint = None
opener = build_opener(ProxyHandler({}))
namespace = "mac-portable-test"


def check(name, passed):
    report["checks"].append({"name": name, "passed": bool(passed)})
    if not passed:
        raise AssertionError(name)
    print(name + ": PASS", flush=True)


def call(path, method="GET", body=None, auth=True):
    headers = {"Content-Type": "application/json"}
    if auth:
        headers["Authorization"] = (
            "Bearer " + json.loads((home / "pairing.json").read_text())["token"]
        )
    request = Request(
        "http://127.0.0.1:" + str(endpoint["port"]) + path,
        method=method,
        headers=headers,
        data=json.dumps(body).encode() if body is not None else None,
    )
    with opener.open(request, timeout=10) as response:
        return json.load(response)


def start():
    global process, endpoint
    with (home / "backend.log").open("ab") as stream:
        process = subprocess.Popen(
            [str(launcher), "--foreground", "--no-browser-register"],
            env=dict(os.environ, ZRA_HOME=str(home), ZRA_PDF_DEVICE="cpu"),
            stdout=stream,
            stderr=stream,
        )
    for _ in range(120):
        if process.poll() is not None:
            raise RuntimeError("Packaged server exited")
        try:
            endpoint = json.loads((home / "endpoint.json").read_text())
            if endpoint["pid"] == process.pid and call("/v1/health")["protocol"] == 1:
                return
        except (OSError, ValueError, URLError):
            pass
        time.sleep(0.25)
    raise TimeoutError("Packaged server startup")


def stop():
    global process
    if process is not None:
        process.terminate()
        try:
            process.wait(15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        process = None


try:
    expected_version = plistlib.loads((app / "Contents/Info.plist").read_bytes())[
        "CFBundleShortVersionString"
    ]
    start()
    check(
        "packaged_arm64_server_starts",
        call("/v1/health")["version"] == expected_version,
    )
    rejected = False
    try:
        call("/v1/health", auth=False)
    except HTTPError as exc:
        rejected = exc.code == 401
    check("unauthenticated_request_rejected", rejected)
    cid = call("/v1/" + namespace + "/conversations", "POST")["id"]
    call(
        "/v1/" + namespace + "/conversations/" + cid,
        "PATCH",
        {"title": "Mac restart persistence · 中文"},
    )
    stop()
    check(
        "own_server_stops_and_removes_endpoint", not (home / "endpoint.json").exists()
    )
    start()
    rows = call("/v1/" + namespace + "/conversations")["conversations"]
    check(
        "conversation_survives_server_restart",
        any(
            r["id"] == cid and r["title"] == "Mac restart persistence · 中文"
            for r in rows
        ),
    )
    check(
        "isolated_data_directory",
        (home / "profiles" / namespace / "research.sqlite3").is_file(),
    )
    report["passed"] = True
except Exception as exc:
    report.update(passed=False, error=str(exc))
    raise
finally:
    stop()
    (home / "portable-smoke.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), "utf-8"
    )
    print(str(home / "portable-smoke.json"), flush=True)
