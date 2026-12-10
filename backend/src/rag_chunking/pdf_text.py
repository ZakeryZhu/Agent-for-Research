"""Recover proven PDF character mappings without guessing or rewriting evidence."""

from difflib import SequenceMatcher
from functools import lru_cache
import hashlib
from pathlib import Path
import re
import unicodedata

from pypdf import PdfReader


def _cjk(char):
    return "\u3400" <= char <= "\u9fff"


def _suspect(char):
    return (
        "\u1400" <= char <= "\u1fff"
        or "\u2c00" <= char <= "\u2fff"
        or char == "\ufffd"
        or unicodedata.category(char) in {"Co", "Cs"}
    )


def suspect_cjk_encoding(text):
    visible = [c for c in text if not c.isspace()]
    return (
        bool(visible)
        and sum(map(_cjk, visible)) > len(visible) * 0.5
        and any(_suspect(c) for c in visible)
    )


def recover_excerpt(original, decoded):
    """Accept only same-length, strongly anchored substitutions proven on this page.

    Keep the original whitespace and span length, so stored offsets and chunk IDs
    remain valid. A disagreement in any already-readable character is rejected.
    """
    positions = [i for i, char in enumerate(original) if not char.isspace()]
    source = "".join(original[i] for i in positions)
    target = "".join(decoded.split())
    if len(source) < 24 or len(target) > 100000 or not suspect_cjk_encoding(source):
        return None
    match = SequenceMatcher(None, source, target, autojunk=False).find_longest_match()
    if match.size < 16:
        return None
    start = match.b - match.a
    if start < 0 or start + len(source) > len(target):
        return None
    candidate = target[start : start + len(source)]
    changes = [(i, b) for i, (a, b) in enumerate(zip(source, candidate)) if a != b]
    if not changes or len(changes) > len(source) * 0.15:
        return None
    if any(not _suspect(source[i]) or not _cjk(char) for i, char in changes):
        return None
    # Repeated text at another position must not create an ambiguous substitute.
    anchor = source[match.a : match.a + match.size]
    if target.count(anchor) != 1:
        return None
    result = list(original)
    for index, char in changes:
        result[positions[index]] = char
    return "".join(result)


def page_text_and_label(page):
    labels = set()
    width, height = float(page.mediabox.width), float(page.mediabox.height)

    def visit(text, cm, tm, _font, _size):
        label = text.strip()
        x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
        y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
        if (
            re.fullmatch(r"\d{1,5}|[ivxlcdmIVXLCDM]{1,8}", label)
            and width * 0.35 < x < width * 0.65
            and (0 <= y < height * 0.10 or height * 0.93 < y <= height)
        ):
            labels.add(label)

    text = page.extract_text(visitor_text=visit) or ""
    return text, next(iter(labels)) if len(labels) == 1 else None


@lru_cache(maxsize=24)
def _verified_pages(path, size, mtime, digest, pages):
    with Path(path).open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            return ()
        stream.seek(0)
        reader = PdfReader(stream, strict=False)
        if any(p < 1 or p > len(reader.pages) for p in pages):
            return ()
        result = tuple(page_text_and_label(reader.pages[p - 1]) for p in pages)
    stat = Path(path).stat()
    return result if (stat.st_size, stat.st_mtime_ns) == (size, mtime) else ()


def verified_pages(path, digest, pages):
    """Do not substitute a newer PDF into a saved historical citation."""
    if not path or not re.fullmatch(r"[0-9a-f]{64}", digest or ""):
        return ()
    if not pages or len(pages) > 8 or any(type(p) is not int for p in pages):
        return ()
    try:
        path = Path(path).resolve()
        stat = path.stat()
        return _verified_pages(
            str(path), stat.st_size, stat.st_mtime_ns, digest, tuple(pages)
        )
    except Exception:
        # Missing, encrypted or unsupported files leave the original excerpt intact.
        return ()
