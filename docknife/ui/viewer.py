"""One page up close: check what gets removed and draw boxes by hand."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QKeySequence, QPainter, QPalette, QPen, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QGraphicsPixmapItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from ..workspace import Workspace
from . import render
from .grid import ACCENT


class PageViewer(QDialog):
    def __init__(self, workspace: Workspace, row: int, hit_boxes, parent=None) -> None:
        """``hit_boxes(item)`` gives the boxes the rules produce for a page."""
        super().__init__(parent)
        self.workspace = workspace
        self.hit_boxes = hit_boxes
        self.row = row
        self.zoom = 0.0  # 0 fits the page to the window
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.resize(860, 900)

        self.canvas = _Canvas()
        self.canvas.drawn.connect(self._add_box)
        self.canvas.delete_pressed.connect(self._delete_boxes)

        self.back = QPushButton("Previous", autoDefault=False)
        self.next = QPushButton("Next", autoDefault=False)
        self.back.clicked.connect(lambda: self.go(self.row - 1))
        self.next.clicked.connect(lambda: self.go(self.row + 1))
        self.label = QLabel()
        self.result = QCheckBox("Show as exported")
        self.result.toggled.connect(self.draw)
        smaller = QPushButton("−", autoDefault=False, toolTip="Zoom out")
        bigger = QPushButton("+", autoDefault=False, toolTip="Zoom in")
        fit = QPushButton("Fit", autoDefault=False)
        for button in (smaller, bigger, fit):
            button.setFixedWidth(40)
        smaller.clicked.connect(lambda: self._zoom(1 / 1.25))
        bigger.clicked.connect(lambda: self._zoom(1.25))
        fit.clicked.connect(lambda: self._zoom(0))
        bar = QHBoxLayout()
        for widget in (self.back, self.next, self.label):
            bar.addWidget(widget)
        bar.addStretch(1)
        for widget in (self.result, smaller, bigger, fit):
            bar.addWidget(widget)

        hint = QLabel("Drag across the page to black out an area. Click a box and press Delete to take it away.")
        hint.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addLayout(bar)
        layout.addWidget(self.canvas, 1)
        layout.addWidget(hint)

        QShortcut(QKeySequence(Qt.Key.Key_PageUp), self, lambda: self.go(self.row - 1))
        QShortcut(QKeySequence(Qt.Key.Key_PageDown), self, lambda: self.go(self.row + 1))
        QShortcut(QKeySequence.StandardKey.Undo, self, self._undo)
        QShortcut(QKeySequence.StandardKey.Redo, self, self._redo)
        self.canvas.setFocus()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.draw()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.isVisible() and not self.zoom:
            self.draw()

    @property
    def item(self):
        return self.workspace.items[self.row]

    def go(self, row: int) -> None:
        if 0 <= row < len(self.workspace.items):
            self.row = row
            self.draw()

    def scale(self) -> float:
        if self.zoom:
            return self.zoom
        w, h = render.view_size(self.item)
        area = self.canvas.viewport().size()
        return max(0.1, min((area.width() - 24) / w, (area.height() - 24) / h))

    def _zoom(self, factor: float) -> None:
        self.zoom = min(8.0, max(0.1, self.scale() * factor)) if factor else 0.0
        self.draw()

    def draw(self) -> None:
        if not self.workspace.items:
            self.close()
            return
        self.row = min(self.row, len(self.workspace.items) - 1)
        scale = self.scale()
        ratio = self.devicePixelRatioF()
        picture = render.render(self.item, self.workspace.sources, scale * ratio)
        picture.setDevicePixelRatio(ratio)
        transform = render.base_to_view(self.item, scale)
        final = self.result.isChecked()
        self.canvas.show_page(
            picture,
            [transform.mapRect(render.to_rect(b)) for b in self.hit_boxes(self.item)],
            [transform.mapRect(render.to_rect(b)) for b in self.item.boxes],
            final,
        )
        total = len(self.workspace.items)
        self.label.setText(f"Page {self.row + 1} of {total}")
        self.setWindowTitle(f"Page {self.row + 1}")
        self.back.setEnabled(self.row > 0)
        self.next.setEnabled(self.row < total - 1)

    def _add_box(self, rect: QRectF) -> None:
        back, _ok = render.base_to_view(self.item, self.scale()).inverted()
        box = render.to_box(back.mapRect(rect).intersected(render.to_rect(self.item.crop)))
        self.workspace.set_boxes(self.item.uid, (*self.item.boxes, box), "Draw box")
        self.draw()

    def _delete_boxes(self, numbers: list[int]) -> None:
        keep = tuple(b for i, b in enumerate(self.item.boxes) if i not in numbers)
        self.workspace.set_boxes(self.item.uid, keep, "Remove box")
        self.draw()

    def _undo(self) -> None:
        self.workspace.undo()
        self.draw()

    def _redo(self) -> None:
        self.workspace.redo()
        self.draw()


class _Canvas(QGraphicsView):
    drawn = Signal(QRectF)
    delete_pressed = Signal(list)

    def __init__(self) -> None:
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setBackgroundBrush(self.palette().color(QPalette.ColorRole.Window).darker(112))
        self.setCursor(Qt.CursorShape.CrossCursor)
        self._start: QPointF | None = None
        self._rubber: QGraphicsRectItem | None = None
        self._page = QRectF()

    def show_page(self, picture, hits: list[QRectF], boxes: list[QRectF], final: bool) -> None:
        scene = self.scene()
        scene.clear()
        self._rubber = None
        self._start = None
        page = QGraphicsPixmapItem(picture)
        page.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        scene.addItem(page)
        self._page = page.boundingRect()
        scene.setSceneRect(self._page.adjusted(-8, -8, 8, 8))
        tint = QColor(ACCENT)
        tint.setAlphaF(0.35)
        for rect in hits:
            mark = scene.addRect(rect, QPen(ACCENT, 1), QBrush(QColor("black") if final else tint))
            if final:
                mark.setPen(Qt.PenStyle.NoPen)
            mark.setToolTip("Found by a rule")
        shade = QColor("black")
        shade.setAlphaF(1.0 if final else 0.6)
        for number, rect in enumerate(boxes):
            mark = scene.addRect(rect, QPen(QColor("black"), 1), QBrush(shade))
            mark.setFlag(QGraphicsRectItem.GraphicsItemFlag.ItemIsSelectable)
            mark.setData(0, number)

    def mousePressEvent(self, event) -> None:
        spot = self.mapToScene(event.position().toPoint())
        under = self.itemAt(event.position().toPoint())
        on_box = under is not None and under.data(0) is not None
        if event.button() == Qt.MouseButton.LeftButton and not on_box:
            self.scene().clearSelection()
            self._start = spot
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._start is None:
            super().mouseMoveEvent(event)
            return
        rect = QRectF(self._start, self.mapToScene(event.position().toPoint())).normalized() & self._page
        if self._rubber is None:
            self._rubber = self.scene().addRect(rect, QPen(QColor("black"), 1, Qt.PenStyle.DashLine), QColor(0, 0, 0, 70))
        self._rubber.setRect(rect)

    def mouseReleaseEvent(self, event) -> None:
        if self._start is None:
            super().mouseReleaseEvent(event)
            return
        rect = self._rubber.rect() if self._rubber else QRectF()
        self._start = None
        if self._rubber:
            self.scene().removeItem(self._rubber)
            self._rubber = None
        if rect.width() > 3 and rect.height() > 3:
            self.drawn.emit(rect)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            numbers = [i.data(0) for i in self.scene().selectedItems() if i.data(0) is not None]
            if numbers:
                self.delete_pressed.emit(numbers)
            return
        super().keyPressEvent(event)
