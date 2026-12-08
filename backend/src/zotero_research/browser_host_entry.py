"""Relative-path entry point also works with Windows embedded Python ._pth."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from zotero_research.browser_host import main

if __name__ == "__main__":
    main()
