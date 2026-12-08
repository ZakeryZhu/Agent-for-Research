"""Install pinned optional OCR libraries in the background, independently of chat.

No PDFs or credentials are sent by this installer. Installing software never
changes document authorization or starts the document OCR queue.
"""

import hashlib
import importlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sys
import tempfile
import threading

from filelock import FileLock, Timeout
from .paths import home, atomic_json

_manager = None
_failure = False


def descriptor():
    root = Path(
        os.environ.get("ZRA_BUNDLE_ROOT") or Path(__file__).resolve().parents[3]
    )
    path = root / "ocr-component.json"
    if not path.is_file():
        return None  # Source checkouts and existing full runtimes remain supported.
    value = json.loads(path.read_text("utf8"))
    import re

    if (
        not re.fullmatch(r"[a-f0-9]{64}", value.get("sha256", ""))
        or not re.fullmatch(r"[\w.-]+\.zip", value.get("asset", ""))
        or not re.fullmatch(r"\d+\.\d+\.\d+", value.get("version", ""))
        or type(value.get("size")) is not int
        or not 0 < value["size"] < 4_000_000_000
        or type(value.get("unpacked_size")) is not int
        or not 0 < value["unpacked_size"] < 12_000_000_000
    ):
        raise ValueError("Invalid pinned OCR component")
    return value


def libraries_present():
    return all(
        importlib.util.find_spec(name)
        for name in ("torch", "cv2", "docling", "rapidocr")
    )


def prepare_models():
    # Runs in a disposable child so importing layout models never retains their
    # memory in the chat service. Both downloaders reuse existing local caches.
    from .pdf_pages import prepare_resources
    from .pdf_models import pdf_artifacts

    prepare_resources()
    pdf_artifacts()


