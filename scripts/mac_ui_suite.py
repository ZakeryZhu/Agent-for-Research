"""Run the existing UI suites in separate disposable, local-fixture Zotero profiles."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time

root = Path(__file__).resolve().parents[1]
directory = Path(os.environ["ZRA_UI_TEST_ROOT"]) / (
    "suite-" + time.strftime("%Y%m%d-%H%M%S")
)
directory.mkdir(parents=True)
report = {
    "started": time.strftime("%Y-%m-%d %H:%M:%S"),
    "live_cloud_requests": 0,
    "suites": [],
}
for name in (
    "native",
    "composer",
    "review",
    "navigation",
    "browser",
    "chat_controls",
    "cache",
    "tinyfish",
    "sync",
):
    env = {
        k: v
        for k, v in os.environ.items()
        if not (k.startswith("ZRA_") and k.endswith("_UI_ONLY"))
    }
    env["ZRA_UI_TEST_ROOT"] = str(directory / name)
    if name != "native":
        env["ZRA_" + name.upper() + "_UI_ONLY"] = "1"
    print("正在测试：" + name, flush=True)
    with (directory / (name + ".log")).open("wb") as stream:
        process = subprocess.run(
            [sys.executable, str(root / "scripts/run_native_ui.py")],
            env=env,
            stdout=stream,
            stderr=subprocess.STDOUT,
        )
    entry = {"name": name, "exit_code": process.returncode}
    try:
        run = Path((directory / name / "ui-last-run.txt").read_text("utf-8"))
        data = json.loads((run / "report.json").read_text("utf-8"))
        entry.update(
            directory=str(run),
            phase=data["phase"],
            passed=sum(c["ok"] for c in data["checks"]),
            checks=len(data["checks"]),
            error=data.get("error"),
        )
    except (OSError, ValueError, KeyError) as exc:
        entry["error"] = str(exc)
    report["suites"].append(entry)
    (directory / "suite-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), "utf-8"
    )
    print(
        name
        + ": "
        + str(entry.get("phase", "failed"))
        + "，通过 "
        + str(entry.get("passed", 0))
        + " 项",
        flush=True,
    )
report["passed"] = all(
    x["exit_code"] == 0 and x.get("phase") == "passed" for x in report["suites"]
)
(directory / "suite-report.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2), "utf-8"
)
print("报告：" + str(directory / "suite-report.json"), flush=True)
sys.exit(0 if report["passed"] else 1)
