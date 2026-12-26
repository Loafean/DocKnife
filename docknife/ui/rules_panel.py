"""The side panel where redaction rules are managed."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..api import RULE_OPTIONS, add_preset_rule, add_typed_rule, rule_problem
from ..rules import PRESET_GROUPS, Rule
from ..settings import Settings
from .grid import ACCENT


class RulesPanel(QWidget):
    changed = Signal()  # rules or options; the page view must update
    ocr_requested = Signal()

    def __init__(self, settings: Settings) -> None:
        super().__init__()
        self.settings = settings
        self._filling = False
        self.setMinimumWidth(270)

        self.active = QCheckBox("Redact when exporting")
        font = self.active.font()
        font.setBold(True)
        self.active.setFont(font)
        self.active.setChecked(settings.redact)
        self.active.toggled.connect(self._toggle_active)

        self.entry = QLineEdit(placeholderText="Text to remove, e.g. a name or number")
        self.entry.setAccessibleName("Text to remove")
        self.entry.returnPressed.connect(self._add_typed)
        add = QToolButton(text="Add", popupMode=QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        add.setToolTip("Add this text. The arrow has ready-made patterns.")
        add.clicked.connect(self._add_typed)
        menu = QMenu(add)
        for group, presets in PRESET_GROUPS.items():
            # Patterns for any country in the menu itself, country-specific ones in a submenu.
            target = menu if group == "Any country" else menu.addMenu(group)
            for name in presets:
                target.addAction(name, lambda name=name: self._add_preset(name))
        add.setMenu(menu)
        top = QHBoxLayout()
        top.addWidget(self.entry, 1)
        top.addWidget(add)

        self.list = QTreeWidget(columnCount=2, rootIsDecorated=False, uniformRowHeights=True)
        self.list.setHeaderLabels(["Remove", "Found"])
        self.list.setAccessibleName("Redaction rules")
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        header = self.list.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.list.itemChanged.connect(self._item_changed)
        self.list.currentItemChanged.connect(self._show_options)

        delete = QShortcut(QKeySequence.StandardKey.Delete, self.list, self._remove)
        delete.setContext(Qt.ShortcutContext.WidgetShortcut)

        self.error = QLabel(wordWrap=True, visible=False)
        self.error.setStyleSheet(f"color: {ACCENT.name()};")

        self.options = QGroupBox("Selected rule")
        box = QVBoxLayout(self.options)
        self.checks: dict[str, QCheckBox] = {}
        for name, label in RULE_OPTIONS:
            check = QCheckBox(label)
            check.toggled.connect(lambda on, name=name: self._option_changed(name, on))
            self.checks[name] = check
            box.addWidget(check)
        remove = QPushButton("Remove rule")
        remove.clicked.connect(self._remove)
        box.addWidget(remove, alignment=Qt.AlignmentFlag.AlignLeft)

        self.flatten = QCheckBox("Turn redacted pages into images")
        self.flatten.setToolTip(
            "Most cautious option: nothing but a picture of the redacted page is left.\n"
            "Text on those pages can no longer be selected or searched."
        )
        self.flatten.setChecked(settings.flatten)
        self.flatten.toggled.connect(self._toggle_flatten)

        self.warning = QLabel(wordWrap=True, visible=False)
        self.ocr = QPushButton("Read scanned pages (OCR)", visible=False)
        self.ocr.clicked.connect(self.ocr_requested)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(9)
        layout.addWidget(self.active)
        layout.addLayout(top)
        layout.addWidget(self.list, 1)
        layout.addWidget(self.error)
        layout.addWidget(self.options)
        layout.addWidget(self.flatten)
        layout.addWidget(self.warning)
        layout.addWidget(self.ocr)
        self._fill()

    # --- list ---

    def _fill(self, select: str | None = None) -> None:
        self._filling = True
        self.list.clear()
        for rule in self.settings.rules:
            row = QTreeWidgetItem([rule.label or rule.text, ""])
            row.setToolTip(0, rule.text)
            row.setSizeHint(0, QSize(0, self.fontMetrics().height() + 10))
            row.setData(0, Qt.ItemDataRole.UserRole, rule.id)
            row.setFlags(row.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            if not rule.label:
                row.setFlags(row.flags() | Qt.ItemFlag.ItemIsEditable)
            row.setCheckState(0, Qt.CheckState.Checked if rule.enabled else Qt.CheckState.Unchecked)
            row.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.list.addTopLevelItem(row)
            if rule.id == select:
                self.list.setCurrentItem(row)
        self._filling = False
        self._show_options()
        self._check()

    def _rule(self, row: QTreeWidgetItem | None) -> Rule | None:
        if row is None:
            return None
        wanted = row.data(0, Qt.ItemDataRole.UserRole)
        return next((rule for rule in self.settings.rules if rule.id == wanted), None)

    def _add_typed(self) -> None:
        existing = add_typed_rule(self.settings, self.entry.text())
        if existing is None:
            self.entry.setFocus()
            return
        self.entry.clear()
        self._fill(existing.id)
        self._notify()

    def _add_preset(self, name: str) -> None:
        rule = add_preset_rule(self.settings, name)
        self._fill(rule.id)
        self._notify()

    def _remove(self) -> None:
        rule = self._rule(self.list.currentItem())
        if rule:
            self.settings.rules.remove(rule)
            self._fill()
            self._notify()

    def _item_changed(self, row: QTreeWidgetItem, column: int) -> None:
        rule = self._rule(row)
        if self._filling or rule is None or column != 0:
            return
        text = row.text(0)
        if not text.strip():
            self._fill(rule.id)
            return
        if not rule.label:
            rule.text = text
        rule.enabled = row.checkState(0) == Qt.CheckState.Checked
        self._check()
        self._notify()

    # --- options of one rule ---

    def _show_options(self, *_args) -> None:
        if self._filling:
            return
        rule = self._rule(self.list.currentItem())
        self.options.setVisible(rule is not None)
        if rule is None:
            return
        self._filling = True
        for name, check in self.checks.items():
            check.setChecked(getattr(rule, name))
        self.checks["ignore_spacing"].setEnabled(not rule.regex)
        self._filling = False

    def _option_changed(self, name: str, on: bool) -> None:
        rule = self._rule(self.list.currentItem())
        if self._filling or rule is None:
            return
        setattr(rule, name, on)
        self.checks["ignore_spacing"].setEnabled(not rule.regex)
        self._check()
        self._notify()

    def _check(self) -> None:
        problem = rule_problem(self.settings.rules)
        self.error.setText(problem)
        self.error.setVisible(bool(problem))

    # --- rest ---

    def _toggle_active(self, on: bool) -> None:
        self.settings.redact = on
        self._notify()

    def _toggle_flatten(self, on: bool) -> None:
        self.settings.flatten = on
        self._notify()

    def _notify(self) -> None:
        self.changed.emit()

    def show_counts(self, counts: dict[str, int], complete: bool) -> None:
        self._filling = True
        for i in range(self.list.topLevelItemCount()):
            row = self.list.topLevelItem(i)
            rule = self._rule(row)
            found = counts.get(rule.id, 0) if rule else 0
            label = "" if rule is None or not rule.enabled else f"{found}{'' if complete else '…'}"
            row.setText(1, label)
        self._filling = False

    def show_warning(self, text: str, offer_ocr: bool) -> None:
        self.warning.setText(text)
        self.warning.setVisible(bool(text))
        self.ocr.setVisible(offer_ocr)
