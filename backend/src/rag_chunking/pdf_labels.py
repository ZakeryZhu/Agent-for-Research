"""Read visible margin page numbers, never infer them from a file-page offset."""

import re
import unicodedata


def margin_label(text):
    value = unicodedata.normalize("NFKC", text).strip(" \t\r\n-–—−·")
    match = re.fullmatch(
        r"(?:(?:page|p\.)\s*|第\s*)?(\d{1,5}|[ivxlcdmIVXLCDM]{1,15})(?:\s*页|\s*of\s*\d{1,5})?",
        value,
        re.IGNORECASE,
    )
    if not match:
        return None
    label = match[1]
    if not label.isdecimal() and not re.fullmatch(
        r"M{0,3}(CM|CD|D?C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})",
        label.upper(),
    ):
        return None
    return label


def _number(label):
    if label.isdecimal():
        return "decimal", int(label)
    digits = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
    values = [digits[c] for c in label.upper()]
    return "roman", sum(
        -v if i + 1 < len(values) and v < values[i + 1] else v
        for i, v in enumerate(values)
    )


def _candidates(page):
    width, height = page.get_size()
    textpage = page.get_textpage()
    rows = []
    try:
        for i in range(textpage.count_chars()):
            char = textpage.get_text_range(i, 1)
            left, bottom, right, top = textpage.get_charbox(i)
            if (
                char in ("\r", "\n", "")
                or right <= left
                or (top <= bottom and char != " ")
            ):
                continue
            if not (0 <= bottom <= height * 0.12 or height * 0.88 <= bottom < height):
                continue
            row = next((r for r in rows if abs(r[0] - bottom) < 3), None)
            if row is None:
                row = [bottom, []]
                rows.append(row)
            row[1].append((left, right, top - bottom, char))
    finally:
        textpage.close()
    result = []
    for y, chars in rows:
        row_text = "".join(char for _, _, _, char in sorted(chars)).strip()
        if re.fullmatch(r"\d{1,5}\s+\d{1,5}", row_text):
            # A two-page spread advances by two. Do not match the right folio
            # on one spread against the left folio on the following spread.
            return []
        runs = []
        for left, right, size, char in sorted(chars):
            if not runs or left - runs[-1][1] > max(12, size * 2):
                runs.append([left, right, char])
            else:
                runs[-1][2] += char
                runs[-1][1] = right
        for left, right, text in runs:
            # A running header can contain both its title and a folio. Only
            # edge tokens are candidates; a neighboring printed folio must
            # corroborate them. Interior years, volume numbers and DOIs cannot.
            label = margin_label(text)
            if label:
                result.append((label, left / width, y / height, True))
                continue
            for match, x in (
                (re.match(r"^(\d{1,5}|[ivxlcdmIVXLCDM]{1,8})\s+", text), left),
                (re.search(r"\s+(\d{1,5}|[ivxlcdmIVXLCDM]{1,8})$", text), right),
            ):
                if match and (label := margin_label(match[1])):
                    result.append((label, x / width, y / height, False))
    return result


def printed_page_labels(document, pages):
    """Cross-check actual visible margin numbers, never extrapolate an offset.

    Group glyphs geometrically, not by extraction order: font changes can split
    a word such as 'Mathematics' into a misleading standalone Roman 'M'. Repeated
    publisher glyphs such as Springer's extracted '123' do not advance with pages
    and therefore fail corroboration. Missing/scanned/ambiguous pages stay None.
    """
    requested = set(pages)
    nearby = {
        p + d for p in requested for d in (-1, 0, 1) if 1 <= p + d <= len(document)
    }
    candidates = {}
    for number in sorted(nearby):
        page = document[number - 1]
        try:
            candidates[number] = _candidates(page)
        finally:
            page.close()
    labels = []
    for number in pages:
        verified = set()
        for label, x, y, standalone in candidates[number]:
            kind, value = _number(label)
            for other in (number - 1, number + 1):
                for witness, wx, wy, _ in candidates.get(other, []):
                    wk, wv = _number(witness)
                    if (
                        wk == kind
                        and wv - value == other - number
                        and abs(y - wy) < 0.018
                        and (abs(x - wx) < 0.12 or abs(x + wx - 1) < 0.18)
                    ):
                        verified.add(label)
            if len(document) == 1 and standalone:
                verified.add(label)
        labels.append(next(iter(verified)) if len(verified) == 1 else None)
    return labels
