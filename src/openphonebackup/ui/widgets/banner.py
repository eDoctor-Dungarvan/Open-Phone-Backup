"""Full-width banner for disconnects and other "do this now" messages (plan section 10)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from ..style import WARN_BG, WARN_FG


class Banner(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"Banner {{ background:{WARN_BG}; border-radius:8px; }}"
                           f"QLabel {{ color:{WARN_FG}; font-size:13pt; font-weight:600; }}")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        self.label = QLabel()
        self.label.setWordWrap(True)
        self.label.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.label, 1)
        self.button = QPushButton()
        self.button.hide()
        self.button.clicked.connect(self._clicked)
        self._on_click = None
        lay.addWidget(self.button)
        self.hide()

    def _clicked(self) -> None:
        if self._on_click:
            self._on_click()

    def show_message(self, html: str, button: str | None = None, on_click=None) -> None:
        self.label.setText(html)
        self._on_click = on_click
        if button and on_click:
            self.button.setText(button)
            self.button.show()
        else:
            self.button.hide()
        self.show()

    def clear(self) -> None:
        self.hide()
