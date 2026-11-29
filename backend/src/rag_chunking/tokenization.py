from __future__ import annotations

from importlib.metadata import version

import tiktoken


class ReproducibleTokenizer:
    """A model-independent test tokenizer with a fixed encoding name."""

    encoding_name = "cl100k_base"

    def __init__(self) -> None:
        self._encoding = tiktoken.get_encoding(self.encoding_name)
        self.package_version = version("tiktoken")

    @property
    def identifier(self) -> str:
        return f"tiktoken:{self.encoding_name}"

    def count(self, text: str) -> int:
        return len(self._encoding.encode(text, disallowed_special=()))

