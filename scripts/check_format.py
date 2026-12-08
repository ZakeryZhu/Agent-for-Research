"""Apply or verify the same Python and web-source formatting on every OS."""

import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    commands = [
        [
            sys.executable,
            "-m",
            "ruff",
            "format",
            *([] if args.write else ["--check"]),
            "backend/src",
            "tests",
            "scripts",
        ],
        [
            "node",
            "node_modules/prettier/bin/prettier.cjs",
            "--write" if args.write else "--check",
            "**/*.{js,cjs,mjs,json,css,yml,yaml}",
        ],
        [sys.executable, "scripts/build_i18n.py", *([] if args.write else ["--check"])],
    ]
    for command in commands:
        result = subprocess.run(command, cwd=ROOT)
        if result.returncode:
            return result.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
