"""Drawing pages, and translating between base space and the screen."""

from __future__ import annotations

import pymupdf
from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPixmap, QTransform

from .. import api
from ..api import view_size as view_size  # used by the grid and the viewer
from ..export import PageItem
from ..source import Source
from ..textmap import Box


def base_to_view(item: PageItem, scale: float = 1.0) -> QTransform:
    """Maps base-space points to the rotated, cropped and scaled picture."""
    return QTransform(*api.base_to_view(item, scale))


def to_rect(box: Box) -> QRectF:
    return QRectF(box[0], box[1], box[2] - box[0], box[3] - box[1])


def to_box(rect: QRectF) -> Box:
    return (rect.left(), rect.top(), rect.right(), rect.bottom())


def render(item: PageItem, sources: dict[int, Source], scale: float) -> QPixmap:
    w, h = view_size(item)
    if item.source is None:
        blank = QPixmap(max(1, round(w * scale)), max(1, round(h * scale)))
        blank.fill("white")
        return blank
    page = sources[item.source].doc[item.page]
    matrix = pymupdf.Matrix(scale, scale).prerotate(item.rotation)
    picture = page.get_pixmap(matrix=matrix, clip=pymupdf.Rect(item.crop), alpha=False)
    image = QImage(picture.samples, picture.width, picture.height, picture.stride, QImage.Format.Format_RGB888)
    return QPixmap.fromImage(image.copy())
