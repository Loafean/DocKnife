"""Turn a PDF page into searchable text in which every character knows its place.

Text in a PDF is a bag of positioned glyphs, not sentences. A page is therefore
read several ways, and a rule that matches in *any* of them counts:

* in the order the file stores the glyphs, and
* in the order a person would read them (sorted by line and position), which
  catches names that are stored letter by letter or out of order;
* both with and without the file's "ActualText", a hidden replacement text that
  can differ from what is drawn.
"""

from __future__ import annotations

import contextlib
import math
import unicodedata
from dataclasses import dataclass

import pymupdf

from .rules import CompiledRule

Box = tuple[float, float, float, float]

BASE_FLAGS = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_PRESERVE_LIGATURES
_BARRIER = "\x00"  # never matched by \s: keeps table columns apart

# Accents that some programs (TeX above all) draw as a character of their own.
ACCENTS = {
    "`": "\u0300", "\u00b4": "\u0301", "^": "\u0302", "\u02c6": "\u0302", "~": "\u0303", "\u02dc": "\u0303",
    "\u00af": "\u0304", "\u02d8": "\u0306", "\u02d9": "\u0307", "\u00a8": "\u0308", "\u02da": "\u030a",
    "\u02dd": "\u030b", "\u02c7": "\u030c", "\u00b8": "\u0327", "\u02db": "\u0328",
}  # fmt: skip
_DOTLESS = {"\u0131": "i", "\u0237": "j"}


@dataclass(slots=True)
class Glyph:
    char: str
    box: Box  # as reported by the font, can be much taller than the ink
    tight: Box  # trimmed to the usual ink height
    u: float  # position along the writing direction
    v: float  # position across it
    width: float
    size: float
    direction: tuple[float, float]
    synthetic: bool
    row: int = -1
    is_accent: bool = False  # sits on another letter, see ``accents``
    accents: tuple[int, ...] = ()


@dataclass(slots=True)
class Reading:
    """One way to read the page: text plus the glyphs behind each character."""

    text: str
    glyphs: list[tuple[int, ...]]


@dataclass(slots=True)
class PageText:
    glyphs: list[Glyph]
    readings: list[Reading]
    ocr: bool = False

    @property
    def visible_count(self) -> int:
        return sum(1 for g in self.glyphs if not g.char.isspace())

    @property
    def unreadable_share(self) -> float:
        seen = [g for g in self.glyphs if not g.char.isspace()]
        if not seen:
            return 0.0
        bad = sum(1 for g in seen if g.char == "�" or unicodedata.category(g.char[0]) in ("Co", "Cn", "Cc"))
        return bad / len(seen)


@dataclass(frozen=True)
class Hit:
    rule_id: str
    text: str
    boxes: tuple[Box, ...]  # what gets painted black
    cores: tuple[Box, ...]  # thin strips; every glyph they touch is deleted


def read_page(page: pymupdf.Page) -> list[PageText]:
    """Read a page as drawn, and again with ActualText if that says something else."""
    everywhere = pymupdf.INFINITE_RECT()
    drawn = BASE_FLAGS | pymupdf.TEXT_IGNORE_ACTUALTEXT
    result = [_assemble(*_glyphs(page, drawn))]
    if page.get_text("text", flags=drawn, clip=everywhere) != page.get_text("text", flags=BASE_FLAGS, clip=everywhere):
        result.append(_assemble(*_glyphs(page, BASE_FLAGS)))
    return result


def read_page_ocr(page: pymupdf.Page, language: str, tessdata: str, dpi: int = 300) -> PageText:
    # On Windows, Tesseract can't open a path with accents in it, such as one
    # below C:\\Users\\José. Going there first keeps the path it sees plain.
    with contextlib.chdir(tessdata):
        textpage = page.get_textpage_ocr(flags=BASE_FLAGS, language=language, dpi=dpi, full=True, tessdata=".")
    glyphs, lines = _glyphs(page, BASE_FLAGS, textpage)
    text = _assemble(glyphs, lines)
    text.ocr = True
    return text


