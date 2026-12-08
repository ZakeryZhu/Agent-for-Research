"""Scan all backend code; block high-confidence dead code and report candidates."""

import json
from pathlib import Path

from vulture import Vulture

ROOT = Path(__file__).resolve().parents[1]


def scan(paths):
    scanner = Vulture()
    scanner.scavenge([str(path) for path in paths])
    rows = [
        dict(
            path=str(item.filename),
            line=item.first_lineno,
            name=item.name,
            kind=item.typ,
            confidence=item.confidence,
            message=item.message,
        )
        for item in scanner.get_unused_code(min_confidence=60)
    ]
    return rows, scanner.exit_code


def main():
    rows, error = scan([ROOT / "backend/src"])
    for row in rows:
        row["path"] = Path(row["path"]).relative_to(ROOT).as_posix()
    report = ROOT / "work/quality/unused-python.json"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(
        json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    blocking = [row for row in rows if row["confidence"] >= 90]
    for row in blocking:
        print(f"{row['path']}:{row['line']}: {row['message']} ({row['confidence']}%)")
    print(
        f"Vulture: {len(blocking)} blocking findings, {len(rows) - len(blocking)} review candidates; {report.relative_to(ROOT)}"
    )
    # Parsing errors must also fail even when no unused-code findings were emitted.
    return int(bool(error or blocking))


if __name__ == "__main__":
    raise SystemExit(main())
