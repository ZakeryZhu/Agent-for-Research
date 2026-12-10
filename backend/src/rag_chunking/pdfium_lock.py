"""Serialize native PDFium access without importing the optional OCR stack."""

import threading

pypdfium2_lock = threading.RLock()