def _glyphs(page: pymupdf.Page, flags: int, textpage=None) -> tuple[list[Glyph], list[list[int]]]:
    if textpage is None:
        # An infinite clip also returns text parked outside the page edge.
        raw = page.get_text("rawdict", flags=flags, clip=pymupdf.INFINITE_RECT())
    else:
        raw = page.get_text("rawdict", textpage=textpage)
    glyphs: list[Glyph] = []
    lines: list[list[int]] = []
    for block in raw["blocks"]:
        for line in block.get("lines", ()):
            cos, sin = line["dir"]
            direction = (round(cos, 2), round(sin, 2))
            indexes: list[int] = []
            for span in line["spans"]:
                size = abs(span["size"]) or 1.0
                for c in span["chars"]:
                    x0, y0, x1, y1 = c["bbox"]
                    ox, oy = c["origin"]
                    width = abs((x1 - x0) * cos) + abs((y1 - y0) * sin) if abs(cos) in (0, 1) else x1 - x0
                    indexes.append(len(glyphs))
                    glyphs.append(
                        Glyph(
                            char=c["c"],
                            box=(x0, y0, x1, y1),
                            tight=_tighten((x0, y0, x1, y1), ox, oy, size, direction),
                            u=ox * cos + oy * sin,
                            v=-ox * sin + oy * cos,
                            width=width,
                            size=size,
                            direction=direction,
                            synthetic=bool(c.get("synthetic")),
                        )
                    )
            if indexes:
                lines.append(indexes)
    return glyphs, lines


def _tighten(box: Box, ox: float, oy: float, size: float, direction: tuple[float, float]) -> Box:
    x0, y0, x1, y1 = box
    up, down = 0.95 * size, 0.28 * size
    if direction == (1, 0):
        t = (x0, max(y0, oy - up), x1, min(y1, oy + down))
    elif direction == (-1, 0):
        t = (x0, max(y0, oy - down), x1, min(y1, oy + up))
    elif direction == (0, -1):  # reads bottom to top
        t = (max(x0, ox - up), y0, min(x1, ox + down), y1)
    elif direction == (0, 1):
        t = (max(x0, ox - down), y0, min(x1, ox + up), y1)
    else:
        return box
    full = min(x1 - x0, y1 - y0) if direction[0] == 0 else y1 - y0
    kept = (t[2] - t[0]) if direction[0] == 0 else t[3] - t[1]
    # Fonts with odd metrics: better too big than a box that misses the ink.
    return t if kept > 0.5 * full else box


def _assemble(glyphs: list[Glyph], lines: list[list[int]]) -> PageText:
    _attach_accents(glyphs)
    rows = _rows(glyphs)
    readings = [_stored_order(glyphs, lines)]
    visual = _visual_order(glyphs, rows)
    if visual.text != readings[0].text:
        readings.append(visual)
    return PageText(glyphs, readings)


def _attach_accents(glyphs: list[Glyph]) -> None:
    """Find the letter that each loose accent is drawn on."""
    for i, accent in enumerate(glyphs):
        if accent.char not in ACCENTS and not unicodedata.combining(accent.char[0]):
            continue
        centre = accent.u + accent.width / 2
        best, nearest = None, 0.0
        for j in range(max(0, i - 3), min(len(glyphs), i + 4)):
            letter = glyphs[j]
            if not letter.char.isalpha() or letter.direction != accent.direction or not letter.width:
                continue
            away = abs(centre - (letter.u + letter.width / 2))
            on_top = away < 0.45 * letter.width + 0.05 * letter.size
            if on_top and abs(letter.v - accent.v) < 0.9 * letter.size and (best is None or away < nearest):
                best, nearest = letter, away
        if best is not None:
            accent.is_accent = True
            best.accents += (i,)


class TextBuilder:
    """Collects normalised characters and remembers where they came from."""

    def __init__(self) -> None:
        self.chars: list[str] = []
        self.origin: list[tuple[int, ...]] = []

    def separator(self, c: str) -> None:
        self.chars.append(c)
        self.origin.append(())

    def add(self, raw: str, sources: tuple[int, ...]) -> None:
        if self.chars and raw and unicodedata.combining(raw[0]):
            merged = unicodedata.normalize("NFC", self.chars[-1] + raw)
            if len(merged) == 1:
                self.chars[-1] = merged
                self.origin[-1] += sources
                return
        for c in unicodedata.normalize("NFKC", raw):
            self.chars.append(c)
            self.origin.append(sources)

    def add_glyph(self, glyphs: list[Glyph], i: int) -> None:
        g = glyphs[i]
        char = g.char
        if g.accents and char in _DOTLESS:
            char = _DOTLESS[char]
        self.add(char, (i,))
        for k in g.accents:
            mark = glyphs[k].char
            self.add(ACCENTS.get(mark, mark), (k,))

    def done(self) -> Reading:
        return Reading("".join(self.chars), self.origin)


