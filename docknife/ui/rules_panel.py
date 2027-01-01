"""The side panel where redaction rules are managed."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QDropEvent, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..api import (
    RULE_OPTIONS,
    add_group,
    add_preset_rule,
    add_typed_rule,
    count_text,
    group_name_free,
    move_rules,
    remove_group,
    rename_group,
    rule_problem,
    rule_sections,
)
from ..rules import PRESET_GROUPS, Rule, RuleGroup
from ..settings import Settings
from .grid import ACCENT

ID = Qt.ItemDataRole.UserRole
NO_GROUP = "No group"


class RuleTree(QTreeWidget):
    """Groups with their rules. Dragging rules only reports where they were dropped; the panel moves them."""

    dropped = Signal(str)  # id of the rule or group dropped on, or "" for the empty space below

    def dropEvent(self, event: QDropEvent) -> None:
        if event.source() is not self:
            event.ignore()
            return
        row = self.itemAt(event.position().toPoint())
        event.setDropAction(Qt.DropAction.CopyAction)  # anything but "move", or Qt deletes the dragged rows itself
        event.accept()
        self.dropped.emit(row.data(0, ID) if row else "")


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

        # Where new texts go. Only there once there is a group to choose.
        self.target = QComboBox()
        self.target.setAccessibleName("Group for new texts")
        self.target.setToolTip("New texts go in this group")
        self.target_label = QLabel("Add to")
        self.target_label.setBuddy(self.target)
        new_group = QPushButton("New group…")
        new_group.setToolTip("Groups can be folded away and switched on or off as one")
        new_group.clicked.connect(lambda: self._new_group())
        groups = QHBoxLayout()
        groups.addWidget(self.target_label)
        groups.addWidget(self.target, 1)
        groups.addWidget(new_group)
        groups.setAlignment(new_group, Qt.AlignmentFlag.AlignLeft)

        self.list = RuleTree(columnCount=2, rootIsDecorated=False, uniformRowHeights=True)
        self.list.setHeaderLabels(["Remove", "Found"])
        self.list.setAccessibleName("Redaction rules")
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setExpandsOnDoubleClick(False)  # a double click edits the name
        self.list.setIndentation(16)
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        # Queued: the rows are rebuilt only after Qt has finished the drag.
        self.list.dropped.connect(self._dropped, Qt.ConnectionType.QueuedConnection)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._show_menu)
        self.list.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        header = self.list.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.list.itemChanged.connect(self._item_changed)
        self.list.itemSelectionChanged.connect(self._show_options)
        self.list.itemExpanded.connect(lambda row: self._folded(row, False))
        self.list.itemCollapsed.connect(lambda row: self._folded(row, True))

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
        self.group = QComboBox()
        self.group.setAccessibleName("Group of the selected rule")
        self.group.activated.connect(lambda: self._move(self.group.currentData()))
        self.group_label = QLabel("Group")
        self.group_label.setBuddy(self.group)
        line = QHBoxLayout()
        line.addWidget(self.group_label)
        line.addWidget(self.group, 1)
        box.addLayout(line)
        self.remove = QPushButton("Remove rule")
        self.remove.clicked.connect(self._remove)
        box.addWidget(self.remove, alignment=Qt.AlignmentFlag.AlignLeft)

        self.group_options = QGroupBox("Selected group")
        rename = QPushButton("Rename…")
        rename.clicked.connect(self._rename_group)
        ungroup = QPushButton("Remove group")
        ungroup.setToolTip("Its texts stay in the list, without a group")
        ungroup.clicked.connect(self._remove)
        line = QHBoxLayout(self.group_options)
        line.addWidget(rename)
        line.addWidget(ungroup)
        line.addStretch(1)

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
        layout.addLayout(groups)
        layout.addWidget(self.list, 1)
        layout.addWidget(self.error)
        layout.addWidget(self.options)
        layout.addWidget(self.group_options)
        layout.addWidget(self.flatten)
        layout.addWidget(self.warning)
        layout.addWidget(self.ocr)
        self._fill()

    # --- list ---

    def _fill(self, select: str | set[str] = "") -> None:
        """Rebuild the list; `select` has the ids of the rules or group to select."""
        selected = {select} if isinstance(select, str) else select
        self._filling = True
        self.list.clear()
        self.list.setRootIsDecorated(bool(self.settings.groups))
        current = None
        for group, rules in rule_sections(self.settings):
            parent = self.list.invisibleRootItem()
            if group:
                parent = self._row(group.name, group.id, group.enabled)
                parent.setFlags(parent.flags() & ~Qt.ItemFlag.ItemIsDragEnabled | Qt.ItemFlag.ItemIsEditable)
                font = self.list.font()
                font.setBold(True)
                parent.setFont(0, font)
                parent.setToolTip(0, "Untick to switch off the whole group. Drag texts here to add them.")
                self.list.addTopLevelItem(parent)
            for rule in rules:
                row = self._row(rule.label or rule.text, rule.id, rule.enabled)
                row.setToolTip(0, rule.text)
                if not rule.label:
                    row.setFlags(row.flags() | Qt.ItemFlag.ItemIsEditable)
                parent.addChild(row)
            if group:
                self._shade(parent, group)
                parent.setExpanded(not group.collapsed)
        for row in self._rows():
            if row.data(0, ID) in selected:
                if current is None:
                    current = row
                    self.list.setCurrentItem(row)
                row.setSelected(True)
        self._filling = False
        self._fill_groups()
        self._show_options()
        self._check()

    def _row(self, text: str, row_id: str, on: bool) -> QTreeWidgetItem:
        row = QTreeWidgetItem([text, ""])
        row.setSizeHint(0, QSize(0, self.fontMetrics().height() + 10))
        row.setData(0, ID, row_id)
        row.setFlags(row.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        row.setCheckState(0, Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        row.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return row

    def _shade(self, parent: QTreeWidgetItem, group: RuleGroup) -> None:
        """Grey the rules of a group that is off. Their ticks stay, for when it goes on again."""
        shade = None if group.enabled else self.palette().brush(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text)
        for i in range(parent.childCount()):
            parent.child(i).setData(0, Qt.ItemDataRole.ForegroundRole, shade)

    def _fill_groups(self) -> None:
        """Both lists of group names."""
        for box in (self.target, self.group):
            chosen = box.currentData()
            box.clear()
            box.addItem(NO_GROUP, "")
            for group in self.settings.groups:
                box.addItem(group.name, group.id)
            box.setCurrentIndex(max(0, box.findData(chosen)))
        for widget in (self.target, self.target_label, self.group, self.group_label):
            widget.setVisible(bool(self.settings.groups))

    def _rows(self) -> list[QTreeWidgetItem]:
        top = [self.list.topLevelItem(i) for i in range(self.list.topLevelItemCount())]
        return [row for parent in top for row in (parent, *(parent.child(i) for i in range(parent.childCount())))]

    def _rule(self, row: QTreeWidgetItem) -> Rule | None:
        wanted = row.data(0, ID)
        return next((rule for rule in self.settings.rules if rule.id == wanted), None)

    def _selected_rules(self) -> list[Rule]:
        return [rule for row in self.list.selectedItems() if (rule := self._rule(row))]

    def _selected_group(self) -> RuleGroup | None:
        """The selected group, when nothing else is selected."""
        rows = self.list.selectedItems()
        return self.settings.group(rows[0].data(0, ID)) if len(rows) == 1 else None

    def _add_typed(self) -> None:
        existing = add_typed_rule(self.settings, self.entry.text(), self.target.currentData())
        if existing is None:
            self.entry.setFocus()
            return
        self.entry.clear()
        self._fill(existing.id)
        self._notify()

    def _add_preset(self, name: str) -> None:
        rule = add_preset_rule(self.settings, name, self.target.currentData())
        self._fill(rule.id)
        self._notify()

    def _remove(self) -> None:
        rules, group = self._selected_rules(), self._selected_group()
        if not rules and not group:
            return
        if len(rules) > 1:
            answer = QMessageBox.question(self, "Remove rules", f"Remove these {len(rules)} rules?")
            if answer != QMessageBox.StandardButton.Yes:
                return
        if group:
            remove_group(self.settings, group.id)
        for rule in rules:
            self.settings.rules.remove(rule)
        self._fill()
        self._notify()

    def _item_changed(self, row: QTreeWidgetItem, column: int) -> None:
        if self._filling or column != 0:
            return
        group = self.settings.group(row.data(0, ID))
        if group:
            self._group_changed(row, group)
            return
        rule = self._rule(row)
        if rule is None:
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

    # --- groups ---

    def _group_changed(self, row: QTreeWidgetItem, group: RuleGroup) -> None:
        group.enabled = row.checkState(0) == Qt.CheckState.Checked
        rename_group(self.settings, group.id, row.text(0))  # an empty or taken name is refused
        self._filling = True
        row.setText(0, group.name)
        self._shade(row, group)
        self._filling = False
        self._fill_groups()
        self._show_options()
        self._check()
        self._notify()

    def _folded(self, row: QTreeWidgetItem, collapsed: bool) -> None:
        group = self.settings.group(row.data(0, ID))
        if group and not self._filling:
            group.collapsed = collapsed
            self._notify()

    def _ask_name(self, title: str, name: str = "", but: str = "") -> str:
        """A group name that can be used, or "" when the user gave up."""
        label = "Name of the group:"
        while True:
            name, ok = QInputDialog.getText(self, title, label, QLineEdit.EchoMode.Normal, name)
            if not ok or not name.strip():
                return ""
            if group_name_free(self.settings, name, but):
                return name
            label = "There is already a group with that name. Another name:"

    def _new_group(self, rules: set[str] | None = None) -> None:
        """Ask for a name, make the group, and put these rules in it."""
        group = add_group(self.settings, self._ask_name("New group"))
        if group is None:
            return
        move_rules(self.settings, rules or set(), group.id)
        self._fill(group.id)
        self.entry.setFocus()
        self._notify()

    def _rename_group(self) -> None:
        group = self._selected_group()
        if group and rename_group(self.settings, group.id, self._ask_name("Rename group", group.name, group.id)):
            self._fill(group.id)
            self._notify()

    def _move(self, group_id: str) -> None:
        """Put the selected rules in a group, or in none."""
        chosen = {rule.id for rule in self._selected_rules()}
        if chosen:
            move_rules(self.settings, chosen, group_id)
            self._fill(chosen)
            self._notify()

    def _dropped(self, on: str) -> None:
        rule = next((r for r in self.settings.rules if r.id == on), None)
        self._move(rule.group if rule else on)

    def _show_menu(self, point: QPoint) -> None:
        menu = self._menu()
        if menu:
            menu.exec(self.list.viewport().mapToGlobal(point))

    def _menu(self) -> QMenu | None:
        rules = self._selected_rules()
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        if self._selected_group():
            menu.addAction("Rename…", self._rename_group)
            menu.addAction("Remove group", self._remove)
        elif rules:
            move = menu.addMenu("Move to group")
            for name, group_id in [(NO_GROUP, ""), *((g.name, g.id) for g in self.settings.groups)]:
                # "&" would otherwise become an underlined shortcut letter.
                action = move.addAction(name.replace("&", "&&"), lambda group_id=group_id: self._move(group_id))
                action.setEnabled(any(rule.group != group_id for rule in rules))
            move.addSeparator()
            move.addAction("New group…", lambda: self._new_group({rule.id for rule in rules}))
            menu.addAction("Remove rule" if len(rules) == 1 else f"Remove {len(rules)} rules", self._remove)
        else:
            return None
        return menu

    # --- options of what is selected ---

    def _show_options(self) -> None:
        if self._filling:
            return
        rules, group = self._selected_rules(), self._selected_group()
        self.group_options.setVisible(group is not None)
        if group:
            self.target.setCurrentIndex(self.target.findData(group.id))
        # Several rules at once can only be moved or removed.
        self.options.setVisible(len(rules) == 1 or (len(rules) > 1 and bool(self.settings.groups)))
        if not rules:
            return
        single = len(rules) == 1
        self.options.setTitle("Selected rule" if single else f"{count_text(len(rules), 'rule')} selected")
        self.remove.setText("Remove rule" if single else "Remove rules")
        homes = {rule.group for rule in rules}
        self.group.setCurrentIndex(self.group.findData(homes.pop()) if len(homes) == 1 else -1)
        self._filling = True
        for name, check in self.checks.items():
            check.setVisible(single)
            check.setChecked(getattr(rules[0], name))
        self.checks["ignore_spacing"].setEnabled(not rules[0].regex)
        self._filling = False

    def _option_changed(self, name: str, on: bool) -> None:
        rules = self._selected_rules()
        if self._filling or len(rules) != 1:
            return
        setattr(rules[0], name, on)
        self.checks["ignore_spacing"].setEnabled(not rules[0].regex)
        self._check()
        self._notify()

    def _check(self) -> None:
        problem = rule_problem(self.settings)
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
        active = {rule.id: rule.group for rule in self.settings.active_rules()}
        found = {rule_id: counts.get(rule_id, 0) for rule_id in active}
        for group in self.settings.groups:
            if group.enabled:
                found[group.id] = sum(found[rule_id] for rule_id, home in active.items() if home == group.id)
        self._filling = True
        for row in self._rows():
            n = found.get(row.data(0, ID))
            row.setText(1, "" if n is None else f"{n}{'' if complete else '…'}")
        self._filling = False

    def show_warning(self, text: str, offer_ocr: bool) -> None:
        self.warning.setText(text)
        self.warning.setVisible(bool(text))
        self.ocr.setVisible(offer_ocr)
