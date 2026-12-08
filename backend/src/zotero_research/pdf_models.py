"""Supply verified local model files to Docling before opening a paper."""

import hashlib
import json
import os
import shutil
from pathlib import Path

from filelock import FileLock

from .paths import home, atomic_json


class PdfModelsUnavailable(Exception):
    """Shared parser dependency is unavailable; the attachment remains eligible."""


# The plugin's bundled pipeline uses Transformers Heron and accurate TableFormer.
# Relative names follow Docling's documented offline artifacts layout.
MODELS = (
    (
        "docling-project/docling-layout-heron",
        "main",
        ("config.json", "preprocessor_config.json", "model.safetensors"),
    ),
    (
        "docling-project/docling-models",
        "v2.3.0",
        (
            "model_artifacts/tableformer/accurate/tm_config.json",
            "model_artifacts/tableformer/accurate/tableformer_accurate.safetensors",
        ),
    ),
)


def _valid_file(path):
    if not path.is_file() or not path.stat().st_size:
        return False
    try:
        if path.suffix == ".json":
            return bool(json.loads(path.read_text("utf-8")))
        from safetensors import safe_open, SafetensorError

        try:
            with safe_open(str(path), framework="numpy") as tensors:
                return bool(tensors.keys())
        except SafetensorError:
            return False
    except (OSError, ValueError):
        return False


def _snapshot(repo, revision, files):
    from huggingface_hub import snapshot_download
    from huggingface_hub.errors import LocalEntryNotFoundError

    try:
        local = Path(
            snapshot_download(repo_id=repo, revision=revision, local_files_only=True)
        )
    except LocalEntryNotFoundError:
        local = None
    if local is not None and all(_valid_file(local / name) for name in files):
        return local
    # Only a genuinely missing or corrupt dependency may contact the Hub.
    corrupt = bool(
        local
        and any(
            (local / name).is_file() and not _valid_file(local / name) for name in files
        )
    )
    try:
        source = Path(
            snapshot_download(
                repo_id=repo,
                revision=revision,
                allow_patterns=list(files),
                force_download=corrupt,
            )
        )
    except Exception as exc:
        code = getattr(getattr(exc, "response", None), "status_code", None)
        detail = type(exc).__name__ + (f" HTTP {code}" if code else "")
        raise PdfModelsUnavailable(
            f"解析模型 {repo}@{revision} 未能从缓存或模型服务取得（{detail}）。"
        ) from exc
    if not all(_valid_file(source / name) for name in files):
        raise PdfModelsUnavailable(f"解析模型 {repo}@{revision} 的文件不完整。")
    return source


def _stamp(path):
    st = path.stat()
    return [st.st_size, st.st_mtime_ns]


def _ready(root, expected):
    try:
        receipt = json.loads((root / "ready.json").read_text("utf-8"))
        return set(receipt) == set(expected) and all(
            receipt[n] == _stamp(root / n) for n in expected
        )
    except (OSError, ValueError, TypeError):
        return False


def pdf_artifacts(models=MODELS):
    from docling.datamodel.settings import settings

    expected = [
        repo.replace("/", "--") + "/" + name
        for repo, _, files in models
        for name in files
    ]
    if settings.artifacts_path is not None:
        configured = Path(settings.artifacts_path)
        if all(_valid_file(configured / name) for name in expected):
            return configured
        raise PdfModelsUnavailable(
            "指定的 Docling 本地模型目录缺少完整的版面或表格模型。"
        )
    contract = hashlib.sha256(json.dumps(models).encode()).hexdigest()[:16]
    root = home() / "models" / "pdf-artifacts" / contract
    if _ready(root, expected):
        return root
    try:
        root.mkdir(parents=True, exist_ok=True)
        with FileLock(str(root / "prepare.lock"), timeout=90):
            if _ready(root, expected):
                return root
            for repo, revision, files in models:
                source = _snapshot(repo, revision, files)
                target = root / repo.replace("/", "--")
                for name in files:
                    origin = source / name
                    dest = target / name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    tmp = dest.with_name(dest.name + ".prepare-tmp")
                    try:
                        tmp.unlink(
                            missing_ok=True
                        )  # A paused cold start may have left a partial copy.
                        try:
                            os.link(origin.resolve(), tmp)
                        except OSError:
                            shutil.copy2(origin, tmp)
                        os.replace(tmp, dest)
                    finally:
                        tmp.unlink(missing_ok=True)
            atomic_json(
                root / "ready.json", {name: _stamp(root / name) for name in expected}
            )
    except (OSError, TimeoutError) as exc:
        raise PdfModelsUnavailable(
            f"本地解析模型目录暂不可用（{type(exc).__name__}）。"
        ) from exc
    return root
