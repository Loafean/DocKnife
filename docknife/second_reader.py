"""A second opinion on what a page says.

PDF engines disagree: one may read "Zoë" where another reads "Zo¨e" or
gibberish. If only one engine looks for the configured text, its blind spots
become leaks. PDFium (the engine in Chrome) therefore searches every page as
well, both when looking for text to remove and when checking the result.
"""

from __future__ import annotations

import ctypes

import pypdfium2 as pdfium
from pypdfium2 import raw

from .rules import CompiledRule
from .textmap import ACCENTS, Box, Hit, Reading, TextBuilder, spread_core


class SecondReader:
    def __init__(self, data: bytes) -> None:
        self._doc = pdfium.PdfDocument(data)

    def close(self) -> None:
        self._doc.close()

    def hits(self, number: int, rules: list[CompiledRule]) -> list[Hit]:
        if not rules:
            return []
        page = self._doc[number]
        text = page.get_textpage()
        try:
            reading = self._read(text)
            found = []
            for rule in rules:
                for match in rule.pattern.finditer(reading.text):
                    members = sorted({i for s in reading.glyphs[match.start() : match.end()] for i in s})
                    boxes = [b for i in members if (b := self._box(page, text, i))]
                    if boxes:
                        words = " ".join(match.group().split())
                        found.append(Hit(rule.id, words, tuple(_join(boxes)), tuple(spread_core(b) for b in boxes)))
            return found
        finally:
            text.close()
            page.close()

    def text_under(self, number: int, boxes: list[Box]) -> bool:
        """Is there still a character with its centre under one of the boxes?"""
        page = self._doc[number]
        text = page.get_textpage()
        try:
            for i in range(text.count_chars()):
                if chr(raw.FPDFText_GetUnicode(text, i)).isspace() or raw.FPDFText_IsGenerated(text, i) == 1:
                    continue
                c = self._box(page, text, i)
                if c is None:
                    continue
                x, y = (c[0] + c[2]) / 2, (c[1] + c[3]) / 2
                if any(b[0] + 1 < x < b[2] - 1 and b[1] + 1 < y < b[3] - 1 for b in boxes):
                    return True
            return False
        finally:
            text.close()
            page.close()

    @staticmethod
    def _read(text: pdfium.PdfTextPage) -> Reading:
        out = TextBuilder()
        for i in range(text.count_chars()):
            c = chr(raw.FPDFText_GetUnicode(text, i))
            if c in "\r\n":
                out.separator("\n")
            elif c == "\x02":  # PDFium's mark for a hyphen at the end of a line
                out.add("­", (i,))
            elif c not in ACCENTS or c.isascii():
                out.add(c, (i,))
        return out.done()

    @staticmethod
    def _box(page: pdfium.PdfPage, text: pdfium.PdfTextPage, i: int) -> Box | None:
        left, bottom, right, top = (ctypes.c_double() for _ in range(4))
        if not raw.FPDFText_GetCharBox(text, i, left, right, bottom, top):
            return None
        if right.value - left.value <= 0 and top.value - bottom.value <= 0:
            return None
        x0, _y0, _x1, y1 = page.get_mediabox()
        return (left.value - x0, y1 - top.value, right.value - x0, y1 - bottom.value)


def _join(boxes: list[Box]) -> list[Box]:
    """Merge the letters of one line into one box."""
    lines: list[Box] = []
    for b in boxes:
        if lines:
            a = lines[-1]
            shared = min(a[3], b[3]) - max(a[1], b[1])
            near = b[0] - a[2] < 1.5 * max(a[3] - a[1], 4) and b[2] >= a[0]
            if shared > 0.3 * min(a[3] - a[1], b[3] - b[1]) and near:
                lines[-1] = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
                continue
        lines.append(b)
    return [(b[0] - 0.8, b[1] - 0.8, b[2] + 0.8, b[3] + 0.8) for b in lines]


def only_new(known: list[Hit], extra: list[Hit]) -> list[Hit]:
    """Second-opinion hits at places the first engine didn't already find."""

    def covered(box: Box, rule_id: str) -> bool:
        x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        return any(
            b[0] - 1 <= x <= b[2] + 1 and b[1] - 1 <= y <= b[3] + 1
            for hit in known
            if hit.rule_id == rule_id
            for b in hit.boxes
        )

    return [hit for hit in extra if not all(covered(b, hit.rule_id) for b in hit.boxes)]
