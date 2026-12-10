"""Scan result tree: Category > subfolders with tick boxes, file counts and sizes.

Excluded groups sit under "Skipped by default", greyed with the reason as tooltip, and
can be ticked to include. Ticks go straight to the job database; the tree is rebuilt from
the database after each change so counts always match what will be copied.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QPalette
from PySide6.QtWidgets import QHeaderView, QTreeWidget, QTreeWidgetItem

from ...core.diskspace import human
from ...core.selection import SKIPPED_ROOT, TreeNode

ROLE_PATH = Qt.ItemDataRole.UserRole
ROLE_REASON = Qt.ItemDataRole.UserRole + 1


class CategoryTree(QTreeWidget):
    toggled = Signal(str, object, bool)       # path, reason, selected

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setColumnCount(3)
        self.setHeaderLabels(["Folder", "Files", "Size"])
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.header().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.setUniformRowHeights(True)
        self.setAlternatingRowColors(True)
        self._building = False
        self.itemChanged.connect(self._changed)

    def _key(self, item: QTreeWidgetItem) -> tuple:
        return (item.data(0, ROLE_PATH), item.data(0, ROLE_REASON))

    def populate(self, nodes: list[TreeNode]) -> None:
        expanded = set()
        it = [self.topLevelItem(i) for i in range(self.topLevelItemCount())]
        while it:
            item = it.pop()
            if item.isExpanded():
                expanded.add(self._key(item))
            it.extend(item.child(i) for i in range(item.childCount()))
        self._building = True
        self.clear()
        grey = QBrush(self.palette().color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text))
        for node in nodes:
            self._add(None, node, node.reason is not None, grey, expanded)
        self._building = False

    def _add(self, parent, node: TreeNode, skipped: bool, grey: QBrush, expanded: set) -> None:
        label = node.name
        sel = f"{node.selected_files:,} of {node.files:,}" if node.selected_files != node.files else f"{node.files:,}"
        item = QTreeWidgetItem([label, sel, human(node.selected_bytes if node.selected_files else node.bytes)])
        item.setData(0, ROLE_PATH, node.path)
        item.setData(0, ROLE_REASON, node.reason)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        state = {"on": Qt.CheckState.Checked, "off": Qt.CheckState.Unchecked}.get(
            node.check_state, Qt.CheckState.PartiallyChecked)
        item.setCheckState(0, state)
        item.setTextAlignment(1, Qt.AlignmentFlag.AlignRight)
        item.setTextAlignment(2, Qt.AlignmentFlag.AlignRight)
        if skipped:
            tip = "Not copied unless you tick it." if node.name == SKIPPED_ROOT else node.name
            for col in range(3):
                if node.selected_files == 0:
                    item.setForeground(col, grey)
                item.setToolTip(col, tip)
        if parent is None:
            self.addTopLevelItem(item)
        else:
            parent.addChild(item)
        for child in node.sorted_children():
            self._add(item, child, skipped, grey, expanded)
        if self._key(item) in expanded:
            item.setExpanded(True)

    def _changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._building or column != 0:
            return
        checked = item.checkState(0) != Qt.CheckState.Unchecked
        self.toggled.emit(item.data(0, ROLE_PATH), item.data(0, ROLE_REASON), checked)
