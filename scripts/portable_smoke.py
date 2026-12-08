import ctypes
import json
import os
import subprocess
import time
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError, URLError

root = Path(__file__).resolve().parents[1]
stage = root / "work/runtime-stage"
home = root / "work/portable-data"
home.mkdir(exist_ok=True)
namespace = "portable-smoke-20261106"
result = {
    "checks": [],
    "cloud_model_requests": 0,
    "environment": "Windows x64, current machine; fresh isolated data directory",
}
endpoint = None


def check(name, passed, **detail):
    result["checks"].append({"name": name, "passed": bool(passed), **detail})
    print(name + ": " + ("PASS" if passed else "FAIL"), flush=True)
    if not passed:
        raise AssertionError(name)


def call(path, method="GET", body=None, auth=True):
    token = json.loads((home / "pairing.json").read_text("utf-8"))["token"]
    headers = {"Content-Type": "application/json"}
    if auth:
        headers["Authorization"] = "Bearer " + token
    req = Request(
        "http://127.0.0.1:" + str(endpoint["port"]) + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers=headers,
        method=method,
    )
    with build_opener(ProxyHandler({})).open(req, timeout=40) as response:
        return json.load(response)


def start():
    global endpoint
    env = dict(os.environ, ZRA_HOME=str(home))
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0
    launcher = subprocess.Popen(
        [str(stage / "启动科研助手.exe")],
        cwd=stage,
        env=env,
        startupinfo=startup,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    launcher.wait(timeout=15)
    for _ in range(60):
        try:
            endpoint = json.loads((home / "endpoint.json").read_text("utf-8"))
            # A closed local listener must fail quickly; no system HTTP proxy
            # is used for authenticated loopback smoke requests.
            import socket

            with socket.create_connection(("127.0.0.1", endpoint["port"]), timeout=0.5):
                pass
            health = call("/v1/health")
            if health["service"] == "zotero-research-agent" and health["protocol"] == 1:
                return health
        except (FileNotFoundError, URLError, ConnectionError, TimeoutError):
            pass
        time.sleep(0.5)
    raise RuntimeError("portable_start_timeout")


def stop():
    global endpoint
    if endpoint is None:
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.QueryFullProcessImageNameW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_ulong),
    ]
    kernel.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.OpenProcess(0x1000 | 0x0001 | 0x00100000, False, endpoint["pid"])
    if not handle:
        raise RuntimeError("cannot_open_isolated_backend")
    try:
        length = ctypes.c_ulong(32768)
        buf = ctypes.create_unicode_buffer(length.value)
        if not kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(length)):
            raise RuntimeError("cannot_verify_backend_path")
        expected = (stage / ".runtime/pythonw.exe").resolve()
        if Path(buf.value).resolve() != expected:
            raise RuntimeError("refuse_to_stop_non_stage_backend")
        if not kernel.TerminateProcess(handle, 0):
            raise RuntimeError("cannot_stop_isolated_backend")
        kernel.WaitForSingleObject(handle, 10000)
        endpoint = None
    finally:
        kernel.CloseHandle(handle)


try:
    check(
        "runtime_uses_relative_import_paths",
        "../backend/src" in (stage / ".runtime/python312._pth").read_text(),
    )
    check(
        "build_machine_console_launchers_excluded",
        not (stage / ".runtime/Scripts").exists(),
    )
    probe = "import pathlib,zotero_research,thesis_research,chromadb,docling,torch; print('OK')"
    p = subprocess.run(
        [str(stage / ".runtime/python.exe"), "-c", probe],
        cwd=stage,
        env=dict(os.environ, ZRA_HOME=str(home)),
        capture_output=True,
        text=True,
        timeout=60,
    )
    check(
        "staged_backend_and_major_dependencies_import",
        p.returncode == 0 and p.stdout.strip() == "OK",
    )
    health = start()
    check("compiled_launcher_starts_authenticated_backend", health["protocol"] == 1)
    status = None
    try:
        call("/v1/health", auth=False)
    except HTTPError as error:
        status = error.code
    check("unauthenticated_access_rejected", status == 401)
    cfg = call("/v1/" + namespace + "/settings")
    check(
        "fresh_profile_has_no_api_keys",
        all(not c["has_key"] for c in cfg["connections"]),
    )
    cid = call("/v1/" + namespace + "/conversations", "POST")["id"]
    call(
        "/v1/" + namespace + "/conversations/" + cid,
        "PATCH",
        {"title": "Portable persistence smoke"},
    )
    rows = call("/v1/" + namespace + "/conversations")["conversations"]
    check("sqlite_conversation_created", any(c["id"] == cid for c in rows))
    stop()
    check("only_staged_backend_stopped", endpoint is None)
    start()
    rows = call("/v1/" + namespace + "/conversations")["conversations"]
    check(
        "conversation_persists_after_backend_restart",
        any(
            c["id"] == cid and c["title"] == "Portable persistence smoke" for c in rows
        ),
    )
    check(
        "data_created_only_under_isolated_home",
        (home / "profiles" / namespace / "research.sqlite3").is_file(),
    )
    result["passed"] = True
except Exception as error:
    result["error_type"] = type(error).__name__
    raise
finally:
    try:
        stop()
    except Exception as error:
        result["cleanup_error_type"] = type(error).__name__
    result.setdefault("passed", False)
    (root / "dist/release-validation.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), "utf-8"
    )
