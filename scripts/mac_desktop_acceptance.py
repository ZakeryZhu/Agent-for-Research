"""Run explicitly from the desktop to test APIs unavailable inside an agent sandbox.

Only synthetic PDFs, a disposable Zotero profile, and a temporary Keychain item
are used. No user's library, cloud account, cookies, or API credentials are read.
"""

import base64
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
import uuid
import zipfile


def main(resources):
    from zotero_research.paths import home, atomic_json

    root = home() / "acceptance" / time.strftime("%Y%m%d-%H%M%S")
    root.mkdir(parents=True)
    report = {
        "checks": [],
        "machine": platform.machine(),
        "started": time.strftime("%Y-%m-%d %H:%M:%S"),
        "cloud_requests": 0,
    }
    output = root / "desktop-acceptance.json"

    def record(name, passed, **details):
        report["checks"].append({"name": name, "passed": bool(passed), **details})
        atomic_json(output, report)
        print(name, "PASS" if passed else "FAIL", details, flush=True)

    print("仅使用合成 PDF 和隔离 Zotero 文库；不调用云端模型。", flush=True)
    from zotero_research.settings import Vault

    namespace = "mac-acceptance-" + uuid.uuid4().hex
    vault = Vault(namespace)
    secret = uuid.uuid4().hex
    try:
        vault.put("roundtrip", secret)
        record("Keychain save and read", vault.get("roundtrip") == secret)
        script = 'import sys; from zotero_research.settings import Vault; print(Vault(sys.argv[1]).get("roundtrip")==sys.argv[2])'
        env = dict(os.environ, PYTHONPATH=str(resources / "backend/src"))
        child = subprocess.run(
            [sys.executable, "-c", script, namespace, secret],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        record(
            "Keychain read in a new process",
            child.returncode == 0 and child.stdout.strip() == "True",
        )
    except Exception as exc:
        record("Keychain", False, error_type=type(exc).__name__)
    finally:
        try:
            vault.clear("roundtrip")
            record(
                "Keychain delete",
                vault.get("roundtrip") is None and not vault.last_error,
            )
        except Exception as exc:
            record("Keychain delete", False, error_type=type(exc).__name__)
    fixtures = resources / "acceptance-fixtures"
    try:
        result = subprocess.run(
            [
                "/usr/bin/osascript",
                "-l",
                "JavaScript",
                str(resources / "plugin/shot-ocr-macos.js"),
            ],
            input=base64.b64encode((fixtures / "ocr.png").read_bytes()),
            capture_output=True,
            timeout=40,
        )
        ocr = json.loads(result.stdout)
        text = ocr.get("text", "")
        record(
            "Apple Vision Chinese and English crop OCR",
            ocr.get("ok")
            and "截图测试256" in "".join(text.split())
            and "Research evidence" in text,
            text=text,
        )
    except Exception as exc:
        record("Apple Vision crop OCR", False, error_type=type(exc).__name__)
    import torch

    report["torch"] = torch.__version__
    report["mps_available"] = torch.backends.mps.is_available()
    atomic_json(output, report)
    from rag_chunking.docling_parser import DoclingPdfParser
    from zotero_research.pdf_models import pdf_artifacts
    from zotero_research.pdf_pages import resources as ocr_resources

    for device in ("cpu", "mps"):
        if device == "mps" and not report["mps_available"]:
            record("MPS availability", False)
            continue
        try:
            parser = DoclingPdfParser(
                device=device, artifacts_path=pdf_artifacts(), ocr_files=ocr_resources()
            )
            for name in ("native-table", "scan"):
                start = time.monotonic()
                parsed = parser.parse(fixtures / (name + ".pdf"))
                text = parsed["markdown"]
                record(
                    device + " " + name + " PDF",
                    parsed["conversion_status"] == "success"
                    and "256" in text
                    and "128" in text
                    and "叙事时间" in text,
                    seconds=round(time.monotonic() - start, 2),
                    device=parsed["accelerator_device"],
                    markdown=text,
                )
        except Exception as exc:
            record(
                device + " PDF pipeline",
                False,
                error_type=type(exc).__name__,
                detail=str(exc)[:250],
            )
    try:
        project = root / "isolated-ui-project"
        with zipfile.ZipFile(resources / "acceptance-source.zip") as z:
            z.extractall(project)
        (project / "backend").mkdir()
        (project / "backend/src").symlink_to(
            resources / "backend/src", target_is_directory=True
        )
        env = dict(
            os.environ,
            PYTHONPATH=str(resources / "backend/src"),
            ZRA_UI_TEST_ROOT=str(root / "ui"),
        )
        with (root / "native-ui.log").open("wb") as log:
            child = subprocess.run(
                [sys.executable, str(project / "scripts/run_native_ui.py")],
                env=env,
                stdout=log,
                stderr=log,
                timeout=260,
            )
        last = root / "ui/ui-last-run.txt"
        ui = (
            json.loads((Path(last.read_text()) / "report.json").read_text())
            if last.exists()
            else {}
        )
        record(
            "Isolated Zotero real window and citation/capture UI",
            child.returncode == 0 and ui.get("phase") == "passed",
            checks=len(ui.get("checks", [])),
            phase=ui.get("phase"),
            error=ui.get("error"),
        )
    except Exception as exc:
        record("Isolated Zotero UI", False, error_type=type(exc).__name__)
    report["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    report["passed"] = all(c["passed"] for c in report["checks"])
    atomic_json(output, report)
    print("验收记录：" + str(output), flush=True)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]).resolve()))
