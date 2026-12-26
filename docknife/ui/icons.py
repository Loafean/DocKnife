"""Line icons, drawn in the text colour of the current theme."""

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

_PATHS = {
    "add": '<path d="M13 3H6v18h12V8z"/><path d="M13 3v5h5M12 11v6M9 14h6"/>',
    "left": '<path d="M5 5v5h5"/><path d="M5.6 10A7.5 7.5 0 1 1 4.5 14"/>',
    "right": '<path d="M19 5v5h-5"/><path d="M18.4 10A7.5 7.5 0 1 0 19.5 14"/>',
    "delete": '<path d="M4 7h16M9 7V4h6v3M6.5 7l1 13h9l1-13M10 11v5.5M14 11v5.5"/>',
    "undo": '<path d="M8 5L4 9l4 4"/><path d="M4 9h10a5.5 5.5 0 0 1 0 11H9"/>',
    "redo": '<path d="M16 5l4 4-4 4"/><path d="M20 9H10a5.5 5.5 0 0 0 0 11h5"/>',
    "open": '<circle cx="11" cy="11" r="6.5"/><path d="M16 16l5 5"/>',
    "export": '<path d="M12 15V4M8 8l4-4 4 4"/><path d="M5 13v7h14v-7"/>',
    "redact": '<path d="M6 3h12v18H6z"/><path d="M9 7.5h6M9 16.5h4"/><path d="M8.6 12h6.8" stroke-width="3.6"/>',
}


def icon(name: str, color: QColor | None = None) -> QIcon:
    palette = QApplication.palette()
    result = QIcon()
    normal = color or palette.color(QPalette.ColorRole.ButtonText)
    faded = QColor(normal)
    faded.setAlphaF(0.35)
    for mode, shade in ((QIcon.Mode.Normal, normal), (QIcon.Mode.Disabled, faded)):
        for size in (20, 40):
            result.addPixmap(_draw(_PATHS[name], shade, size), mode)
    return result


def _draw(body: str, color: QColor, size: int) -> QPixmap:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        f'stroke="{color.name()}" stroke-opacity="{color.alphaF()}" stroke-width="1.7" '
        f'stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    )
    return render_svg(svg, size)


def render_svg(svg: str, size: int) -> QPixmap:
    pixmap = QPixmap(QSize(size, size))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(0, 0, size, size))
    painter.end()
    return pixmap
