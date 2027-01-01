"""Real loopback processes hand over the service lock without losing a profile."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

import pytest
import zotero_research


def test_process_handover_preserves_token_and_chat(tmp_path):
    opener = build_opener(ProxyHandler({}))
    processes = []
    endpoint = tmp_path / "endpoint.json"
    pairing = tmp_path / "pairing.json"
    namespace = "upgrade-process-check"

    def request(path, body=None):
        address = json.loads(endpoint.read_text("utf8"))
        token = json.loads(pairing.read_text("utf8"))["token"]
        req = Request(
            f"http://127.0.0.1:{address['port']}" + path,
            data=json.dumps(body).encode() if body is not None else None,
            headers={
                "Authorization": "Bearer " + token,
                "Content-Type": "application/json",
            },
        )
        with opener.open(req, timeout=60) as response:
            return json.load(response)

    def launch(version):
        # Only the declared version changes; run the same production launcher.
        code = "import sys;sys.path.insert(0,sys.argv[1]);import zotero_research;zotero_research.VERSION=sys.argv[2];from zotero_research.launcher import main;main()"
        process = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-X",
                "utf8",
                "-c",
                code,
                str(Path(zotero_research.__file__).parent.parent),
                version,
            ],
            env={**os.environ, "ZRA_HOME": str(tmp_path)},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        processes.append(process)
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise AssertionError("Isolated runtime exited before startup")
            try:
                if request("/v1/health")["version"] == version:
                    return process
            except (OSError, ValueError, URLError):
                pass
            time.sleep(0.1)
        raise TimeoutError("Isolated runtime did not start")

    try:
        old = launch("0.3.61")
        original_token = pairing.read_bytes()
        request(f"/v1/{namespace}/lifecycle", {"client_id": "one", "state": "active"})
        conversation = request(f"/v1/{namespace}/conversations", {})["id"]
        expected = request(f"/v1/{namespace}/conversations")
        upgrade = {"expected_version": "0.3.61", "target_version": "0.3.62"}
        with pytest.raises(HTTPError) as rejected:
            request("/v1/update/prepare", upgrade)
        with rejected.value as response:
            assert response.code == 409 and old.poll() is None
        request(f"/v1/{namespace}/lifecycle", {"client_id": "one", "state": "closing"})
        assert request("/v1/update/prepare", upgrade)["state"] == "stopping"
        assert old.wait(30) == 0
        assert not endpoint.exists()
        new = launch("0.3.62")
        assert new.pid != old.pid and pairing.read_bytes() == original_token
        assert request(f"/v1/{namespace}/conversations") == expected
        assert any(row["id"] == conversation for row in expected["conversations"])
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(20)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
