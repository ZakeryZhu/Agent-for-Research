"""New network errors and progress statuses require an English UI translation."""

import ast
import json
from pathlib import Path


def test_online_error_and_status_literals_are_in_display_dictionary():
    root = Path(__file__).resolve().parents[1]
    strings = json.loads((root / "ui/strings.json").read_text("utf-8"))
    missing = set()
    for file in (
        "thesis_research/tinyfish.py",
        "zotero_research/browser_reader.py",
        "zotero_research/browser_bridge.py",
        "zotero_research/online_routing.py",
    ):
        tree = ast.parse((root / "backend/src" / file).read_text("utf-8"))
        for node in ast.walk(tree):
            values = []
            if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
                values.extend(node.exc.args[:1])
            if isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values):
                    if isinstance(key, ast.Constant) and key.value in {
                        "status",
                        "message",
                    }:
                        values.extend(
                            n for n in ast.walk(value) if isinstance(n, ast.Constant)
                        )
            for value in values:
                if (
                    isinstance(value, ast.Constant)
                    and isinstance(value.value, str)
                    and any("\u3400" <= c <= "\u9fff" for c in value.value)
                ):
                    if value.value not in strings:
                        missing.add((file, value.value))
    assert not missing, sorted(missing)
