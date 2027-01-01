"""The wall of page thumbnails."""

from __future__ import annotations

from collections import OrderedDict

from PySide6.QtCore import QAbstractListModel, QMimeData, QModelIndex, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QDrag, QFont, QFontMetrics, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QListView, QStyle, QStyledItemDelegate

from ..api import origin_label
from ..export import PageItem
from ..source import Source
from ..workspace import Workspace
from . import render

PAGES_MIME = "application/x-docknife-pages"
ACCENT = QColor("#c8322b")
ItemRole = Qt.ItemDataRole.UserRole


def origin_text(item: PageItem, sources: dict[int, Source], metrics: QFontMetrics, width: int) -> str:
    """Where a page came from, such as “letter.pdf · 4/15”. Only the name is shortened to fit, never the number."""
    name, number = origin_label(item, sources)
    if not name:
        return ""
    tail = f" · {number}"
    short = metrics.elidedText(name, Qt.TextElideMode.ElideMiddle, width - metrics.horizontalAdvance(tail))
    return short + tail if short.strip("…") else number


class PageModel(QAbstractListModel):
    def __init__(self, workspace: Workspace) -> None:
        super().__init__()
        self.workspace = workspace
        self.items: tuple[PageItem, ...] = ()

    def refresh(self) -> None:
        self.beginResetModel()
        self.items = self.workspace.items
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.items)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self.items):
            return None
        item = self.items[index.row()]
        if role == ItemRole:
            return item
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            return f"Page {index.row() + 1}"
        if role == Qt.ItemDataRole.ToolTipRole:
            if item.source is None:
                return "Blank page"
            source = self.workspace.sources[item.source]
            return f"{source.name}, page {item.page + 1} of {len(source.pages)}"
        return None

    def flags(self, index):
        base = super().flags(index)
        return base | Qt.ItemFlag.ItemIsDragEnabled if index.isValid() else base


