"""Run the same development checks locally and in CI, without shell expansion."""

import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", choices=("static", "tests"))
    args = parser.parse_args()
    commands = []
    if args.only != "tests":
        commands.extend(
            [
                [sys.executable, "scripts/check_architecture.py"],
                ["node", "scripts/check_js_architecture.mjs"],
                [sys.executable, "scripts/check_unused.py"],
                [
                    "node",
                    "node_modules/knip/bin/knip.js",
                    "--config",
                    "knip.config.mjs",
                    "--no-progress",
                ],
                [sys.executable, "scripts/check_format.py"],
                [
                    sys.executable,
                    "-m",
                    "ruff",
                    "check",
                    "backend/src",
                    "tests",
                    "scripts",
                ],
                *[
                    [
                        "node",
                        "node_modules/pyright/index.js",
                        "--pythonpath",
                        sys.executable,
                        "--pythonplatform",
                        platform,
                    ]
                    for platform in ("Linux", "Windows", "Darwin")
                ],
                [
                    "node",
                    "node_modules/eslint/bin/eslint.js",
                    "plugin",
                    "browser-extension",
                    "ui",
                    "backend/src/thesis_research/chat_assets",
                    "scripts",
                    "eslint.config.mjs",
                    "knip.config.mjs",
                    "--max-warnings=0",
                ],
                [sys.executable, "scripts/build_i18n.py", "--check"],
            ]
        )
    if args.only != "static":
        scratch = ROOT / "work"
        scratch.mkdir(exist_ok=True)
        # A fresh system-temp directory avoids shared pytest ACLs and deep clones.
        # Pytest may clear --basetemp, so pass only this newly-created directory.
        temp_root = Path(tempfile.gettempdir()).resolve()
        test_temp = Path(tempfile.mkdtemp(prefix="zra-", dir=temp_root))
        assert test_temp.resolve().is_relative_to(temp_root)
        # Keep ordinary paths: SQLite file URIs do not accept Win32 \\?\ prefixes.
        temp_path = str(test_temp.resolve())
        commands.extend(
            [
                ["node", "scripts/run_js_tests.cjs"],
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    "tests",
                    "--import-mode=prepend",
                    "--basetemp=" + temp_path,
                    "--junitxml=work/pytest.xml",
                ],
            ]
        )
    environment = {**os.environ, "PYTHONUTF8": "1"}
    for command in commands:
        print("Running: " + " ".join(command), flush=True)
        result = subprocess.run(command, cwd=ROOT, env=environment)
        if result.returncode:
            return result.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