class ComponentInstaller:
    def __init__(self, root, package, *, model_preparer=None):
        self.root, self.package = Path(root) / "components", package
        self.destination = self.root / ("ocr-" + package["sha256"][:20])
        self.closed = threading.Event()
        self.state = {"managed": True, "state": "pending", "percent": 0}
        self.thread = None
        self.model_preparer = model_preparer

    def status(self):
        return dict(self.state)

    def update(self, state, percent=0):
        self.state = {"managed": True, "state": state, "percent": percent}

    def check(self):
        if self.closed.is_set():
            raise InterruptedError("OCR preparation stopped")

    def activate(self):
        try:
            receipt = json.loads((self.destination / "ready.json").read_text("utf8"))
            path = self.destination / "site-packages"
            if receipt.get("sha256") != self.package["sha256"] or not path.is_dir():
                return False
            if str(path) not in sys.path:
                sys.path.insert(0, str(path))
                importlib.invalidate_caches()
            return True
        except (OSError, ValueError):
            return False

    def download(self, archive):
        import requests

        pkg = self.package
        offset = archive.stat().st_size if archive.exists() else 0
        if offset > pkg["size"]:
            archive.unlink()
            offset = 0
        if offset == pkg["size"]:
            return
        url = (
            "https://github.com/ZakeryZhu/Agent-for-Research/releases/download/v"
            + pkg["version"]
            + "/"
            + pkg["asset"]
        )
        with requests.Session() as session:
            with session.get(
                url,
                headers={"Range": f"bytes={offset}-"} if offset else {},
                stream=True,
                timeout=(15, 20),
            ) as response:
                response.raise_for_status()
                if response.status_code == 206:
                    if (
                        response.headers.get("Content-Range")
                        != f"bytes {offset}-{pkg['size'] - 1}/{pkg['size']}"
                    ):
                        raise ValueError("Unexpected component download range")
                elif response.status_code == 200:
                    offset = 0
                else:
                    raise ValueError("Unexpected component download status")
                with archive.open("ab" if offset else "wb") as stream:
                    for block in response.iter_content(1024 * 1024):
                        self.check()
                        if offset + len(block) > pkg["size"]:
                            raise ValueError("Component exceeds pinned size")
                        stream.write(block)
                        offset += len(block)
                        self.update("downloading", int(offset / pkg["size"] * 100))
        if offset != pkg["size"]:
            raise OSError("Incomplete component download")

    def extract(self, archive):
        import zipfile

        digest = hashlib.sha256()
        with archive.open("rb") as stream:
            while block := stream.read(1024 * 1024):
                self.check()
                digest.update(block)
        if digest.hexdigest() != self.package["sha256"]:
            archive.unlink()
            raise ValueError("OCR component checksum mismatch")
        self.update("installing", 100)
        with tempfile.TemporaryDirectory(prefix="ocr-stage-", dir=self.root) as stage:
            stage = Path(stage)
            with zipfile.ZipFile(archive) as bundle:
                total, seen = 0, set()
                for entry in bundle.infolist():
                    self.check()
                    relative = PurePosixPath(entry.filename)
                    if (
                        not relative.parts
                        or relative.is_absolute()
                        or ".." in relative.parts
                        or "\\" in entry.filename
                        or ":" in entry.filename
                        or relative.parts[0] != "site-packages"
                        or (entry.external_attr >> 16) & 0o170000 == 0o120000
                    ):
                        raise ValueError("Invalid component path")
                    target = stage.joinpath(*relative.parts)
                    if not target.resolve().is_relative_to(stage.resolve()):
                        raise ValueError("Invalid component destination")
                    folded = entry.filename.casefold()
                    if folded in seen:
                        raise ValueError("Duplicate component path")
                    seen.add(folded)
                    total += entry.file_size
                    if total > self.package["unpacked_size"]:
                        raise ValueError("Component exceeds pinned unpacked size")
                    if entry.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with bundle.open(entry) as src, target.open("wb") as dst:
                        shutil.copyfileobj(src, dst, 1024 * 1024)
                    if os.name != "nt":
                        target.chmod(
                            0o755 if (entry.external_attr >> 16) & 0o111 else 0o644
                        )
                if total != self.package["unpacked_size"]:
                    raise ValueError("Incomplete component archive")
            atomic_json(stage / "ready.json", {"sha256": self.package["sha256"]})
            self.check()
            # Publish only a fully verified directory. A previous valid
            # content-addressed install is never overwritten.
            if self.destination.exists():
                if self.activate():
                    return
                raise ValueError("Incomplete component destination already exists")
            os.replace(stage, self.destination)
        self.activate()

    def prepare(self):
        self.root.mkdir(parents=True, exist_ok=True)
        with FileLock(str(self.root / "ocr-install.lock"), timeout=1):
            self.activate()
            if not libraries_present():
                archive = self.root / (self.package["sha256"] + ".part")
                self.update("downloading")
                self.download(archive)
                self.extract(archive)
                archive.unlink(missing_ok=True)
            self.check()
            self.update("preparing_models", 100)
            if self.model_preparer:
                self.model_preparer()
            else:
                from .pdf_job import PdfProcess

                process = PdfProcess()
                try:
                    process.run(prepare_models, (), self.closed.is_set)
                finally:
                    process.close()
            self.check()
            self.update("ready", 100)

    def run(self):
        attempt = 0
        while not self.closed.is_set():
            try:
                self.prepare()
                return
            except Timeout:
                self.update("waiting")
                if self.closed.wait(2):
                    return
            except Exception:
                if self.closed.is_set():
                    return
                # Failure belongs only to OCR. Chat/model settings remain usable.
                self.update("retrying")
                attempt += 1
                if self.closed.wait(min(300, 15 * 2 ** min(attempt, 4))):
                    return

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(
            target=self.run, name="zra-ocr-install", daemon=True
        )
        self.thread.start()

    def close(self):
        self.closed.set()
        if self.thread:
            self.thread.join(0.2)


def start_background():
    global _manager, _failure
    try:
        package = descriptor()
    except (OSError, ValueError, TypeError, KeyError):
        _failure = True
        return None  # A damaged optional descriptor cannot stop chat startup.
    if package is None:
        return None
    _manager = ComponentInstaller(home(), package)
    _manager.start()
    return _manager


def status():
    if _failure:
        return {"managed": True, "state": "unavailable", "percent": 0}
    return _manager.status() if _manager else {"managed": False, "state": "bundled"}


def local_ready():
    return not _failure and (not _manager or _manager.status()["state"] == "ready")
