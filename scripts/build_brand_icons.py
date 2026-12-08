"""Compile the owner-supplied square artwork into native application icons."""

import argparse
from pathlib import Path
import shutil
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
BRAND = ROOT / "assets/branding"


def build(source):
    BRAND.mkdir(parents=True, exist_ok=True)
    original = BRAND / "agent-source.webp"
    if source.resolve() != original.resolve():
        shutil.copyfile(source, original)
    with Image.open(original) as artwork:
        if artwork.width != artwork.height:
            raise ValueError("The supplied icon artwork must be square")
        image = artwork.convert("RGBA")
        for base, sizes in [
            ("plugin", (32, 64, 96, 128)),
            ("browser-extension", (16, 32, 48, 128)),
        ]:
            destination = ROOT / base / "icons"
            destination.mkdir(exist_ok=True)
            for size in sizes:
                image.resize((size, size), Image.Resampling.LANCZOS).save(
                    destination / f"agent-{size}.png"
                )
        image.resize((1024, 1024), Image.Resampling.LANCZOS).save(
            BRAND / "agent-1024.png"
        )
        image.save(BRAND / "agent.icns", format="ICNS")
        image.save(
            BRAND / "agent.ico",
            format="ICO",
            sizes=[(size, size) for size in (16, 24, 32, 48, 64, 96, 128, 256)],
        )
    print("Generated Zotero, browser, macOS and Windows icons.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=BRAND / "agent-source.webp")
    build(parser.parse_args().input)
