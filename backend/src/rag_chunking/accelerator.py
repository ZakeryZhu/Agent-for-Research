"""Explicit parser device selection; preserve the established CUDA/CPU default."""

import os


def parser_device(requested=None):
    requested = requested or os.environ.get("ZRA_PDF_DEVICE", "auto")
    if requested not in {"auto", "cpu", "cuda", "mps"}:
        raise ValueError("PDF 计算设备必须是 auto、cpu、cuda 或 mps")
    if requested == "cpu":
        return "cpu"
    try:
        import torch

        cuda = torch.cuda.is_available()
        mps = bool(
            getattr(torch.backends, "mps", None) and torch.backends.mps.is_available()
        )
    except (ImportError, OSError, RuntimeError):
        cuda = mps = False
    if requested == "auto":
        return "cuda" if cuda else "cpu"
    if requested == "cuda" and cuda:
        return "cuda"
    if requested == "mps" and mps:
        return "mps"
    raise ValueError("所选 PDF 加速设备在当前进程中不可用，请选择 CPU 或检查系统权限。")
