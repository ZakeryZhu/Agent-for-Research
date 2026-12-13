from __future__ import annotations

import re
import warnings
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from .models import ParsedElement


_CJK_SPACE_RE = re.compile(r"(?<=[\u3400-\u9fff])[ \u00a0]+(?=[\u3400-\u9fff])")
_ASCII_WORD_RE = re.compile(r"[A-Za-z]+")
_SUSPICIOUS_TOKEN_RE = re.compile(r"[A-Za-z\u00c0-\u024f\ufffd\ue000-\uf8ff]+")
_GARBLED_CHAR_RE = re.compile(r"[\ufffd\ue000-\uf8ff]|ß")


@dataclass(slots=True)
class NativePdfTextIndex:
    page_text: dict[int, str]
    page_words: dict[int, set[str]]
    warnings: list[str]

    @classmethod
    def from_pdf(cls, path: Path) -> "NativePdfTextIndex":
        messages: list[str] = []
        page_text: dict[int, str] = {}
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            reader = PdfReader(path)
            for page_no, page in enumerate(reader.pages, start=1):
                try:
                    page_text[page_no] = page.extract_text() or ""
                except Exception as exc:  # preserve Docling path if native text fails
                    page_text[page_no] = ""
                    messages.append(f"page_{page_no}_native_text_error: {exc}")
            messages.extend(str(item.message) for item in caught)
        page_words = {
            page_no: {match.group(0) for match in _ASCII_WORD_RE.finditer(text)}
            for page_no, text in page_text.items()
        }
        return cls(page_text=page_text, page_words=page_words, warnings=messages)

    def words_for(self, pages: list[int]) -> set[str]:
        result: set[str] = set()
        for page in pages:
            result.update(self.page_words.get(page, set()))
        return result


@dataclass(slots=True)
class NormalizationResult:
    raw_text: str
    normalized_text: str
    changes: list[dict[str, Any]]
    quality_flags: list[dict[str, Any]]
    alignment: list[list[int]]


