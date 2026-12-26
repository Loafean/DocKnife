"""Make boxes on scans cover the whole word.

On a scan, the position of text comes from OCR and is an estimate. A box that is
a pixel short leaves the tips of letters visible, and those can give a word
away. So boxes that lie on a picture grow until their edges are free of ink.
"""

from __future__ import annotations

from dataclasses import replace

import pymupdf
from PIL import Image

from .textmap import Box, Hit

_DPI = 200
_SCALE = _DPI / 72
_CONTRAST = 28  # grey levels a pixel must differ from the paper to count as ink


def cover_ink(page: pymupdf.Page, hits: list[Hit]) -> list[Hit]:
    """Return the hits, with the boxes that lie on a picture enlarged where needed."""
    pictures = [pymupdf.Rect(info["bbox"]) for info in page.get_image_info()] if hits else []
    if not pictures:
        return hits
    scan: Image.Image | None = None
    out = []
    for hit in hits:
        if any(pymupdf.Rect(box).intersects(p) for box in hit.boxes for p in pictures):
            if scan is None:
                shot = page.get_pixmap(dpi=_DPI, colorspace=pymupdf.csGRAY, alpha=False)
                scan = Image.frombytes("L", (shot.width, shot.height), shot.samples)
            hit = replace(hit, boxes=tuple(_grow(scan, box) for box in hit.boxes))
        out.append(hit)
    return out


def _grow(scan: Image.Image, box: Box) -> Box:
    short = min(box[2] - box[0], box[3] - box[1])
    limit = max(3, round(0.6 * short * _SCALE))
    x0, y0 = max(0, int(box[0] * _SCALE)), max(0, int(box[1] * _SCALE))
    x1, y1 = min(scan.width, int(box[2] * _SCALE) + 1), min(scan.height, int(box[3] * _SCALE) + 1)
    if x0 >= x1 or y0 >= y1:
        return box
    around = scan.crop((max(0, x0 - limit), max(0, y0 - limit), min(scan.width, x1 + limit), min(scan.height, y1 + limit)))
    histogram = around.histogram()
    paper = max(range(256), key=histogram.__getitem__)

    def ink(*area: int) -> bool:
        low, high = scan.crop(area).getextrema()
        return paper - low > _CONTRAST or high - paper > _CONTRAST

    # Look past the gap between two letters, but not as far as the next word;
    # and past the gap below the dot of an i, but not as far as the next line.
    beside, above = max(1, round(0.13 * short * _SCALE)), max(1, round(0.08 * short * _SCALE))

    # Growing one side can bring new ink to another, so go round until it is quiet.
    grown = [0, 0, 0, 0]
    moved = True
    while moved:
        moved = False
        if y0 > 0 and grown[0] < limit and ink(x0, max(0, y0 - above), x1, y0):
            y0, grown[0], moved = y0 - 1, grown[0] + 1, True
        if y1 < scan.height and grown[1] < limit and ink(x0, y1, x1, min(scan.height, y1 + above)):
            y1, grown[1], moved = y1 + 1, grown[1] + 1, True
        if x0 > 0 and grown[2] < limit and ink(max(0, x0 - beside), y0, x0, y1):
            x0, grown[2], moved = x0 - 1, grown[2] + 1, True
        if x1 < scan.width and grown[3] < limit and ink(x1, y0, min(scan.width, x1 + beside), y1):
            x1, grown[3], moved = x1 + 1, grown[3] + 1, True
    edge = 1  # a pixel of paper around the last ink
    return ((x0 - edge) / _SCALE, (y0 - edge) / _SCALE, (x1 + edge) / _SCALE, (y1 + edge) / _SCALE)