def _stored_order(glyphs: list[Glyph], lines: list[list[int]]) -> Reading:
    out = TextBuilder()
    previous: Glyph | None = None
    for line in lines:
        line = [i for i in line if not glyphs[i].is_accent]
        if not line:
            continue
        first = glyphs[line[0]]
        if previous is not None and not _touching(previous, first):
            out.separator("\n")
        for i in line:
            g = glyphs[i]
            # The engine can invent a space inside ActualText that has no width.
            if g.synthetic and g.char == " " and previous is not None and previous.width == 0:
                continue
            out.add_glyph(glyphs, i)
            previous = g
    return out.done()


def _touching(a: Glyph, b: Glyph) -> bool:
    return (
        a.direction == b.direction
        and abs(a.v - b.v) < 0.7 * max(a.size, b.size)  # superscripts included
        and abs(b.u - (a.u + a.width)) < 0.12 * max(a.size, b.size)
    )


def _rows(glyphs: list[Glyph]) -> list[list[int]]:
    """Group glyphs into visual lines and number them."""
    by_direction: dict[tuple[float, float], list[int]] = {}
    for i, g in enumerate(glyphs):
        by_direction.setdefault(g.direction, []).append(i)
    rows: list[list[int]] = []
    for members in by_direction.values():
        members.sort(key=lambda i: glyphs[i].v)
        current: list[int] = []
        anchor = math.nan
        for i in members:
            g = glyphs[i]
            if current and g.v - anchor > 0.3 * max(min(g.size, glyphs[current[0]].size), 0.5):
                rows.append(current)
                current = []
            if not current:
                anchor = g.v
            current.append(i)
        if current:
            rows.append(current)
    for number, row in enumerate(rows):
        row.sort(key=lambda i: glyphs[i].u)
        for i in row:
            glyphs[i].row = number
    return rows


def _visual_order(glyphs: list[Glyph], rows: list[list[int]]) -> Reading:
    out = TextBuilder()
    for number, row in enumerate(rows):
        if number:
            out.separator("\n")
        previous: Glyph | None = None
        for i in row:
            g = glyphs[i]
            if g.synthetic or g.is_accent:
                continue
            if previous is not None:
                if g.char == previous.char and abs(g.u - previous.u) < 0.2 * g.size and g.width:
                    # Poor man's bold: the same letter printed twice.
                    out.origin[-1] += (i,)
                    continue
                gap = g.u - (previous.u + previous.width)
                if gap > 1.5 * g.size:
                    out.separator(_BARRIER)
                elif gap > 0.18 * g.size:
                    out.separator(" ")
            out.add_glyph(glyphs, i)
            previous = g
    return out.done()


def find_hits(texts: list[PageText], rules: list[CompiledRule]) -> list[Hit]:
    hits: list[Hit] = []
    seen: set = set()
    for text in texts:
        for rule in rules:
            taken: list[frozenset[int]] = []
            for reading in text.readings:
                for match in rule.pattern.finditer(reading.text):
                    members = frozenset(i for s in reading.glyphs[match.start() : match.end()] for i in s)
                    if not members or any(members <= other for other in taken):
                        continue
                    taken.append(members)
                    hit = _hit(text, rule.id, match.group(), members)
                    where = (rule.id, tuple(tuple(round(v) for v in b) for b in hit.boxes))
                    if where not in seen:  # the same spot can turn up in several texts
                        seen.add(where)
                        hits.append(hit)
    return hits


def count_places(hits: list[Hit]) -> int:
    """Number of separate places, when several rules can match the same words."""

    def inside(a: Hit, b: Hit) -> bool:
        return all(
            any(o[0] - 0.5 <= i[0] and o[1] - 0.5 <= i[1] and i[2] <= o[2] + 0.5 and i[3] <= o[3] + 0.5 for o in b.boxes)
            for i in a.boxes
        )

    kept: list[Hit] = []
    for hit in sorted(hits, key=lambda h: -sum((b[2] - b[0]) * (b[3] - b[1]) for b in h.boxes)):
        if not any(inside(hit, other) for other in kept):
            kept.append(hit)
    return len(kept)


