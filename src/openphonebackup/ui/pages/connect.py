"""Step 1: Connect. Device card, plain instructions, output folder, optional workshop fields, resume."""

from __future__ import annotations

import html
import os
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QVBoxLayout, QWidget,
)

from ... import messages
from ...core.devices import READY, PhoneState
from ..style import set_role
from ..widgets.banner import Banner
from ..widgets.device_card import DeviceCard


def rich(text: str) -> str:
    return text.replace("\n", "<br>")


class ConnectPage(QWidget):
    scanRequested = Signal(str, str, str, object)     # output, ticket, customer, existing folder
    contactsOnlyRequested = Signal(str, str, str)
    resumeRequested = Signal(str)
    phoneChosen = Signal(object)

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.phones: list[PhoneState] = []
        self.phone: PhoneState | None = None
        self.resume_folder: str | None = None
        self.previous_folder: str | None = None
        lay = QVBoxLayout(self)
        lay.setSpacing(12)

        self.resume_banner = Banner()
        lay.addWidget(self.resume_banner)

        self.picker = QComboBox()
        self.picker.hide()
        self.picker.currentIndexChanged.connect(self._picked)
        lay.addWidget(self.picker)

        self.card = DeviceCard()
        lay.addWidget(self.card)

        self.status = QLabel(messages.NO_PHONE)
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.RichText)
        self.status.setStyleSheet("font-size: 14pt;")
        lay.addWidget(self.status)
        self.hints = QLabel()
        self.hints.setWordWrap(True)
        self.hints.setTextFormat(Qt.TextFormat.RichText)
        set_role(self.hints, muted=True)
        lay.addWidget(self.hints)

        # Output folder (always visible for both home and repair-shop users)
        out_form = QFormLayout()
        out_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        out_row = QHBoxLayout()
        self.output = QLineEdit(settings.output_root)
        self.output.setPlaceholderText("Choose where to save the backup...")
        browse = QPushButton("Browse...")
        browse.clicked.connect(self._browse)
        out_row.addWidget(self.output, 1)
        out_row.addWidget(browse)
        out_form.addRow("Save backup to", out_row)
        lay.addLayout(out_form)

        # Optional Repair Shop / Job Details (hidden by default for home users, always open in Workshop mode)
        self.workshop_toggle = QCheckBox("Add repair shop / job details (Ticket no., Customer name)")
        self.workshop_toggle.setChecked(bool(settings.workshop_mode))
        self.workshop_toggle.toggled.connect(self._toggle_workshop)
        lay.addWidget(self.workshop_toggle)

        self.workshop_box = QWidget()
        wf = QFormLayout(self.workshop_box)
        wf.setContentsMargins(16, 0, 0, 0)
        wf.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.ticket = QLineEdit()
        self.ticket.setPlaceholderText("optional (e.g. 1234)")
        self.customer = QLineEdit()
        self.customer.setPlaceholderText("optional (e.g. Jane Smith)")
        wf.addRow("Ticket no.", self.ticket)
        wf.addRow("Customer name", self.customer)
        self.workshop_box.setVisible(bool(settings.workshop_mode))
        lay.addWidget(self.workshop_box)

        self.add_to_previous = QCheckBox()
        self.add_to_previous.hide()
        lay.addWidget(self.add_to_previous)

        # Collapsible connection troubleshooting helper (clean, unobtrusive)
        self.help_toggle = QPushButton("Having trouble connecting? (Android, iPhone, broken screen) ▸")
        self.help_toggle.setFlat(True)
        self.help_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.help_toggle.setStyleSheet("text-align: left; padding: 2px 0; font-weight: 500;")
        self.help_toggle.clicked.connect(self._toggle_help)
        lay.addWidget(self.help_toggle)

        self.help_box = QFrame()
        set_role(self.help_box, card=True)
        hlay = QVBoxLayout(self.help_box)
        hlay.setContentsMargins(14, 10, 14, 10)
        self.help = QLabel(
            "<b>Android:</b> Unlock the phone, swipe down from the top, tap the USB notification, and "
            "choose <b>File transfer</b>. (For faster backups and direct contacts, turn on USB debugging "
            "and tap <b>Allow</b>.)<br>"
            "<b>iPhone:</b> Unlock the iPhone, tap <b>Trust</b>, and enter your passcode. Make sure "
            "<b>Apple Devices</b> (Microsoft Store) or standalone <b>iTunes</b> (apple.com) is installed "
            "(see <i>Setup &amp; Drivers</i> above).<br>"
            + messages.BROKEN_SCREEN_HELP
        )
        self.help.setWordWrap(True)
        self.help.setTextFormat(Qt.TextFormat.RichText)
        set_role(self.help, muted=True)
        hlay.addWidget(self.help)
        self.help_box.hide()
        lay.addWidget(self.help_box)

        lay.addStretch(1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.contacts_btn = QPushButton("Contacts only")
        self.contacts_btn.setToolTip("Export only the phone's contacts (vCard, CSV, Excel, PDF) without scanning photos.")
        self.contacts_btn.clicked.connect(self._contacts_only)
        self.scan_btn = QPushButton("Scan phone")
        set_role(self.scan_btn, primary=True)
        self.scan_btn.clicked.connect(self._scan)
        buttons.addWidget(self.contacts_btn)
        buttons.addWidget(self.scan_btn)
        lay.addLayout(buttons)
        self.set_ready(False)

    # --- inputs ------------------------------------------------------------------------------

    def _toggle_workshop(self, on: bool) -> None:
        self.workshop_box.setVisible(on)

    def _toggle_help(self) -> None:
        vis = not self.help_box.isVisible()
        self.help_box.setVisible(vis)
        arrow = "▾" if vis else "▸"
        self.help_toggle.setText(f"Having trouble connecting? (Android, iPhone, broken screen) {arrow}")

    def apply_settings(self) -> None:
        if self.settings.output_root:
            self.output.setText(self.settings.output_root)
        self.workshop_toggle.setChecked(bool(self.settings.workshop_mode))
        self.workshop_box.setVisible(bool(self.settings.workshop_mode))

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Backup folder", self.output.text())
        if folder:
            self.output.setText(os.path.normpath(folder))

    def output_root(self) -> str:
        return self.output.text().strip()

    def _check_output(self) -> bool:
        raw = self.output_root()
        if not raw:
            self.status.setText("Please choose a backup folder first.")
            return False
        root = Path(raw)
        try:
            root.mkdir(parents=True, exist_ok=True)
            probe = root / ".openphonebackup-write-test"
            probe.write_text("ok")
            probe.unlink()
        except OSError:
            self.status.setText(messages.CHECK_OUTPUT_FAIL)
            return False
        self.settings.output_root = str(root)
        return True

    def _scan(self) -> None:
        if not self._check_output():
            return
        existing = self.previous_folder if self.add_to_previous.isChecked() else None
        self.scanRequested.emit(self.output_root(), self.ticket.text().strip(), self.customer.text().strip(), existing)

    def _contacts_only(self) -> None:
        if self._check_output():
            self.contactsOnlyRequested.emit(self.output_root(), self.ticket.text().strip(), self.customer.text().strip())

    def _picked(self, index: int) -> None:
        if 0 <= index < len(self.phones):
            self.phoneChosen.emit(self.phones[index])

    def reset_fields(self) -> None:
        self.ticket.clear()
        self.customer.clear()

    # --- updates from the controller ----------------------------------------------------------

    def set_ready(self, ready: bool) -> None:
        self.scan_btn.setEnabled(ready)
        self.contacts_btn.setEnabled(ready)

    def show_phones(self, phones: list[PhoneState], phone: PhoneState | None, details: dict | None,
                    unfinished: list[dict], previous: dict | None) -> None:
        self.phones = phones
        self.phone = phone
        self.picker.blockSignals(True)
        self.picker.clear()
        if len(phones) > 1:
            self.picker.addItems([f"{p.title} ({', '.join(p.connections) or p.status})" for p in phones])
            if phone in phones:
                self.picker.setCurrentIndex(phones.index(phone))
            self.picker.show()
        else:
            self.picker.hide()
        self.picker.blockSignals(False)
        self.card.show_phone(phone, details)

        lines = []
        if not phones:
            lines.append(messages.NO_PHONE)
        elif len(phones) > 1:
            lines.append(messages.TWO_PHONES)
        if phone is not None:
            if phone.status != READY or len(phones) == 1:
                lines.append(phone.message)
            info = (details or {}).get("info")
            if info and info.battery_pct is not None and info.battery_pct < 15:
                lines.append(messages.LOW_BATTERY)
            if details and details.get("loading"):
                lines.append("Reading phone details...")
            elif details and details.get("error"):
                lines.append(messages.DISCONNECTED if "gone" in details["error"].lower() else phone.message)
        self.status.setText("<br>".join(rich(t) for t in lines if t))
        hints = list(phone.hints) if phone else []
        kind = (details or {}).get("kind")
        if kind == "mtp":
            hints.append(messages.MTP_SCREEN_TIMEOUT_TIP)
        if kind == "ptp":
            hints.append(messages.PTP_KEEP_ORIGINALS)
        if phone is not None and phone.platform == "ios":
            hints.append(messages.IPHONE_NOT_AVAILABLE_OVER_USB)
        self.hints.setText("<br>".join(hints))
        ready = bool(phone and phone.usable_backends() and details and details.get("info"))
        self.set_ready(ready)

        # Resume banner for this phone, or for any unfinished job when no phone is connected.
        self.resume_folder = None
        if unfinished:
            j = unfinished[0]
            done, total = j.get("done") or 0, j.get("total") or 0
            who = html.escape(str(j.get("customer") or j.get("model") or Path(j["job_folder"]).name))
            self.resume_folder = j["job_folder"]
            self.resume_banner.show_message(messages.RESUME_FOUND.format(who=who, done=done, total=total),
                                            "Resume", lambda: self.resumeRequested.emit(self.resume_folder))
        else:
            self.resume_banner.clear()
        self.previous_folder = previous["job_folder"] if previous else None
        if previous:
            self.add_to_previous.setText(messages.plain(messages.PREVIOUS_FOUND.format(
                folder=Path(previous["job_folder"]).name)))
            self.add_to_previous.show()
        else:
            self.add_to_previous.setChecked(False)
            self.add_to_previous.hide()
