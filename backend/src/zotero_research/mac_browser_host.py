"""Validate the Chromium caller before touching discovery files or credentials."""

import json
import sys
from .browser_install import allowed_origins, bundle_root


def main():
    try:
        manifest = json.loads(
            (bundle_root() / "browser-extension/manifest.json").read_text("utf-8")
        )
        if len(sys.argv) < 2 or sys.argv[1] not in allowed_origins(manifest["key"]):
            return 2
    except (OSError, ValueError, KeyError):
        return 2
    from .browser_host import main as run

    run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
