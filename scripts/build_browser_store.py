"""Package the Chrome Web Store upload without the unpacked development key."""

import argparse
import json
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def build(destination):
    source = ROOT / "browser-extension"
    manifest = json.loads((source / "manifest.json").read_text("utf-8"))
    manifest.pop("key", None)
    manifest.pop("update_url", None)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            if not path.is_file() or path.name in {"manifest.json", "public-key.txt"}:
                continue
            if path.suffix.lower() not in {
                ".js",
                ".json",
                ".html",
                ".css",
                ".png",
                ".svg",
            }:
                raise ValueError(f"Unexpected browser package file: {path.name}")
            archive.write(path, path.relative_to(source).as_posix())
        archive.writestr(
            "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
        )
    with zipfile.ZipFile(destination) as archive:
        assert archive.testzip() is None
        uploaded = json.loads(archive.read("manifest.json"))
        assert "key" not in uploaded and "update_url" not in uploaded
        for name in [
            uploaded["background"]["service_worker"],
            uploaded["action"]["default_popup"],
            *uploaded["icons"].values(),
        ]:
            assert name in archive.namelist(), name
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination")
    print(build(parser.parse_args().destination))