class SafeTextNormalizer:
    version = "safe-normalization-v1"

    def __init__(self, native_index: NativePdfTextIndex) -> None:
        self.native_index = native_index

    def normalize(self, text: str, pages: list[int]) -> NormalizationResult:
        native_words = self.native_index.words_for(pages)
        edits: list[dict[str, Any]] = []

        for match in _CJK_SPACE_RE.finditer(text):
            edits.append(
                self._edit(
                    match.start(),
                    match.end(),
                    "",
                    "remove_cjk_internal_space",
                    "空格两侧均为汉字；中文连续文字中可安全删除",
                    "deterministic_context",
                )
            )

        edits.extend(self._english_join_edits(text, native_words))
        occupied = [(item["raw_start"], item["raw_end"]) for item in edits]
        edits.extend(self._suspicious_character_edits(text, native_words, occupied))
        edits = self._deduplicate_nonoverlapping(edits)
        normalized, alignment, changes = self._apply_edits(text, edits)

        flags: list[dict[str, Any]] = []
        for change in changes:
            flags.append(
                {
                    "code": change["rule"],
                    "status": "resolved",
                    "raw_span": [change["raw_start"], change["raw_end"]],
                    "normalized_span": [
                        change["normalized_start"],
                        change["normalized_end"],
                    ],
                    "evidence": change["evidence"],
                }
            )
        for match in _CJK_SPACE_RE.finditer(normalized):
            flags.append(
                {
                    "code": "suspected_cjk_internal_space",
                    "status": "unresolved",
                    "normalized_span": [match.start(), match.end()],
                }
            )
        for match in _SUSPICIOUS_TOKEN_RE.finditer(normalized):
            token = match.group(0)
            if _GARBLED_CHAR_RE.search(token):
                flags.append(
                    {
                        "code": "suspected_garbled_character",
                        "status": "unresolved",
                        "normalized_span": [match.start(), match.end()],
                        "text": token,
                        "reason": "无法从同页 PDF 原生文字层获得唯一安全替代",
                    }
                )
        flags.extend(self._suspected_english_break_flags(normalized))
        return NormalizationResult(text, normalized, changes, flags, alignment)

    @staticmethod
    def _suspected_english_break_flags(text: str) -> list[dict[str, Any]]:
        """Flag dense runs of letter fragments without rewriting them."""
        words = list(_ASCII_WORD_RE.finditer(text))
        groups: list[list[re.Match[str]]] = []
        current: list[re.Match[str]] = []
        for word in words:
            if current and text[current[-1].end() : word.start()].strip() == "":
                current.append(word)
            else:
                if current:
                    groups.append(current)
                current = [word]
        if current:
            groups.append(current)

        flags: list[dict[str, Any]] = []
        for group in groups:
            for start in range(len(group)):
                window = group[start : start + 7]
                if len(window) < 3:
                    continue
                singletons = sum(len(item.group(0)) == 1 for item in window)
                joined_length = sum(len(item.group(0)) for item in window)
                if singletons < 2 or joined_length < 5:
                    continue
                span_start, span_end = window[0].start(), window[-1].end()
                flags.append(
                    {
                        "code": "suspected_english_broken_word_run",
                        "status": "review",
                        "normalized_span": [span_start, span_end],
                        "text": text[span_start:span_end],
                        "reason": "连续英文片段含多个单字母，疑似 PDF 字形间距导致的断词；未自动改写",
                    }
                )
                break
        return flags

    def normalize_elements(self, elements: list[ParsedElement]) -> list[ParsedElement]:
        result: list[ParsedElement] = []
        for element in elements:
            normalized = self.normalize(element.text, element.pages)
            context = {
                "source_element_id": element.element_id,
                "element_type": element.element_type,
                "pages": list(element.pages),
                "docling_ref": element.docling_ref,
            }
            changes = [dict(item, **context) for item in normalized.changes]
            flags = [
                dict(item, **context)
                for item in [*element.quality_flags, *normalized.quality_flags]
            ]
            components = [
                {
                    "source_element_id": element.element_id,
                    "element_index": element.element_index,
                    "element_type": element.element_type,
                    "text": normalized.normalized_text,
                    "raw_text": normalized.raw_text,
                    "normalized_text": normalized.normalized_text,
                    "alignment": normalized.alignment,
                    "normalization_changes": changes,
                    "quality_flags": flags,
                    "pages": list(element.pages),
                    "bboxes": list(element.bboxes),
                    "docling_ref": element.docling_ref,
                }
            ]
            result.append(
                replace(
                    element,
                    text=normalized.normalized_text,
                    raw_text=normalized.raw_text,
                    normalized_text=normalized.normalized_text,
                    normalization_changes=changes,
                    quality_flags=flags,
                    source_components=components,
                )
            )
        return result

    @staticmethod
    def _edit(
        start: int,
        end: int,
        replacement: str,
        rule: str,
        reason: str,
        evidence: str,
    ) -> dict[str, Any]:
        return {
            "raw_start": start,
            "raw_end": end,
            "replacement": replacement,
            "rule": rule,
            "reason": reason,
            "evidence": evidence,
        }

    def _english_join_edits(
        self, text: str, native_words: set[str]
    ) -> list[dict[str, Any]]:
        words = list(_ASCII_WORD_RE.finditer(text))
        edits: list[dict[str, Any]] = []
        index = 0
        while index < len(words):
            best: tuple[int, int, str] | None = None
            for count in range(4, 1, -1):
                end_index = index + count - 1
                if end_index >= len(words):
                    continue
                sequence = words[index : end_index + 1]
                gaps = [
                    text[a.end() : b.start()] for a, b in zip(sequence, sequence[1:])
                ]
                if not all(gap and gap.strip() == "" for gap in gaps):
                    continue
                joined = "".join(item.group(0) for item in sequence)
                if len(joined) < 6 or max(len(item.group(0)) for item in sequence) < 3:
                    continue
                if joined.lower() in {word.lower() for word in native_words}:
                    best = (sequence[0].start(), sequence[-1].end(), joined)
                    break
            if best is None:
                index += 1
                continue
            start, end, joined = best
            edits.append(
                self._edit(
                    start,
                    end,
                    joined,
                    "join_pdf_verified_english_word",
                    "Docling 将一个英文词拆成多个片段",
                    f"同页 PDF 原生文字层包含完整单词 {joined!r}",
                )
            )
            index = next(
                (i for i, word in enumerate(words) if word.start() >= end), len(words)
            )
        return edits

    def _suspicious_character_edits(
        self,
        text: str,
        native_words: set[str],
        occupied: list[tuple[int, int]],
    ) -> list[dict[str, Any]]:
        edits: list[dict[str, Any]] = []
        for match in _SUSPICIOUS_TOKEN_RE.finditer(text):
            token = match.group(0)
            if len(token) < 4 or not _GARBLED_CHAR_RE.search(token):
                continue
            if any(
                match.start() < end and match.end() > start for start, end in occupied
            ):
                continue
            candidates = [
                word
                for word in native_words
                if len(word) == len(token)
                and sum(a.lower() != b.lower() for a, b in zip(token, word)) == 1
            ]
            if len(candidates) != 1:
                continue
            candidate = candidates[0]
            edits.append(
                self._edit(
                    match.start(),
                    match.end(),
                    candidate,
                    "replace_pdf_verified_suspicious_character",
                    "可疑字符与 PDF 原生词仅相差一个字符",
                    f"同页 PDF 原生文字层唯一候选 {candidate!r}",
                )
            )
        return edits

    @staticmethod
    def _deduplicate_nonoverlapping(
        edits: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for edit in sorted(
            edits, key=lambda item: (item["raw_start"], -item["raw_end"])
        ):
            if result and edit["raw_start"] < result[-1]["raw_end"]:
                continue
            result.append(edit)
        return result

    @staticmethod
    def _apply_edits(
        raw: str, edits: list[dict[str, Any]]
    ) -> tuple[str, list[list[int]], list[dict[str, Any]]]:
        pieces: list[str] = []
        alignment: list[list[int]] = []
        changes: list[dict[str, Any]] = []
        cursor = 0
        normalized_cursor = 0
        for edit in edits:
            start, end = int(edit["raw_start"]), int(edit["raw_end"])
            unchanged = raw[cursor:start]
            pieces.append(unchanged)
            alignment.extend([[i, i + 1] for i in range(cursor, start)])
            normalized_cursor += len(unchanged)
            replacement = str(edit["replacement"])
            pieces.append(replacement)
            alignment.extend([[start, end] for _ in replacement])
            change = dict(edit)
            change["raw_text"] = raw[start:end]
            change["normalized_text"] = replacement
            change["normalized_start"] = normalized_cursor
            change["normalized_end"] = normalized_cursor + len(replacement)
            changes.append(change)
            normalized_cursor += len(replacement)
            cursor = end
        tail = raw[cursor:]
        pieces.append(tail)
        alignment.extend([[i, i + 1] for i in range(cursor, len(raw))])
        return "".join(pieces), alignment, changes
