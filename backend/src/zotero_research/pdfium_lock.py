"""Native text extraction must not import the optional OCR distribution."""

import threading

pypdfium2_lock = threading.RLock()
