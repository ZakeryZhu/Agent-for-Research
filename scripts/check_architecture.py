"""Enforce Python layer contracts and detect cycles across every backend package."""

import configparser
from pathlib import Path
import sys

import grimp
from importlinter.cli import lint_imports

ROOT = Path(__file__).resolve().parents[1]


def find_cycles(edges):
    """Return back-edge paths, including self-imports, with deterministic output."""
    done, stack, positions, cycles = set(), [], {}, []

    def visit(node):
        if node in positions:
            cycles.append(stack[positions[node] :] + [node])
            return
        if node in done:
            return
        positions[node] = len(stack)
        stack.append(node)
        for target in sorted(edges.get(node, ())):
            visit(target)
        stack.pop()
        del positions[node]
        done.add(node)

    for node in sorted(edges):
        visit(node)
    return cycles


def main():
    source = ROOT / "backend/src"
    sys.path.insert(0, str(source))
    packages = sorted(p.parent.name for p in source.glob("*/__init__.py"))
    config = configparser.ConfigParser()
    config.read(ROOT / ".importlinter", encoding="utf-8")
    configured = config["importlinter"]["root_packages"].split()
    if set(packages) != set(configured):
        print("Every backend package must be declared in .importlinter:", packages)
        return 1
    result = lint_imports(
        config_filename=str(ROOT / ".importlinter"), no_cache=True, no_logo=True
    )
    graph = grimp.build_graph(
        *packages, exclude_type_checking_imports=True, cache_dir=None
    )
    cycles = find_cycles(
        {m: graph.find_modules_directly_imported_by(m) for m in graph.modules}
    )
    for cycle in cycles:
        print("Python import cycle: " + " -> ".join(cycle))
    print(f"Python cycle check: {len(graph.modules)} modules, {len(cycles)} cycles.")
    return result or int(bool(cycles))


if __name__ == "__main__":
    raise SystemExit(main())
