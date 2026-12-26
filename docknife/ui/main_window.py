"""The main window ties the page grid, the rules and the export together."""

from __future__ import annotations

import os

from PySide6.QtCore import QByteArray, QStandardPaths, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSplitter,
    QStackedWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from .. import APP_NAME, __version__
from ..api import Session, describe, find_tessdata
from ..api import count_text as _count
from ..api import pages_text as _pages
from ..export import Cancelled, ExportError, PageItem, Redaction, Report
from ..rules import RuleError
from ..settings import Settings
from ..source import IMAGE_SUFFIXES, PasswordNeeded, Source, UnreadableFile
from ..workspace import Workspace
from .grid import PageGrid
from .icons import icon
from .rules_panel import RulesPanel
from .viewer import PageViewer

_MM = 72 / 25.4
_OPEN_FILTER = "PDF and images (*.pdf " + " ".join("*" + s for s in IMAGE_SUFFIXES) + ");;All files (*)"


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings) -> None:
        super().__init__()
        self.settings = settings
        self.session = Session(settings, find_tessdata())
        self.workspace.on_change = self._arrangement_changed
        self.clipboard: list[PageItem] = []
        self._select_next: set[int] | None = None

        self.grid = PageGrid(self.workspace, settings.thumb_size)
        self.grid.files_dropped.connect(self.open_files)
        self.grid.pages_moved.connect(self._move)
        self.grid.page_opened.connect(self.view_page)
        self.grid.selectionModel().selectionChanged.connect(self._update_actions)
        self.panel = RulesPanel(settings)
        self.panel.changed.connect(self._rules_changed)
        self.panel.ocr_requested.connect(self.run_ocr)

        self.stack = QStackedWidget()
        self.stack.addWidget(_Welcome(self))
        self.stack.addWidget(self.grid)
        self.splitter = QSplitter()
        self.splitter.addWidget(self.stack)
        self.splitter.addWidget(self.panel)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setCollapsible(0, False)
        self.splitter.setCollapsible(1, False)
        self.splitter.setSizes([880, 310])
        self.setCentralWidget(self.splitter)
        self.status = QLabel()
        self.statusBar().addWidget(self.status, 1)

        self._build_actions()
        self.resize(1200, 800)
        if settings.window:
            self.restoreGeometry(QByteArray.fromBase64(settings.window.encode()))
        if settings.splitter:
            self.splitter.restoreState(QByteArray.fromBase64(settings.splitter.encode()))

        self._scan_timer = QTimer(self, interval=0, singleShot=True)
        self._scan_timer.timeout.connect(self._scan_next)
        self._save_timer = QTimer(self, interval=400, singleShot=True)
        self._save_timer.timeout.connect(self._save_settings)
        self.setAcceptDrops(True)
        self._rules_changed(save=False)
        self._arrangement_changed()
        if settings.problem:
            QTimer.singleShot(0, lambda: QMessageBox.warning(self, APP_NAME, settings.problem))

    @property
    def workspace(self) -> Workspace:
        return self.session.workspace

    @property
    def tessdata(self) -> tuple[str, str] | None:
        return self.session.tessdata

    @tessdata.setter
    def tessdata(self, value: tuple[str, str] | None) -> None:
        self.session.tessdata = value

    # --- menus ---

    def _build_actions(self) -> None:
        bar = QToolBar("Main", movable=False)
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        bar.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.addToolBar(bar)
        keys = QKeySequence.StandardKey

        def make(text, slot, shortcut=None, picture=None, short=None, tip=None) -> QAction:
            action = QAction(text, self)
            action.triggered.connect(lambda _checked=False: slot())
            if shortcut is not None:
                action.setShortcut(shortcut)
            if picture:
                action.setIcon(icon(picture))
            if short:
                action.setIconText(short)
            if tip:
                action.setToolTip(tip)
            return action

        selected = self.grid.selected_uids
        self.a_open = make("Add files…", self.choose_files, keys.Open, "add", "Add files")
        self.a_export = make("Export…", self.export_all, keys.Save, "export", "Export")
        self.a_export_selected = make("Export selected pages…", self.export_selected, "Ctrl+Shift+S")
        self.a_export_single = make("Export every page as its own file…", self.export_single_pages)
        self.a_clear = make("Close all files", self.clear, "Ctrl+W")
        self.a_quit = make("Quit", self.close, keys.Quit)
        self.a_undo = make("Undo", lambda: self.workspace.undo(), keys.Undo, "undo")
        self.a_redo = make("Redo", lambda: self.workspace.redo(), keys.Redo, "redo")
        self.a_cut = make("Cut", self._cut, keys.Cut)
        self.a_copy = make("Copy", self._copy, keys.Copy)
        self.a_paste = make("Paste", self._paste, keys.Paste)
        self.a_duplicate = make("Duplicate", self._duplicate, "Ctrl+D")
        self.a_delete = make("Delete pages", lambda: self.workspace.delete(selected()), keys.Delete, "delete", "Delete")
        self.a_all = make("Select all", self.grid.selectAll, keys.SelectAll)
        self.a_odd = make("Select odd pages", lambda: self._select_every(0))
        self.a_even = make("Select even pages", lambda: self._select_every(1))
        self.a_view = make("Open page", self._view_selected, "Return", "open", "View page")
        self.a_left = make("Rotate left", lambda: self.workspace.rotate(selected(), -90), "Ctrl+Left", "left")
        self.a_right = make("Rotate right", lambda: self.workspace.rotate(selected(), 90), "Ctrl+Right", "right")
        self.a_reverse = make("Reverse order", lambda: self.workspace.reverse(selected()))
        self.a_crop = make("Crop…", self._crop)
        self.a_blank = make("Insert blank page", self._insert_blank)
        self.a_about = make(f"About {APP_NAME}", self._about)

        menus = self.menuBar()
        file = menus.addMenu("&File")
        file.addActions([self.a_open])
        file.addSeparator()
        file.addActions([self.a_export, self.a_export_selected, self.a_export_single])
        file.addSeparator()
        file.addActions([self.a_clear, self.a_quit])
        edit = menus.addMenu("&Edit")
        edit.addActions([self.a_undo, self.a_redo])
        edit.addSeparator()
        edit.addActions([self.a_cut, self.a_copy, self.a_paste, self.a_duplicate, self.a_delete])
        edit.addSeparator()
        edit.addActions([self.a_all, self.a_odd, self.a_even])
        page = menus.addMenu("&Pages")
        page.addActions([self.a_view, self.a_left, self.a_right, self.a_crop, self.a_reverse, self.a_blank])
        menus.addMenu("&Help").addActions([self.a_about])

        # Shortcuts such as Delete and Ctrl+V belong to the pages; while a rule
        # is being typed they must keep their normal meaning.
        for action in (self.a_delete, self.a_view, self.a_cut, self.a_copy, self.a_paste, self.a_all, self.a_left,
                       self.a_right, self.a_duplicate):  # fmt: skip
            action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        separator = lambda: _separator(self)
        self.grid.addActions([
            self.a_view, separator(), self.a_left, self.a_right, self.a_crop, separator(), self.a_cut, self.a_copy,
            self.a_paste, self.a_duplicate, self.a_delete, separator(), self.a_all, self.a_odd, self.a_even,
            self.a_reverse, self.a_blank, separator(), self.a_export_selected,
        ])  # fmt: skip

        for action in (self.a_open, None, self.a_undo, self.a_redo, None, self.a_left, self.a_right, self.a_delete,
                       None, self.a_view):  # fmt: skip
            bar.addSeparator() if action is None else bar.addAction(action)
        for action in (self.a_undo, self.a_redo, self.a_left, self.a_right):
            bar.widgetForAction(action).setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        gap = QWidget()
        gap.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        bar.addWidget(gap)
        slider = QSlider(Qt.Orientation.Horizontal, minimum=110, maximum=420, value=self.settings.thumb_size)
        slider.setFixedWidth(120)
        slider.setToolTip("Size of the thumbnails")
        slider.setAccessibleName("Size of the thumbnails")
        slider.valueChanged.connect(self._thumb_size)
        bar.addWidget(slider)
        bar.addSeparator()
        bar.addAction(self.a_export)

    def _update_actions(self, *_args) -> None:
        some = bool(self.workspace.items)
        chosen = len(self.grid.selectedIndexes())
        for action in (self.a_export, self.a_export_single, self.a_clear, self.a_all, self.a_odd, self.a_even):
            action.setEnabled(some)
        for action in (self.a_cut, self.a_copy, self.a_duplicate, self.a_delete, self.a_left, self.a_right, self.a_crop,
                       self.a_export_selected, self.a_view):  # fmt: skip
            action.setEnabled(chosen > 0)
        self.a_reverse.setEnabled(chosen > 1)
        self.a_paste.setEnabled(bool(self.clipboard))
        undo, redo = self.workspace.undo_label(), self.workspace.redo_label()
        self.a_undo.setEnabled(undo is not None)
        self.a_redo.setEnabled(redo is not None)
        self.a_undo.setText(f"Undo {undo.lower()}" if undo else "Undo")
        self.a_redo.setText(f"Redo {redo.lower()}" if redo else "Redo")
        self._update_status()

    # --- files in ---

    def choose_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Add files", self.settings.last_folder, _OPEN_FILTER)
        if paths:
            self.open_files(paths, self._after_selection() if self.grid.selected_uids() else None)

    def open_files(self, paths: list[str], at: int | None = None) -> None:
        sources, problems, notes = [], [], []
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for path in paths:
                try:
                    source = self._open_one(path)
                except UnreadableFile as exc:
                    problems.append(f"{os.path.basename(path)}: {exc}")
                    continue
                except Exception as exc:  # a broken file must not take the app down
                    problems.append(f"{os.path.basename(path)}: can't be opened ({exc}).")
                    continue
                if source is None:
                    continue
                sources.append(source)
                if source.hidden_layers:
                    notes.append(f"{source.name}: {source.hidden_layers} hidden layer(s) were left out.")
        finally:
            QApplication.restoreOverrideCursor()
        if sources:
            self._save_timer.start()
            was_empty = not self.workspace.items
            self._select_next = set()
            new = self.session.add(sources, at)
            if not was_empty and new:
                self.grid.select_uids(set(new))
        if problems:
            QMessageBox.warning(self, "Not added", "\n".join(problems))
        if notes:
            self.statusBar().showMessage("  ".join(notes), 12000)

    def _open_one(self, path: str) -> Source | None:
        password = None
        while True:
            try:
                return self.session.open(path, password)
            except PasswordNeeded as need:
                QApplication.setOverrideCursor(Qt.CursorShape.ArrowCursor)
                prompt = "That password is not right. Try again:" if need.wrong else "This file needs a password:"
                password, ok = QInputDialog.getText(self, os.path.basename(path), prompt, QLineEdit.EchoMode.Password)
                QApplication.restoreOverrideCursor()
                if not ok:
                    return None

    def dragEnterEvent(self, event) -> None:
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        self.open_files([u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()])

    def clear(self) -> None:
        if self._may_discard():
            self.session.new_workspace()
            self.grid.workspace = self.grid.pages.workspace = self.workspace
            self.clipboard = []
            self._arrangement_changed()

    # --- page actions ---

    def _after_selection(self) -> int:
        chosen = self.grid.selected_uids()
        rows = [i for i, item in enumerate(self.workspace.items) if item.uid in chosen]
        return rows[-1] + 1 if rows else len(self.workspace.items)

    def _chosen(self) -> list[PageItem]:
        uids = self.grid.selected_uids()
        return [item for item in self.workspace.items if item.uid in uids]

    def _move(self, uids: set[int], at: int) -> None:
        self._select_next = uids
        self.workspace.move(uids, at)
        self._select_next = None

    def _copy(self) -> None:
        self.clipboard = self._chosen()
        self._update_actions()

    def _cut(self) -> None:
        self._copy()
        self.workspace.delete({item.uid for item in self.clipboard}, "Cut")

    def _paste(self) -> None:
        if self.clipboard:
            self.grid.select_uids(set(self.workspace.paste(self.clipboard, self._after_selection())))

    def _duplicate(self) -> None:
        self.grid.select_uids(set(self.workspace.duplicate(self.grid.selected_uids())))

    def _insert_blank(self) -> None:
        self.grid.select_uids(set(self.workspace.insert_blank(self._after_selection())))

    def _select_every(self, start: int) -> None:
        self.grid.select_uids({item.uid for item in self.workspace.items[start::2]}, scroll=False)

    def _crop(self) -> None:
        chosen = self._chosen()
        if chosen:
            dialog = CropDialog(self, self.session, chosen)
            if dialog.exec():
                self.workspace.set_crop(dialog.crops())

    def _view_selected(self) -> None:
        chosen = self._chosen()
        if chosen:
            self.view_page(self.workspace.index(chosen[0].uid))

    def view_page(self, row: int) -> None:
        viewer = PageViewer(self.workspace, row, self._hit_boxes, self)
        viewer.exec()

    def _thumb_size(self, size: int) -> None:
        self.settings.thumb_size = size
        self.grid.set_thumb(size)
        self._save_timer.start()

    # --- rules and matches ---

    def _rules_changed(self, save: bool = True) -> None:
        self.session.update_rules()
        if save:
            self._save_timer.start()
        self._refresh_marks()

    def _arrangement_changed(self) -> None:
        self.stack.setCurrentIndex(1 if self.workspace.items else 0)
        self.grid.refresh(self._select_next)
        self._select_next = None
        self._update_actions()
        self._refresh_marks()

    def _hit_boxes(self, item: PageItem) -> list:
        return self.session.hit_boxes(item)

    def _scan_next(self) -> None:
        if self.grid.busy():  # pictures first
            self._scan_timer.start(15)
            return
        if not self.session.scan_next():
            self._refresh_marks()
            return
        self._scanned_since_refresh = getattr(self, "_scanned_since_refresh", 0) + 1
        if self._scanned_since_refresh >= 10:
            self._refresh_marks()
        else:
            self._scan_timer.start()

    def _refresh_marks(self) -> None:
        self._scanned_since_refresh = 0
        marks = self.session.marks()
        on = self.settings.redact
        verb = "Export redacted" if on else "Export without redacting"
        self.a_export.setIconText(verb if marks.something else "Export")
        self.grid.black, self.grid.counts, self.grid.badges = marks.black, marks.per_page, marks.badges
        self.grid.viewport().update()
        self.panel.show_counts(marks.counts, marks.complete)
        self.panel.show_warning(marks.warning, marks.offer_ocr)
        self._found = marks.found
        self._update_status()
        if not marks.complete:
            self._scan_timer.start()

    def _kind(self, item: PageItem) -> str:
        return self.session.kind(item)

    def _update_status(self) -> None:
        total, chosen = len(self.workspace.items), len(self.grid.selectedIndexes())
        parts = []
        if total:
            parts.append(_count(total, "page"))
            if chosen:
                parts.append(f"{chosen} selected")
            places, pages = getattr(self, "_found", (0, 0))
            if self.settings.redact and places:
                parts.append(f"{_count(places, 'place')} to redact on {_count(pages, 'page')}")
        self.status.setText("   ·   ".join(parts))

    def run_ocr(self) -> None:
        if not self.tessdata:
            return
        progress = self._progress("Reading scanned pages", 0)
        problem = None
        try:
            self.session.run_ocr(progress)
        except Cancelled:
            pass
        except Exception as exc:
            problem = exc
        finally:
            progress.close()
        self._refresh_marks()
        if problem is not None:
            QMessageBox.warning(self, "OCR", f"Reading the scans failed: {problem}")
            return
        self.statusBar().showMessage("OCR misreads things. Check scanned pages by eye before sharing them.", 15000)

    # --- export ---

    def _progress(self, title: str, total: int):
        dialog = QProgressDialog(title, "Cancel", 0, max(total, 1), self)
        dialog.setWindowTitle(APP_NAME)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setMinimumDuration(400)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)

        def step(done: int, total: int, what: str) -> None:
            dialog.setMaximum(max(total, 1))
            dialog.setValue(done)
            dialog.setLabelText(what + "…")
            QApplication.processEvents()
            if dialog.wasCanceled():
                raise Cancelled

        step.close = dialog.close
        return step

    def export_all(self) -> None:
        if self._export(list(self.workspace.items)):
            self.workspace.mark_saved()

    def export_selected(self) -> None:
        self._export(self._chosen())

    def _prepare(self, items: list[PageItem]) -> Redaction | None | bool:
        """Redaction to apply, None for a plain export, False when the user backs out."""
        try:
            redaction = self.session.redaction(items)
        except RuleError as exc:
            QMessageBox.warning(self, "Fix this rule first", f"Nothing was exported. {exc}")
            return False
        if redaction is not None:
            blind = self.session.blind_pages(items, redaction)
            if blind:
                box = QMessageBox(QMessageBox.Icon.Warning, "Some pages can't be searched", "", parent=self)
                box.setText(f"{_pages(blind)} can't be searched, so your rules have no effect there.")
                box.setInformativeText(
                    "They are scans, or their text can't be decoded. If they hold something private, it will still be "
                    "visible in the export."
                )
                go = box.addButton("Export anyway", QMessageBox.ButtonRole.DestructiveRole)
                read = box.addButton("Read with OCR", QMessageBox.ButtonRole.ActionRole) if self.tessdata else None
                cancel = box.addButton(QMessageBox.StandardButton.Cancel)
                box.setDefaultButton(cancel)
                box.exec()
                if read is not None and box.clickedButton() is read:
                    self.run_ocr()
                    return False
                if box.clickedButton() is not go:
                    return False
        return redaction

    def _suggested_name(self, items: list[PageItem], redacting: bool) -> str:
        folder = self.settings.last_folder or QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DocumentsLocation
        )
        return os.path.join(folder, self.session.suggested_stem(items, redacting) + ".pdf")

    def _name_ok(self, path: str, redaction: Redaction | None) -> bool:
        if redaction is None:
            return True
        if self.session.is_open_file(path):
            QMessageBox.warning(
                self,
                "Choose another name",
                "That is one of the files you opened. Redaction can't be undone, so the original is kept as it is.",
            )
            return False
        name = os.path.basename(path)
        if self.session.name_gives_away(name, redaction):
            answer = QMessageBox.question(
                self, "The file name gives it away", f"“{name}” contains text you are redacting. Use it anyway?"
            )
            return answer == QMessageBox.StandardButton.Yes
        return True

    def _export(self, items: list[PageItem]) -> bool:
        redaction = self._prepare(items)
        if redaction is False:
            return False
        while True:
            path, _ = QFileDialog.getSaveFileName(
                self, "Export", self._suggested_name(items, redaction is not None), "PDF (*.pdf)"
            )
            if not path:
                return False
            if not path.lower().endswith(".pdf"):
                path += ".pdf"
            if self._name_ok(path, redaction):
                break
        report = self._write(items, redaction, path)
        if report is None:
            return False
        scans = self.session.scanned_pages(items)
        self._tell(report, redaction, path, scans)
        return True

    def _write(self, items: list[PageItem], redaction: Redaction | None, path: str, quiet=False) -> Report | None:
        progress = None if quiet else self._progress("Exporting", len(items))
        try:
            return self.session.export(items, redaction, path, progress)
        except Cancelled:
            self.statusBar().showMessage("Export cancelled. Nothing was written.", 6000)
        except ExportError as exc:
            QMessageBox.critical(self, "Not exported", str(exc))
        except OSError as exc:
            QMessageBox.critical(self, "Not exported", f"The file can't be written: {exc.strerror or exc}")
        except Exception as exc:
            QMessageBox.critical(self, "Not exported", f"Something went wrong, so no file was written: {exc}")
        finally:
            if progress:
                progress.close()
        return None

    def _tell(self, report: Report, redaction: Redaction | None, path: str, scans: list[int]) -> None:
        box = QMessageBox(QMessageBox.Icon.Information, "Exported", "", parent=self)
        box.setText(f"{os.path.basename(path)} has {_count(report.pages, 'page')}.")
        if redaction is not None:
            box.setInformativeText(describe(report, redaction, scans))
        show = box.addButton("Open file", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()
        if box.clickedButton() is show:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def export_single_pages(self) -> None:
        items = list(self.workspace.items)
        redaction = self._prepare(items)
        if redaction is False:
            return
        folder = QFileDialog.getExistingDirectory(self, "Folder for the separate pages", self.settings.last_folder)
        if not folder:
            return
        stem = os.path.splitext(os.path.basename(self._suggested_name(items, redaction is not None)))[0]
        digits = len(str(len(items)))
        paths = [os.path.join(folder, f"{stem}_{n:0{digits}d}.pdf") for n in range(1, len(items) + 1)]
        if not self._name_ok(paths[0], redaction):
            return
        existing = [p for p in paths if os.path.exists(p)]
        if existing:
            answer = QMessageBox.question(
                self,
                "Replace files?",
                f"{_count(len(existing), 'file')} with the same name will be replaced. Continue?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        progress = self._progress("Exporting", len(items))
        done = 0
        try:
            for item, path in zip(items, paths, strict=True):
                progress(done, len(items), "Exporting pages")
                if self._write([item], redaction, path, quiet=True) is None:
                    break
                done += 1
        except Cancelled:
            pass
        finally:
            progress.close()
        QMessageBox.information(self, "Exported", f"{done} of {_count(len(items), 'page')} written to {folder}.")

    # --- leaving ---

    def _may_discard(self) -> bool:
        if not self.workspace.modified:
            return True
        answer = QMessageBox.question(
            self,
            "Not exported yet",
            "This arrangement hasn't been exported. Discard it?",
            QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return answer == QMessageBox.StandardButton.Discard

    def _save_settings(self) -> None:
        self.settings.window = bytes(self.saveGeometry().toBase64()).decode()
        self.settings.splitter = bytes(self.splitter.saveState().toBase64()).decode()
        try:
            self.settings.save()
        except OSError as exc:
            self.statusBar().showMessage(f"Your rules could not be saved: {exc.strerror or exc}", 15000)

    def closeEvent(self, event) -> None:
        if not self._may_discard():
            event.ignore()
            return
        self._save_settings()
        event.accept()

    def _about(self) -> None:
        QMessageBox.about(
            self,
            f"About {APP_NAME}",
            f"<b>{APP_NAME} {__version__}</b><p>Redact and arrange PDFs.</p>"
            "<p>Free software under the GNU AGPL 3.0. Built on PyMuPDF, PDFium, pikepdf and Qt.</p>"
            f"<p>Your rules are stored, unencrypted, in<br>{self.settings.path}</p>",
        )


class _Welcome(QWidget):
    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        title = QLabel("Drop PDFs or images here")
        font = title.font()
        font.setPointSizeF(font.pointSizeF() * 1.7)
        title.setFont(font)
        button = QPushButton("Add files…")
        button.clicked.connect(window.choose_files)
        layout = QVBoxLayout(self)
        layout.addStretch(2)
        layout.addWidget(title, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addSpacing(8)
        layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addStretch(3)


class CropDialog(QDialog):
    """Margins to cut off, measured on the page as it is shown."""

    def __init__(self, parent, session: Session, items: list[PageItem]) -> None:
        super().__init__(parent)
        self.setWindowTitle("Crop")
        self.session = session
        self.items = items
        now = session.crop_margins(items[0])
        self.fields = {}
        form = QFormLayout()
        for name, value in zip(("Left", "Top", "Right", "Bottom"), now, strict=True):
            spin = QDoubleSpinBox(minimum=0, maximum=2000, decimals=1, singleStep=1, suffix=" mm")
            spin.setValue(value / _MM)
            self.fields[name] = spin
            form.addRow(name, spin)
        note = QLabel("A plain export only hides what you crop. A redacted export deletes it.", wordWrap=True)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Reset
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Reset).clicked.connect(
            lambda: [f.setValue(0) for f in self.fields.values()]
        )
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Cut from the edges of {_count(len(items), 'page')}:"))
        layout.addLayout(form)
        layout.addWidget(note)
        layout.addWidget(buttons)

    def crops(self) -> dict[int, tuple]:
        margins = tuple(f.value() * _MM for f in self.fields.values())
        return self.session.crops(self.items, margins)


def _separator(parent) -> QAction:
    action = QAction(parent)
    action.setSeparator(True)
    return action
