"""Device card: icon, name, model, OS version, battery, storage used, connection badges."""

from __future__ import annotations

import html

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout

from ...core.devices import PhoneState
from ...core.diskspace import human
from ..style import BAD_COLOR, OK_COLOR, set_role

_BADGE_LABELS = {
    "ADB": ("Fast USB (ADB)", "USB debugging mode: fastest transfers, checksums, and direct contacts."),
    "MTP": ("File transfer (MTP)", "Standard Android File transfer mode (no drivers needed)."),
    "AFC": ("iPhone Direct (AFC)", "Full read-only iPhone media access via Apple Devices."),
    "PTP": ("iPhone Basic (PTP)", "Camera Roll fallback mode via Windows."),
    "TEST": ("Test phone", "Local folder acting as a simulated phone."),
}


class DeviceCard(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        set_role(self, card=True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        self.icon = QLabel("📱")
        self.icon.setStyleSheet("font-size: 44pt;")
        self.icon.setAlignment(Qt.AlignmentFlag.AlignTop)
        lay.addWidget(self.icon)
        col = QVBoxLayout()
        self.name = QLabel()
        set_role(self.name, heading=True)
        col.addWidget(self.name)
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        self.fields: dict[str, QLabel] = {}
        for row, key in enumerate(["Model", "System", "Battery", "Storage used"]):
            k = QLabel(key)
            set_role(k, muted=True)
            v = QLabel("-")
            grid.addWidget(k, row, 0)
            grid.addWidget(v, row, 1)
            self.fields[key] = v
        grid.setColumnStretch(2, 1)
        col.addLayout(grid)
        self.badges = QHBoxLayout()
        self.badges.setSpacing(6)
        self.badges.addStretch(1)
        col.addLayout(self.badges)
        lay.addLayout(col, 1)

    def _clear_badges(self) -> None:
        while self.badges.count() > 1:
            item = self.badges.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def show_phone(self, phone: PhoneState | None, details: dict | None) -> None:
        self._clear_badges()
        if phone is None:
            self.icon.setText("🔌")
            self.name.setText("No phone connected")
            for v in self.fields.values():
                v.setText("-")
            return
        self.icon.setText("📱")
        info = (details or {}).get("info")
        self.name.setText(info.name if info and info.name else phone.title)
        self.fields["Model"].setText(f"{info.manufacturer} {info.model}" if info else phone.title)
        self.fields["System"].setText(info.os_version if info else ("iOS" if phone.platform == "ios" else "Android"))
        if info and info.battery_pct is not None:
            if info.battery_pct < 15:
                self.fields["Battery"].setText(f"<span style='color:{BAD_COLOR}'>{info.battery_pct}%</span>")
            else:
                self.fields["Battery"].setText(f"{info.battery_pct}%")
        else:
            self.fields["Battery"].setText("-")
        storages = (details or {}).get("storages") or []
        used = []
        for s in storages:
            if not s.total_bytes:
                continue
            label = html.escape(s.label)
            if s.free_bytes is not None:
                used.append(f"{label}: {human(max(0, s.total_bytes - s.free_bytes))} of {human(s.total_bytes)}")
            else:
                used.append(f"{label}: {human(s.total_bytes)} total")
        self.fields["Storage used"].setText("<br>".join(used) or "-")
        for text in phone.connections:
            display, tip = _BADGE_LABELS.get(text, (text, ""))
            b = QLabel(display)
            if tip:
                b.setToolTip(tip)
            ok = "(" not in text
            b.setStyleSheet(f"border:1px solid {OK_COLOR if ok else BAD_COLOR}; border-radius:9px; "
                            f"padding:2px 10px; font-weight:600;")
            self.badges.insertWidget(self.badges.count() - 1, b)
