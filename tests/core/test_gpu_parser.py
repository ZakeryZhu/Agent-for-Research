from __future__ import annotations

import onnxruntime as ort
import pytest

torch = pytest.importorskip('torch', reason='GPU selection checks require the optional OCR dependencies')
pytest.importorskip('docling', reason='GPU selection checks require the optional OCR dependencies')

from rag_chunking.docling_parser import DoclingPdfParser


def test_docling_parser_selects_cuda_and_onnx_ocr(monkeypatch):
    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
    monkeypatch.setattr(ort, "get_available_providers", lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"])
    parser = DoclingPdfParser(enable_ocr=True)
    assert parser.accelerator_device == "cuda"
    assert parser.ocr_backend == "onnxruntime"


def test_docling_parser_falls_back_to_cpu(monkeypatch):
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    parser = DoclingPdfParser(enable_ocr=True)
    assert parser.accelerator_device == "cpu"
    assert parser.ocr_backend == "onnxruntime"


def test_docling_parser_uses_torch_gpu_ocr_if_onnx_cuda_is_missing(monkeypatch):
    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
    monkeypatch.setattr(ort, "get_available_providers", lambda: ["CPUExecutionProvider"])
    parser = DoclingPdfParser(enable_ocr=True)
    assert parser.accelerator_device == "cuda"
    assert parser.ocr_backend == "torch"
