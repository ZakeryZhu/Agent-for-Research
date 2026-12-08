"""Convert the supplied square artwork into platform icons without cropping it.

Run on macOS with sips/iconutil. Generated assets are committed with the source,
so Windows packaging does not require macOS tools or the original desktop file.
"""

import argparse
import io
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
BRAND = ROOT / "assets/branding"


def build(source):
    BRAND.mkdir(parents=True, exist_ok=True)
    original = BRAND / "agent-source.jpeg"
    if source.resolve() != original.resolve():
        shutil.copyfile(source, original)
    with tempfile.TemporaryDirectory(prefix="zra-icons-") as folder:
        temp = Path(folder)
        sizes = (16, 24, 32, 48, 64, 96, 128, 256, 512, 1024)
        for size in sizes:
            subprocess.run(
                [
                    "/usr/bin/sips",
                    "-s",
                    "format",
                    "png",
                    "-z",
                    str(size),
                    str(size),
                    str(original),
                    "--out",
                    str(temp / f"{size}.png"),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
            )
        for base, wanted in [
            ("plugin", (32, 64, 96, 128)),
            ("browser-extension", (16, 32, 48, 128)),
        ]:
            destination = ROOT / base / "icons"
            destination.mkdir(exist_ok=True)
            for size in wanted:
                shutil.copyfile(temp / f"{size}.png", destination / f"agent-{size}.png")
        shutil.copyfile(temp / "1024.png", BRAND / "agent-1024.png")
        iconset = temp / "AgentForResearch.iconset"
        iconset.mkdir()
        for size in (16, 32, 128, 256, 512):
            for scale in (1, 2):
                suffix = "@2x" if scale == 2 else ""
                shutil.copyfile(
                    temp / f"{size * scale}.png",
                    iconset / f"icon_{size}x{size}{suffix}.png",
                )
        subprocess.run(
            [
                "/usr/bin/iconutil",
                "-c",
                "icns",
                str(iconset),
                "-o",
                str(BRAND / "agent.icns"),
            ],
            check=True,
        )
        # Windows ICO is a directory of PNG-encoded images, retaining every size.
        entries = []
        for size in sizes:
            if size > 256:
                continue
            encoded = io.BytesIO()
            with Image.open(temp / f"{size}.png") as image:
                image.convert("RGBA").save(encoded, format="PNG")
            entries.append((size, encoded.getvalue()))
        offset = 6 + 16 * len(entries)
        directory = bytearray(struct.pack("<HHH", 0, 1, len(entries)))
        for size, data in entries:
            directory.extend(
                struct.pack(
                    "<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset
                )
            )
            offset += len(data)
        (BRAND / "agent.ico").write_bytes(
            bytes(directory) + b"".join(data for _, data in entries)
        )
    print(
        "Generated Zotero, browser, macOS and Windows icons from the supplied artwork."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=BRAND / "agent-source.jpeg")
    build(parser.parse_args().input)
