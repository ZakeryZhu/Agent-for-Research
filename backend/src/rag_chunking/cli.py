from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .pipeline import run_pipeline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Parse a PDF with Docling and produce traceable paragraph-first chunks."
    )
    parser.add_argument("pdf", type=Path, help="Input PDF path")
    parser.add_argument("--output", type=Path, required=True, help="Output directory")
    parser.add_argument("--max-tokens", type=int, default=500)
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument(
        "--no-ocr",
        action="store_true",
        help="Disable OCR (not recommended for mixed corpora)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.pdf.is_file():
        print(f"PDF not found: {args.pdf}", file=sys.stderr)
        return 2
    try:
        stats = run_pipeline(
            args.pdf,
            args.output,
            max_tokens=args.max_tokens,
            enable_ocr=not args.no_ocr,
            num_threads=args.threads,
        )
    except Exception as exc:
        print(f"Processing failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    return 0 if stats["integrity"]["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