class PageGrid(QListView):
    files_dropped = Signal(list, int)
    pages_moved = Signal(set, int)
    page_opened = Signal(int)

    def __init__(self, workspace: Workspace, size: int) -> None:
        super().__init__()
        self.workspace = workspace
        self.pages = PageModel(workspace)
        self.setModel(self.pages)
        self.setItemDelegate(_PageDelegate(self))
        # ListMode with wrapping keeps the model in charge of the order;
        # IconMode would let pages float to wherever they are dropped.
        self.setViewMode(QListView.ViewMode.ListMode)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setSelectionRectVisible(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.setFrameShape(QListView.Shape.NoFrame)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        self.setAccessibleName("Pages")
        colors = self.palette()
        colors.setColor(QPalette.ColorRole.Base, colors.color(QPalette.ColorRole.Window).darker(104))
        self.setPalette(colors)
        self.doubleClicked.connect(lambda index: self.page_opened.emit(index.row()))

        self.black: dict[int, list] = {}  # uid -> boxes to show
        self.counts: dict[int, int] = {}
        self.badges: dict[int, str] = {}
        self._drop_at: int | None = None
        self._drop_after = False  # show the marker behind the previous page instead
        self._thumbs: OrderedDict[tuple, tuple[float, QPixmap]] = OrderedDict()
        self._wanted: OrderedDict[tuple, tuple[PageItem, float]] = OrderedDict()
        self._timer = QTimer(self, interval=0, singleShot=True)
        self._timer.timeout.connect(self._render_next)
        self.thumb = size
        self.set_thumb(size)

    # --- looks ---

    def set_thumb(self, size: int) -> None:
        self.thumb = size
        self._wanted.clear()
        self.setGridSize(QSize(size + 28, round(size * 1.28) + 56))
        self.viewport().update()

    def selected_uids(self) -> set[int]:
        return {i.data(ItemRole).uid for i in self.selectedIndexes()}

    def select_uids(self, uids: set[int], scroll: bool = True) -> None:
        from PySide6.QtCore import QItemSelection, QItemSelectionModel

        chosen = QItemSelection()
        first = None
        for row, item in enumerate(self.pages.items):
            if item.uid in uids:
                index = self.pages.index(row)
                chosen.select(index, index)
                first = first or index
        self.selectionModel().select(chosen, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        if first:
            self.selectionModel().setCurrentIndex(first, QItemSelectionModel.SelectionFlag.NoUpdate)
            if scroll:
                self.scrollTo(first)

    def refresh(self, select: set[int] | None = None) -> None:
        keep = self.selected_uids() if select is None else select
        at = self.verticalScrollBar().value()
        self.pages.refresh()
        self.doItemsLayout()
        self.verticalScrollBar().setValue(at)
        self.select_uids(keep, scroll=select is not None)

    def picture(self, item: PageItem, scale: float) -> QPixmap | None:
        """The thumbnail if there is one; a better one is queued when needed."""
        key = (item.source, item.page, item.rotation, item.crop, item.width if item.source is None else 0)
        known = self._thumbs.get(key)
        if known:
            self._thumbs.move_to_end(key)
        if known is None or abs(known[0] - scale) > 0.01 * scale:
            self._wanted[key] = (item, scale)
            self._wanted.move_to_end(key)
            self._timer.start()
        return known[1] if known else None

    def busy(self) -> bool:
        return bool(self._wanted)

    def _render_next(self) -> None:
        if not self._wanted:
            return
        key, (item, scale) = self._wanted.popitem()  # latest first: that's what is on screen
        if item.source is None or item.source in self.workspace.sources:
            self._thumbs[key] = (scale, render.render(item, self.workspace.sources, scale))
            while len(self._thumbs) > 400:
                self._thumbs.popitem(last=False)
        while len(self._wanted) > 120:
            self._wanted.popitem(last=False)
        self.viewport().update()
        if self._wanted:
            self._timer.start()

    # --- drag and drop ---

    def startDrag(self, actions) -> None:
        uids = self.selected_uids()
        if not uids:
            return
        data = QMimeData()
        data.setData(PAGES_MIME, ",".join(map(str, uids)).encode())
        drag = QDrag(self)
        drag.setMimeData(data)
        drag.setPixmap(self._drag_picture(len(uids)))
        drag.setHotSpot(QPoint(12, 12))
        drag.exec(Qt.DropAction.MoveAction)
        self._drop_at = None
        self.viewport().update()

    def _drag_picture(self, count: int) -> QPixmap:
        label = "1 page" if count == 1 else f"{count} pages"
        width = self.fontMetrics().horizontalAdvance(label) + 24
        pixmap = QPixmap(width, 28)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(self.palette().color(QPalette.ColorRole.Highlight))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(pixmap.rect(), 6, 6)
        painter.setPen(self.palette().color(QPalette.ColorRole.HighlightedText))
        painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, label)
        painter.end()
        return pixmap

    def _accepts(self, mime: QMimeData) -> bool:
        return mime.hasFormat(PAGES_MIME) or any(url.isLocalFile() for url in mime.urls())

    def dragEnterEvent(self, event) -> None:
        if self._accepts(event.mimeData()):
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        if not self._accepts(event.mimeData()):
            event.ignore()
            return
        self._drop_at, self._drop_after = self._landing(event.position().toPoint())
        self._scroll_near_edge(event.position().y())
        self.viewport().update()
        event.acceptProposedAction()

    def dragLeaveEvent(self, event) -> None:
        self._drop_at = None
        self.viewport().update()

    def dropEvent(self, event) -> None:
        at = self.position_at(event.position().toPoint())
        self._drop_at = None
        self.viewport().update()
        mime = event.mimeData()
        if mime.hasFormat(PAGES_MIME):
            event.acceptProposedAction()
            uids = {int(n) for n in bytes(mime.data(PAGES_MIME)).decode().split(",")}
            self.pages_moved.emit(uids, at)
        elif self._accepts(mime):
            event.acceptProposedAction()
            self.files_dropped.emit([u.toLocalFile() for u in mime.urls() if u.isLocalFile()], at)

    def _scroll_near_edge(self, y: float) -> None:
        bar, zone = self.verticalScrollBar(), 48
        if y < zone:
            bar.setValue(bar.value() - round(zone - y) // 2)
        elif y > self.viewport().height() - zone:
            bar.setValue(bar.value() + round(y - self.viewport().height() + zone) // 2)

    def _columns(self) -> int:
        count = self.pages.rowCount()
        if not count:
            return 1
        top = self.visualRect(self.pages.index(0)).top()
        columns = 1
        while columns < count and self.visualRect(self.pages.index(columns)).top() == top:
            columns += 1
        return columns

    def position_at(self, point: QPoint) -> int:
        """Index before which something dropped here should land."""
        return self._landing(point)[0]

    def _landing(self, point: QPoint) -> tuple[int, bool]:
        count = self.pages.rowCount()
        if not count:
            return 0, False
        origin, cell, columns = self.visualRect(self.pages.index(0)).topLeft(), self.gridSize(), self._columns()
        row = max(0, (point.y() - origin.y()) // cell.height())
        column = min(columns, max(0, round((point.x() - origin.x()) / cell.width())))
        at = min(count, row * columns + column)
        return at, at == count or (column == columns and at > 0)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._drop_at is None or not self.pages.rowCount():
            return
        behind = self._drop_after or self._drop_at >= self.pages.rowCount()
        rect = self.visualRect(self.pages.index(self._drop_at - 1 if behind else self._drop_at))
        x = rect.right() if behind else max(rect.left(), 2)
        pen = QPen(self.palette().color(QPalette.ColorRole.Highlight), 4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter = QPainter(self.viewport())
        painter.setPen(pen)
        painter.drawLine(x, rect.top() + 10, x, rect.bottom() - 30)
        painter.end()


class _PageDelegate(QStyledItemDelegate):
    def __init__(self, grid: PageGrid) -> None:
        super().__init__(grid)
        self.grid = grid

    def sizeHint(self, option, index) -> QSize:
        return self.grid.gridSize()

    def paint(self, painter: QPainter, option, index) -> None:
        item: PageItem = index.data(ItemRole)
        grid = self.grid
        cell: QRect = option.rect
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        palette = option.palette
        painter.save()
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)

        frame = QRectF(cell).adjusted(4, 4, -4, -4)
        if selected:
            tint = QColor(palette.color(QPalette.ColorRole.Highlight))
            painter.setPen(QPen(tint, 2))
            tint.setAlphaF(0.16)
            painter.setBrush(tint)
            painter.drawRoundedRect(frame, 7, 7)

        room = QRectF(cell.left() + 14, cell.top() + 14, grid.thumb, round(grid.thumb * 1.28))
        w, h = render.view_size(item)
        scale = min(room.width() / w, room.height() / h)
        paper = QRectF(0, 0, w * scale, h * scale)
        paper.moveCenter(room.center())

        shadow = QColor(0, 0, 0, 40)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(shadow)
        painter.drawRect(paper.translated(1.5, 2))
        painter.setBrush(QColor("white"))
        painter.drawRect(paper)
        picture = grid.picture(item, scale * grid.devicePixelRatioF())
        if picture:
            painter.drawPixmap(paper, picture, QRectF(picture.rect()))

        painter.setClipRect(paper)
        painter.setBrush(QColor("black"))
        transform = render.base_to_view(item, scale)
        for box in grid.black.get(item.uid, ()):
            painter.drawRect(transform.mapRect(render.to_rect(box)).translated(paper.topLeft()))
        painter.setClipping(False)
        painter.setPen(QPen(QColor(0, 0, 0, 60), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(paper)

        count = grid.counts.get(item.uid, 0)
        if count:
            self._pill(painter, paper.topRight(), str(count), ACCENT, right=True)
        badge = grid.badges.get(item.uid)
        if badge:
            self._pill(painter, paper.topLeft(), badge, QColor("#8a5a00"), right=False)

        foot = QRectF(cell.left() + 10, room.bottom() + 6, cell.width() - 20, 16)
        painter.setPen(palette.color(QPalette.ColorRole.Text))
        font = QFont(option.font)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(foot, Qt.AlignmentFlag.AlignCenter, str(index.row() + 1))
        if item.source is not None:
            faint = QColor(palette.color(QPalette.ColorRole.Text))
            faint.setAlphaF(0.62)
            painter.setPen(faint)
            small = QFont(option.font)
            small.setPointSizeF(max(7.0, option.font.pointSizeF() - 1))
            painter.setFont(small)
            text = origin_text(item, grid.workspace.sources, painter.fontMetrics(), int(foot.width()))
            painter.drawText(foot.translated(0, 16), Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()

    @staticmethod
    def _pill(painter: QPainter, corner, label: str, color: QColor, right: bool) -> None:
        font = QFont(painter.font())
        font.setBold(True)
        font.setPointSizeF(max(7.5, font.pointSizeF() - 0.5))
        painter.setFont(font)
        width = max(20, painter.fontMetrics().horizontalAdvance(label) + 12)
        rect = QRectF(0, 0, width, 19)
        rect.moveTopRight(corner) if right else rect.moveTopLeft(corner)
        rect.translate(6 if right else -6, -7)
        painter.setPen(QPen(QColor("white"), 1.5))
        painter.setBrush(color)
        painter.drawRoundedRect(rect, 9, 9)
        painter.setPen(QColor("white"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
