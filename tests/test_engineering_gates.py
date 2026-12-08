"""Negative fixtures prove quality gates reject violations, not just today's tree."""

import importlib.util
import os
from pathlib import Path
import subprocess
import sys

import grimp
import pytest

ROOT = Path(__file__).resolve().parents[1]


def script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "edges, expected",
    [
        ({"a": ["b"], "b": ["c"], "c": []}, []),
        ({"a": ["b"], "b": ["c"], "c": ["a"]}, [["a", "b", "c", "a"]]),
        ({"a": ["a"]}, [["a", "a"]]),
        (
            {"a": ["b"], "b": ["a"], "x": ["y"], "y": ["x"]},
            [["a", "b", "a"], ["x", "y", "x"]],
        ),
    ],
)
def test_python_cycle_gate(edges, expected):
    assert script("check_architecture").find_cycles(edges) == expected


def test_real_import_graph_includes_lazy_imports_and_excludes_type_only(
    tmp_path, monkeypatch
):
    package = tmp_path / "gate_fixture"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "a.py").write_text(
        "def run():\n    from . import b\n    return b\n", encoding="utf-8"
    )
    (package / "b.py").write_text(
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from . import a\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    graph = grimp.build_graph(
        "gate_fixture", exclude_type_checking_imports=True, cache_dir=None
    )
    assert "gate_fixture.b" in graph.find_modules_directly_imported_by("gate_fixture.a")
    assert "gate_fixture.a" not in graph.find_modules_directly_imported_by(
        "gate_fixture.b"
    )


@pytest.mark.parametrize("indirect", [False, True])
def test_import_linter_rejects_upward_dependency(tmp_path, indirect):
    package = tmp_path / "layers"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "ui.py").write_text("VALUE = 1\n", encoding="utf-8")
    (package / "helper.py").write_text("from . import ui\n", encoding="utf-8")
    target = "helper" if indirect else "ui"
    (package / "core.py").write_text(
        f"def run():\n    from . import {target}\n", encoding="utf-8"
    )
    (tmp_path / ".importlinter").write_text(
        """[importlinter]
root_package = layers
[importlinter:contract:core]
name = core cannot depend on UI
type = forbidden
source_modules = layers.core
forbidden_modules = layers.ui
""",
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from importlinter.cli import lint_imports; raise SystemExit(lint_imports(no_cache=True, no_logo=True))",
        ],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(tmp_path), "PYTHONUTF8": "1"},
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "BROKEN" in result.stdout


def test_unused_python_gate_distinguishes_definite_and_review_findings(tmp_path):
    path = tmp_path / "unused.py"
    path.write_text(
        "import math\n\ndef unused_function():\n    return 1\n", encoding="utf-8"
    )
    rows, error = script("check_unused").scan([path])
    assert not error
    assert any(row["name"] == "math" and row["confidence"] >= 90 for row in rows)
    assert any(
        row["name"] == "unused_function" and row["confidence"] == 60 for row in rows
    )


def test_unused_python_gate_cannot_silently_pass_invalid_syntax(tmp_path):
    path = tmp_path / "broken.py"
    path.write_text("def broken(:\n", encoding="utf-8")
    _, error = script("check_unused").scan([path])
    assert error
