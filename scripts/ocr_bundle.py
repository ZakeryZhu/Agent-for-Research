"""Build pinned optional OCR assets from the release's own tested libraries."""

import hashlib
from pathlib import Path
import re
import zipfile

OPTIONAL = re.compile(
    r"^(torch|torchvision|functorch|torchgen|cv2|opencv_python|opencv_python_headless|rapidocr|docling|docling_parse|docling_ibm_models|transformers)(?:$|[-.])",
    re.I,
)


def optional(name):
    name = str(name).replace("\\", "/")
    return "site-packages/" in name and bool(
        OPTIONAL.match(name.split("site-packages/", 1)[1].split("/", 1)[0])
    )


def build(site, output, version, platform):
    site, output = Path(site), Path(output)
    output.mkdir(parents=True, exist_ok=True)
    paths = [
        p
        for p in site.rglob("*")
        if p.is_file()
        and optional("site-packages/" + p.relative_to(site).as_posix())
        and "__pycache__" not in p.parts
        and p.suffix not in {".pyc", ".pyo"}
    ]
    if not all(
        any(p.relative_to(site).parts[0] == module for p in paths)
        for module in ("torch", "cv2", "docling", "rapidocr")
    ):
        raise ValueError(
            "Build OCR components from an environment installed with backend[ocr]"
        )
    asset = output / f"Agent-for-Research-OCR-{version}-{platform}.zip"
    with zipfile.ZipFile(asset, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
        for path in sorted(paths):
            bundle.write(path, "site-packages/" + path.relative_to(site).as_posix())
    with asset.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    return dict(
        version=version,
        asset=asset.name,
        size=asset.stat().st_size,
        sha256=digest,
        unpacked_size=sum(p.stat().st_size for p in paths),
        platform=platform,
    )
