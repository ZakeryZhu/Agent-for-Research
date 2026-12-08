from __future__ import annotations

import re

import pysbd


_CJK_RE = re.compile(r"[\u3400-\u9fff]")
_SEMICOLON_RE = re.compile(r"[；;][\u201d\u2019\"'）)\]]*")


class BilingualSentenceSplitter:
    """PySBD sentence boundaries plus explicit semicolon clause boundaries.

    Returned pieces preserve the input byte-for-byte when concatenated. PySBD
    handles common English abbreviations such as ``et al.``, ``Dr.`` and
    ``Fig. 1``; the post-pass implements the project's Chinese/English
    semicolon rule.
    """

    def __init__(self) -> None:
        self._zh = pysbd.Segmenter(language="zh", clean=False)
        self._en = pysbd.Segmenter(language="en", clean=False)

    def split(self, text: str) -> list[str]:
        if not text:
            return []
        non_space = max(1, sum(not ch.isspace() for ch in text))
        cjk_ratio = len(_CJK_RE.findall(text)) / non_space
        candidates = (self._zh if cjk_ratio >= 0.15 else self._en).segment(text)
        if not isinstance(candidates, list) or not all(
            isinstance(part, str) for part in candidates
        ):
            raise TypeError("PySBD must return strings with char_span=False")
        candidates = [str(part) for part in candidates]
        exact = self._align_exact(text, candidates)
        result: list[str] = []
        for segment in exact:
            result.extend(self._split_semicolons(segment))
        if "".join(result) != text:
            raise ValueError("Sentence segmentation did not preserve source text")
        return [item for item in result if item]

    @staticmethod
    def _align_exact(text: str, candidates: list[str]) -> list[str]:
        if not candidates:
            return [text]
        ends: list[int] = []
        cursor = 0
        for candidate in candidates[:-1]:
            needle = candidate.strip()
            if not needle:
                continue
            start = text.find(needle, cursor)
            if start < 0:
                return [text]
            end = start + len(needle)
            ends.append(end)
            cursor = end
        pieces: list[str] = []
        start = 0
        for end in ends:
            if end > start:
                pieces.append(text[start:end])
                start = end
        if start < len(text):
            pieces.append(text[start:])
        return pieces or [text]

    @staticmethod
    def _split_semicolons(text: str) -> list[str]:
        pieces: list[str] = []
        start = 0
        for match in _SEMICOLON_RE.finditer(text):
            end = match.end()
            if end > start:
                pieces.append(text[start:end])
                start = end
        if start < len(text):
            pieces.append(text[start:])
        return pieces or [text]
