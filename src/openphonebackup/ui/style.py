"""Fonts and the few fixed colours. Everything else follows the Windows light/dark theme
through the palette."""

from __future__ import annotations

from PySide6.QtGui import QFont, QGuiApplication, QPalette

BASE_POINT_SIZE = 11
WARN_BG = "#FFC94A"      # banner: dark text on amber reads well in light and dark mode
WARN_FG = "#1A1A1A"
OK_COLOR = "#2E9E4F"
BAD_COLOR = "#D64545"

QSS = """
QPushButton { padding: 6px 16px; }
QPushButton[primary="true"] { font-weight: 600; padding: 9px 26px; }
QLabel[heading="true"] { font-size: 17pt; font-weight: 600; }
QLabel[subheading="true"] { font-size: 12.5pt; font-weight: 600; }
QLabel[muted="true"] { color: palette(placeholder-text); }
QFrame[card="true"] { border: 1px solid palette(mid); border-radius: 8px; }
"""


def apply(app) -> None:
    font = QFont(app.font())
    font.setPointSize(BASE_POINT_SIZE)
    app.setFont(font)
    app.setStyleSheet(QSS)


def is_dark() -> bool:
    pal = QGuiApplication.palette()
    return pal.color(QPalette.ColorRole.Window).lightness() < 128


def set_role(widget, **props) -> None:
    for k, v in props.items():
        widget.setProperty(k, v)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
