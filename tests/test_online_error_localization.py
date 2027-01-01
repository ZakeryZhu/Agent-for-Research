"""New network errors and progress statuses require an English UI translation."""

import ast
import json
from pathlib import Path


def test_online_error_and_status_literals_are_in_display_dictionary():
    root = Path(__file__).resolve().parents[1]
    strings = json.loads((root / "ui/strings.json").read_text("utf-8"))
    # Zotero and chat receive both dictionaries. Desktop-only errors do not
    # belong in the store extension. Check that both bundles actually ship them.
    desktop = json.loads((root / "ui/desktop-strings.json").read_text("utf-8"))
    for file in ("plugin/i18n.js", "backend/src/thesis_research/chat_assets/i18n.js"):
        bundle = (root / file).read_text("utf-8")
        for key, value in desktop.items():
            if key not in strings:
                pair = json.dumps({key: value}, ensure_ascii=False)[1:-1]
                assert pair in bundle
    strings.update(desktop)
    missing = set()
    for file in (
        "thesis_research/tinyfish.py",
        "zotero_research/browser_reader.py",
        "zotero_research/wos_recovery.py",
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
