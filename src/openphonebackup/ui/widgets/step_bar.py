"""Step bar: 1 Connect, 2 Scan and select, 3 Options, 4 Backup, 5 Done."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

STEPS = ["Connect", "Scan and select", "Options", "Backup", "Done"]


class StepBar(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.labels: list[QLabel] = []
        for i, name in enumerate(STEPS, 1):
            lab = QLabel(f"{i}  {name}")
            lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lab.setMinimumHeight(34)
            lay.addWidget(lab, 1)
            self.labels.append(lab)
        self.set_step(0)

    def set_step(self, index: int) -> None:
        pal = self.palette()
        hi = pal.color(QPalette.ColorRole.Highlight).name()
        hi_text = pal.color(QPalette.ColorRole.HighlightedText).name()
        mid = pal.color(QPalette.ColorRole.Mid).name()
        for i, lab in enumerate(self.labels):
            if i == index:
                lab.setStyleSheet(f"background:{hi}; color:{hi_text}; border-radius:6px; font-weight:600;")
            elif i < index:
                lab.setStyleSheet(f"border:1px solid {hi}; border-radius:6px;")
            else:
                lab.setStyleSheet(f"border:1px solid {mid}; border-radius:6px; color: palette(placeholder-text);")
