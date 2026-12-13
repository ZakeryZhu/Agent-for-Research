"""Verify the final Windows release archive, then launch it with isolated data.

Run on a disposable Windows runner. It uses the actual compiled launcher and
portable Python, without a user's Zotero library, browser profile or model keys.
"""

import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import zipfile
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, ProxyHandler


def string_pin(block, name):
    matches = re.findall(r"\b" + re.escape(name) + r"\s*:\s*'([^']+)'", block)
    if len(matches) != 1:
        raise ValueError("Installer pin missing or duplicated: " + name)
    return matches[0]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", required=True)
    args = parser.parse_args()
    if os.name != "nt":
        raise RuntimeError("Run this packaged-launcher check on Windows")
    root = Path(__file__).resolve().parents[1]
    archive = Path(args.archive).resolve()
    versions = json.loads((root / "versions.json").read_text(encoding="utf-8"))
    installer = (root / "plugin/runtime-installer.js").read_text(encoding="utf-8")
    pins = re.search(r"    win: \{(.*?)\n    \}", installer, re.S)[1]
    pinned = lambda name: string_pin(pins, name)
    digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    checks = []

    def check(name, passed):
        checks.append({"name": name, "passed": bool(passed)})
        print(name + (": PASS" if passed else ": FAIL"), flush=True)
        if not passed:
            raise AssertionError(name)

    check(
        "published_archive_matches_installer_pin",
        archive.name == pinned("asset")
        and digest(archive) == pinned("sha256")
        and archive.stat().st_size == int(re.search(r"\bsize: (\d+)", pins)[1]),
    )
    report = root / "work/release-windows-validation.json"
    with tempfile.TemporaryDirectory(prefix="zra-") as directory:
        temp = Path(directory)
        runtimes = temp / "用户's Agent" / "runtimes"
        system_directory = Path(os.environ["SystemRoot"]) / "System32"
        plan = json.loads(
            subprocess.check_output(
                [
                    "node",
                    str(root / "scripts/managed_runtime_checks.cjs"),
                    "--unpack-command",
                    str(archive),
                    str(runtimes),
                    str(system_directory),
                ],
                encoding="utf-8",
            )
        )
        check(
            "production_windows_extractor_selected",
            Path(plan["command"])
            == system_directory / "WindowsPowerShell/v1.0/powershell.exe",
        )
        extraction = Path(plan["stage"])
        assert extraction.parent == runtimes
        with zipfile.ZipFile(archive) as bundle:
            # Model a standard Windows profile even on a short CI runner path.
            root_dir = (
                Path("C:/Users")
                / ("u" * 20)
                / "AppData/Local/ZoteroResearchAgent/runtimes"
            )
            check(
                "windows_staging_paths_fit_legacy_limits",
                all(
                    len(str(root_dir / extraction.name / name).encode("utf-16-le")) // 2
                    < 260
                    for name in bundle.namelist()
                ),
            )
        extraction.mkdir(parents=True)
        subprocess.run([plan["command"], *plan["arguments"]], check=True, timeout=180)
        stage = extraction / pinned("payload")
        manifest_path = stage / "runtime-manifest.json"
        check(
            "extracted_manifest_and_launcher_match_installer",
            digest(manifest_path) == pinned("manifestHash")
            and digest(stage / "启动科研助手.exe") == pinned("launcherHash"),
        )
        for relative, expected in json.loads(
            manifest_path.read_text(encoding="utf-8")
        ).items():
            path = (stage / relative).resolve()
            if not path.is_relative_to(stage.resolve()) or digest(path) != expected:
                raise AssertionError("Packaged file integrity: " + relative)
        check("all_packaged_manifest_files_verified", True)
        check(
            "packaged_versions_match_checkout",
            json.loads((stage / "versions.json").read_text(encoding="utf-8"))
            == versions,
        )
        tracked = (
            subprocess.check_output(
                ["git", "ls-files", "-z", "--", "backend/src", "browser-extension"],
                cwd=root,
            )
            .decode("utf-8")
            .split("\0")
        )
        for name in filter(None, tracked):
            relative = Path(name)
            expected, actual = (
                (root / relative).read_bytes(),
                (stage / relative).read_bytes(),
            )
            try:
                equal = expected.decode("utf-8").replace("\r\n", "\n") == actual.decode(
                    "utf-8"
                ).replace("\r\n", "\n")
            except UnicodeDecodeError:
                equal = expected == actual
            if not equal:
                raise AssertionError(
                    "Archive does not contain current application source: " + name
                )
        check("packaged_application_and_extension_match_release_source", True)
        installed = temp / "installed" / versions["backend"]
        installed.parent.mkdir()
        stage.rename(installed)
        stage = installed
        data = temp / "isolated-profile"
        data.mkdir()
        env = dict(os.environ, ZRA_HOME=str(data), ZRA_PDF_DEVICE="cpu")
        probe = subprocess.run(
            [
                str(stage / ".runtime/python.exe"),
                "-c",
                "import chromadb,pypdfium2,keyring,cryptography; from zotero_research import VERSION; "
                "from io import BytesIO; from pypdf import PdfWriter,PdfReader; "
                'w=PdfWriter(); w.add_blank_page(100,100); w.encrypt("",algorithm="AES-256"); '
                "b=BytesIO(); w.write(b); r=PdfReader(b); out=PdfWriter(); out.add_page(r.pages[0]); "
                "out.write(BytesIO()); print(VERSION)",
            ],
            cwd=stage,
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
        )
        check(
            "packaged_python_and_base_dependencies_import",
            probe.returncode == 0 and probe.stdout.strip() == versions["backend"],
        )
        opener = build_opener(ProxyHandler({}))
        endpoint = None
        namespace = "release-portable-check"

        def call(path, method="GET", body=None, auth=True, timeout=10):
            headers = {"Content-Type": "application/json"}
            if auth:
                headers["Authorization"] = (
                    "Bearer "
                    + json.loads((data / "pairing.json").read_text(encoding="utf-8"))[
                        "token"
                    ]
                )
            request = Request(
                "http://127.0.0.1:" + str(endpoint["port"]) + path,
                headers=headers,
                method=method,
                data=json.dumps(body).encode() if body is not None else None,
            )
            with opener.open(request, timeout=timeout) as response:
                return json.load(response)

        def start():
            nonlocal endpoint
            subprocess.run(
                [str(stage / "启动科研助手.exe")],
                cwd=stage,
                env=env,
                timeout=20,
                creationflags=subprocess.CREATE_NO_WINDOW,
                check=True,
            )
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                try:
                    endpoint = json.loads(
                        (data / "endpoint.json").read_text(encoding="utf-8")
                    )
                    if call("/v1/health", timeout=2)["version"] == versions["backend"]:
                        current = json.loads(
                            (data / "endpoint.json").read_text(encoding="utf-8")
                        )
                        if current == endpoint:
                            return
                except (OSError, ValueError, URLError):
                    pass
                time.sleep(0.5)
            raise TimeoutError("Final packaged server did not start")

        def stop():
            nonlocal endpoint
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
            handle = kernel.OpenProcess(
                0x1000 | 0x0001 | 0x00100000, False, endpoint["pid"]
            )
            if not handle:
                raise RuntimeError("Cannot identify the isolated server")
            try:
                length = ctypes.c_ulong(32768)
                executable = ctypes.create_unicode_buffer(length.value)
                if not kernel.QueryFullProcessImageNameW(
                    handle, 0, executable, ctypes.byref(length)
                ):
                    raise RuntimeError("Cannot verify isolated server path")
                if (
                    Path(executable.value).resolve()
                    != (stage / ".runtime/pythonw.exe").resolve()
                ):
                    raise RuntimeError("Refusing to stop a server outside this test")
                if not kernel.TerminateProcess(handle, 0):
                    raise RuntimeError("Cannot stop isolated server")
                if kernel.WaitForSingleObject(handle, 10000) != 0:
                    raise TimeoutError("Isolated server did not exit")
                endpoint_file = data / "endpoint.json"
                if endpoint_file.exists():
                    current = json.loads(endpoint_file.read_text(encoding="utf-8"))
                    if current["pid"] == endpoint["pid"]:
                        endpoint_file.unlink()
                endpoint = None
            finally:
                kernel.CloseHandle(handle)

        try:
            start()
            check("compiled_launcher_starts_final_backend", True)
            rejected = False
            try:
                call("/v1/health", auth=False)
            except HTTPError as error:
                rejected = error.code == 401
            check("unauthenticated_requests_rejected", rejected)
            # Like the client, allow profile database/index initialization to
            # outlive the short health-request deadline, with a bounded CI wait.
            began = time.monotonic()
            settings = call("/v1/" + namespace + "/settings", timeout=120)
            print(
                "cold_profile_initialization_seconds: "
                + str(round(time.monotonic() - began, 2)),
                flush=True,
            )
            check(
                "fresh_profile_has_no_model_credentials",
                all(not c["has_key"] for c in settings["connections"]),
            )
            cid = call("/v1/" + namespace + "/conversations", "POST")["id"]
            call(
                "/v1/" + namespace + "/conversations/" + cid,
                "PATCH",
                {"title": "Release persistence · 中文"},
            )
            stop()
            check(
                "stopped_process_endpoint_removed",
                not (data / "endpoint.json").exists(),
            )
            start()
            conversations = call("/v1/" + namespace + "/conversations", timeout=120)[
                "conversations"
            ]
            check(
                "conversation_persists_across_packaged_server_restart",
                any(
                    c["id"] == cid and c["title"] == "Release persistence · 中文"
                    for c in conversations
                ),
            )
            check(
                "data_is_isolated_from_user_profile",
                (data / "profiles" / namespace / "research.sqlite3").is_file(),
            )
        finally:
            stop()
        check(
            "isolated_server_stops_cleanly",
            endpoint is None and not (data / "endpoint.json").exists(),
        )
    report.parent.mkdir(exist_ok=True)
    report.write_text(
        json.dumps(
            {"passed": True, "checks": checks, "cloud_model_requests": 0}, indent=2
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
