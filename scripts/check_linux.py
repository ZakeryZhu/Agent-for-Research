"""Verify the Linux runtime in a fresh home with no login or user library."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
from urllib.request import ProxyHandler, Request, build_opener


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(directory, version):
    name = f"Agent-for-Research-{version}-Linux-x86_64"
    pin = json.loads((directory / "linux-pins.json").read_text("utf8"))
    archive = directory / (name + ".tar.gz")
    if not (
        pin["payload"] == name
        and pin["asset"] == archive.name
        and pin["size"] == archive.stat().st_size
        and pin["sha256"] == digest(archive)
        and pin["manifest"] == ["runtime.sha256"]
        and pin["launcher"] == ["zra-launcher"]
    ):
        raise ValueError("Unexpected Linux runtime")
    return pin


def smoke(directory, version):
    if sys.platform != "linux" or platform.machine() != "x86_64" or os.getuid() == 0:
        raise RuntimeError("Use a regular Linux x86-64 account")
    pin = verify(directory, version)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        seen = set()
        with tarfile.open(directory / pin["asset"], "r:gz") as tar:
            for entry in tar:
                if (
                    not entry.isfile()
                    or not entry.name.startswith(pin["payload"] + "/")
                    or ".." in Path(entry.name).parts
                    or entry.name in seen
                ):
                    raise ValueError("Unsafe Linux archive entry")
                seen.add(entry.name)
                tar.extract(entry, root, filter="data")
        bundle = root / pin["payload"]
        launcher = bundle / "zra-launcher"
        if (
            digest(launcher) != pin["launcherHash"]
            or digest(bundle / "runtime.sha256") != pin["manifestHash"]
            or json.loads((bundle / "versions.json").read_text())["backend"] != version
        ):
            raise ValueError("Linux launcher, version or integrity manifest mismatch")
        desktop = root / "Temporary home"
        desktop.mkdir()
        data = desktop / ".local/share/ZoteroResearchAgent"
        env = dict(
            HOME=str(desktop),
            PATH="/usr/bin:/bin",
            LANG="C.UTF-8",
            OMP_NUM_THREADS="1",
            OPENBLAS_NUM_THREADS="1",
            DBUS_SESSION_BUS_ADDRESS="unix:path=" + str(root / "no-session-bus"),
        )
        subprocess.run([str(launcher)], env=env, check=True, timeout=30)
        pid = None
        try:
            for _ in range(150):
                if (data / "endpoint.json").exists():
                    break
                time.sleep(0.1)
            endpoint = json.loads((data / "endpoint.json").read_text())
            if (
                Path("/proc", str(endpoint["pid"]), "exe").resolve()
                != (bundle / "python/bin/python3.12").resolve()
            ):
                raise RuntimeError("Unexpected interpreter")
            pid = endpoint["pid"]
            base = "http://127.0.0.1:" + str(int(endpoint["port"]))
            token = json.loads((data / "pairing.json").read_text())["token"]
            opener = build_opener(ProxyHandler({}))

            def read(route):
                req = Request(
                    base + route, headers={"Authorization": "Bearer " + token}
                )
                with opener.open(req, timeout=20) as response:
                    return json.load(response)

            for _ in range(80):
                try:
                    health = read("/v1/health")
                    break
                except OSError:
                    time.sleep(0.25)
            else:
                raise RuntimeError("Linux backend did not answer")
            if (
                health["version"] != version
                or read("/v1/smoke-linux/settings")["connections"]
            ):
                raise RuntimeError("Unexpected first-run state")
            print(
                "PASS Linux runtime", version, len(seen), "files, startup and settings"
            )
        finally:
            if (
                pid
                and Path("/proc", str(pid), "exe").resolve()
                == (bundle / "python/bin/python3.12").resolve()
            ):
                os.kill(pid, signal.SIGTERM)
                for _ in range(60):
                    if not (data / "endpoint.json").exists():
                        break
                    time.sleep(0.1)


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--dist", type=Path, default=Path("dist"))
    args.add_argument("--version", default=None)
    options = args.parse_args()
    smoke(
        options.dist,
        options.version or json.loads(Path("versions.json").read_text())["backend"],
    )
