"""Cleanup page. Phase 4 (Android deletion) is not enabled until Phase 0 verification;
for iPhones this page only shows instructions (plan section 13)."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ... import messages
from ..style import set_role


class CleanupPage(QWidget):
    backRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        title = QLabel("Free up space on the phone")
        set_role(title, heading=True)
        lay.addWidget(title)
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setTextFormat(Qt.TextFormat.RichText)
        self.text.setStyleSheet("font-size: 13pt;")
        lay.addWidget(self.text)
        lay.addStretch(1)
        row = QHBoxLayout()
        back = QPushButton("Back")
        back.clicked.connect(self.backRequested)
        row.addWidget(back)
        row.addStretch(1)
        lay.addLayout(row)

    def show_for(self, platform: str) -> None:
        self.text.setText(messages.CLEANUP_IPHONE if platform == "ios" else messages.CLEANUP_NOT_READY)
