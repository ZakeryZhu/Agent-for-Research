"""Native text extraction must not import the optional OCR distribution."""

from rag_chunking.pdfium_lock import pypdfium2_lock as pypdfium2_lock