def _hit(text: PageText, rule_id: str, found: str, members: frozenset[int]) -> Hit:
    boxes: list[Box] = []
    cores: list[Box] = []
    by_row: dict[int, list[Glyph]] = {}
    for i in members:
        by_row.setdefault(text.glyphs[i].row, []).append(text.glyphs[i])
    for row in by_row.values():
        row.sort(key=lambda g: g.u)
        while row and row[-1].char.isspace():
            row.pop()
        while row and row[0].char.isspace():
            row.pop(0)
        if not row:
            continue
        if text.ocr:
            row = _whole_words(text, row)
        if 0 in row[0].direction:  # horizontal or vertical
            box = union([g.tight for g in row])
            boxes.append(_pad(box, 0.12 * row[0].size) if text.ocr else box)
            cores.extend(row_cores(row))
        else:
            boxes.extend(g.box for g in row)
            cores.extend(glyph_core(g) for g in row)
    return Hit(rule_id, " ".join(found.split()), tuple(boxes), tuple(cores))


def _whole_words(text: PageText, row: list[Glyph]) -> list[Glyph]:
    """OCR knows where words are, but only guesses where letters are."""
    line = sorted((g for g in text.glyphs if g.row == row[0].row), key=lambda g: g.u)
    start, end = line.index(row[0]), line.index(row[-1])
    while start > 0 and not line[start - 1].char.isspace():
        start -= 1
    while end < len(line) - 1 and not line[end + 1].char.isspace():
        end += 1
    return line[start : end + 1]


def union(boxes: list[Box]) -> Box:
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def _pad(b: Box, by: float) -> Box:
    return (b[0] - by, b[1] - by, b[2] + by, b[3] + by)


def row_cores(row: list[Glyph]) -> list[Box]:
    """Hair-thin strips through the middle of a run of text.

    The engine deletes every glyph whose box a redaction rectangle touches.
    Boxes of neighbouring letters and lines overlap, so a full-size rectangle
    would eat text the user never asked to remove.
    """
    horizontal = row[0].direction[1] == 0
    lo, hi = (0, 2) if horizontal else (1, 3)  # along the line
    top, bottom = (1, 3) if horizontal else (0, 2)  # across it
    ends = sorted((row[0], row[-1]), key=lambda g: g.box[lo])
    start = ends[0].box[lo] + 0.3 * (ends[0].box[hi] - ends[0].box[lo])
    stop = ends[1].box[hi] - 0.3 * (ends[1].box[hi] - ends[1].box[lo])
    tallest = max(row, key=lambda g: g.size)
    middle = (tallest.box[top] + tallest.box[bottom]) / 2
    if stop < start:
        start = stop = (start + stop) / 2
    strip = (start, middle, stop, middle) if horizontal else (middle, start, middle, stop)
    cores = [_valid(strip)]
    for g in row:  # superscripts and the like, which the strip passes by
        inset = 0.2 * (g.box[bottom] - g.box[top])
        if not g.box[top] + inset < middle < g.box[bottom] - inset:
            cores.append(glyph_core(g))
    return cores


def glyph_core(g: Glyph) -> Box:
    x0, y0, x1, y1 = g.box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    w, h = 0.15 * (x1 - x0), 0.02 * (y1 - y0)
    return _valid((cx - w, cy - h, cx + w, cy + h))


def spread_core(b: Box) -> Box:
    """A strip through one letter that covers most of its height.

    For boxes drawn tightly around the ink, whose middle may miss the box
    another engine uses for the same letter.
    """
    x0, y0, x1, y1 = b
    w, h = 0.3 * (x1 - x0), 0.3 * (y1 - y0)
    return _valid((x0 + w, y0 + h, x1 - w, y1 - h))


def _valid(b: Box) -> Box:
    """Redaction rectangles need some area, however small."""
    x0, y0, x1, y1 = b
    if x1 - x0 < 0.2:
        c = (x0 + x1) / 2
        x0, x1 = c - 0.1, c + 0.1
    if y1 - y0 < 0.2:
        c = (y0 + y1) / 2
        y0, y1 = c - 0.1, c + 0.1
    return (x0, y0, x1, y1)


def covered_share(g: Glyph, box: Box) -> float:
    """How much of a glyph disappears under a box."""
    x0, y0, x1, y1 = g.tight
    w = min(x1, box[2]) - max(x0, box[0])
    h = min(y1, box[3]) - max(y0, box[1])
    if w < 0 or h <= 0 or y1 <= y0:
        return 0.0
    if x1 - x0 <= 0:
        return 1.0 if box[0] <= x0 <= box[2] else 0.0
    return (w * h) / ((x1 - x0) * (y1 - y0))
