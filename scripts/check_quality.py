"""Run the same development checks locally and in CI, without shell expansion."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--only', choices=('static', 'tests'))
    args = parser.parse_args()
    commands = []
    if args.only != 'tests':
        commands.extend([
            [sys.executable, '-m', 'ruff', 'check', 'backend/src', 'tests', 'scripts'],
            ['node', 'node_modules/pyright/index.js', '--pythonpath', sys.executable],
            ['node', 'node_modules/eslint/bin/eslint.js', 'plugin', 'browser-extension', 'ui', 'scripts', 'eslint.config.mjs', '--max-warnings=0'],
            [sys.executable, 'scripts/build_i18n.py', '--check'],
        ])
    if args.only != 'static':
        (ROOT / 'work').mkdir(exist_ok=True)
        commands.extend([
            ['node', 'scripts/run_js_tests.cjs'],
            [sys.executable, '-m', 'pytest', 'tests', '--import-mode=prepend', '--junitxml=work/pytest.xml'],
        ])
    # Keep pytest's numbered directories separate from other local projects.
    test_temp = ROOT / 'work' / 'pytest-tmp'
    test_temp.mkdir(parents=True, exist_ok=True)
    environment = {**os.environ, 'PYTHONUTF8': '1', 'PYTEST_DEBUG_TEMPROOT': str(test_temp)}
    for command in commands:
        print('Running: ' + ' '.join(command), flush=True)
        result = subprocess.run(command, cwd=ROOT, env=environment)
        if result.returncode:
            return result.returncode
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
