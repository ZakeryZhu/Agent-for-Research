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
        scratch = ROOT / 'work'
        scratch.mkdir(exist_ok=True)
        # A fresh, short directory avoids shared temp ACLs and Windows MAX_PATH.
        # Pytest may clear --basetemp, so pass only this newly-created directory.
        test_temp = Path(tempfile.mkdtemp(prefix='pt-', dir=scratch))
        assert test_temp.resolve().is_relative_to(scratch.resolve())
        temp_path = str(test_temp.resolve())
        if sys.platform == 'win32' and not temp_path.startswith('\\\\?\\'):
            # A deep checkout can still exceed MAX_PATH in nested test fixtures.
            temp_path = ('\\\\?\\UNC\\' + temp_path[2:] if temp_path.startswith('\\\\')
                         else '\\\\?\\' + temp_path)
        commands.extend([
            ['node', 'scripts/run_js_tests.cjs'],
            [sys.executable, '-m', 'pytest', 'tests', '--import-mode=prepend',
             '--basetemp=' + temp_path, '--junitxml=work/pytest.xml'],
        ])
    environment = {**os.environ, 'PYTHONUTF8': '1'}
    for command in commands:
        print('Running: ' + ' '.join(command), flush=True)
        result = subprocess.run(command, cwd=ROOT, env=environment)
        if result.returncode:
            return result.returncode
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
