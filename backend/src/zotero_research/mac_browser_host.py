"""Validate the Chromium caller before touching discovery files or credentials."""

import json
import sys
from .browser_install import bundle_root, extension_id


def main():
    try:
        manifest = json.loads(
            (bundle_root() / "browser-extension/manifest.json").read_text("utf-8")
        )
        expected = "chrome-extension://" + extension_id(manifest["key"]) + "/"
        if len(sys.argv) < 2 or sys.argv[1] != expected:
            return 2
    except (OSError, ValueError, KeyError):
        return 2
    from .browser_host import main as run

    run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
