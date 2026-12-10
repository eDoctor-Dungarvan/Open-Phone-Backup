"""Step 3: Options — clean essentials upfront, pro/advanced options neatly collapsible."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QGroupBox, QHBoxLayout, QLabel, QPushButton, QRadioButton, QVBoxLayout,
    QWidget,
)

from ... import messages
from ...core import selection
from ...core.diskspace import human
from ...core.job import JobOptions
from ..style import set_role

INCLUDE = [("trashed", "Phone trash / recently deleted"),
           ("statuses", "WhatsApp statuses (other people's content)"),
           ("stickers", "WhatsApp stickers and profile photos"),
           ("unknown", "Files of unknown type from photo folders")]


class OptionsPage(QWidget):
    startRequested = Signal(object)    # JobOptions
    backRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.job = None
        self._loaded_folder: str | None = None
        self.types: list[str] = []
        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        # --- Essential Options (simple & clear for every user) ---
        box = QGroupBox("Folder organisation && photo format")
        b = QVBoxLayout(box)
        self.by_source = QRadioButton("By source (Camera, WhatsApp, Screenshots...)")
        self.by_month = QRadioButton("By source, then month (Camera/2026-10/...)")
        self.by_source.setChecked(True)
        group = QButtonGroup(self)
        group.addButton(self.by_source)
        group.addButton(self.by_month)
        b.addWidget(self.by_source)
        b.addWidget(self.by_month)
        self.jpgs = QCheckBox("Also make normal JPG copies of iPhone HEIC photos (originals kept untouched)")
        self.jpgs.setChecked(True)
        b.addWidget(self.jpgs)
        lay.addWidget(box)

        box = QGroupBox("Contacts")
        b = QVBoxLayout(box)
        self.contacts = QCheckBox("Export contacts (all common formats: vCard, Google/Outlook CSV, Excel, PDF)")
        b.addWidget(self.contacts)
        self.contacts_hint = QLabel()
        self.contacts_hint.setWordWrap(True)
        set_role(self.contacts_hint, muted=True)
        b.addWidget(self.contacts_hint)
        lay.addWidget(box)

        # --- Collapsible Advanced Options ---
        self.adv_toggle = QPushButton("Advanced options (file renaming, strict verification, extra folders) ▸")
        self.adv_toggle.setFlat(True)
        self.adv_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.adv_toggle.setStyleSheet("text-align: left; padding: 4px 0; font-weight: 600;")
        self.adv_toggle.clicked.connect(self._toggle_advanced)
        lay.addWidget(self.adv_toggle)

        self.adv_panel = QWidget()
        adv_lay = QVBoxLayout(self.adv_panel)
        adv_lay.setContentsMargins(0, 0, 0, 0)
        adv_lay.setSpacing(8)

        box = QGroupBox("File naming && verification")
        b = QVBoxLayout(box)
        self.rename = QCheckBox("Rename files to the date taken (2026-10-31_19-45-00_IMG_1234.HEIC)")
        b.addWidget(self.rename)
        self.rename_hint = QLabel("Suggested for iPhones: their file names restart after IMG_9999.")
        set_role(self.rename_hint, muted=True)
        b.addWidget(self.rename_hint)
        self.dupes = QCheckBox("Skip exact duplicates (same file content)")
        self.dupes.setChecked(True)
        self.dupes.setEnabled(False)
        b.addWidget(self.dupes)
        row = QHBoxLayout()
        row.addWidget(QLabel("Verification:"))
        self.standard = QRadioButton("Standard (fast, verifies every copied file on PC)")
        self.strict = QRadioButton("Strict (also compares against phone checksum)")
        self.standard.setChecked(True)
        g2 = QButtonGroup(self)
        g2.addButton(self.standard)
        g2.addButton(self.strict)
        row.addWidget(self.standard)
        row.addWidget(self.strict)
        row.addStretch(1)
        b.addLayout(row)
        self.reread = QCheckBox("File transfer mode: re-read every file from the phone to compare (slower)")
        b.addWidget(self.reread)
        self.strict.toggled.connect(lambda on: self.reread.setEnabled(on))
        self.reread.setEnabled(False)
        adv_lay.addWidget(box)

        box = QGroupBox("Also include normally-skipped items")
        b = QVBoxLayout(box)
        self.include: dict[str, QCheckBox] = {}
        for reason, label in INCLUDE:
            cb = QCheckBox(label)
            cb.toggled.connect(lambda on, r=reason: self._include(r, on))
            b.addWidget(cb)
            self.include[reason] = cb
        adv_lay.addWidget(box)

        self.adv_panel.hide()
        lay.addWidget(self.adv_panel)

        self.space = QLabel()
        self.space.setWordWrap(True)
        set_role(self.space, subheading=True)
        lay.addWidget(self.space)
        lay.addStretch(1)
        nav = QHBoxLayout()
        back = QPushButton("Back")
        back.clicked.connect(self.backRequested)
        nav.addWidget(back)
        nav.addStretch(1)
        self.start_btn = QPushButton("Start backup")
        set_role(self.start_btn, primary=True)
        self.start_btn.clicked.connect(self._start)
        nav.addWidget(self.start_btn)
        lay.addLayout(nav)
        self.jpgs.toggled.connect(self.update_space)

    def _set_advanced(self, show: bool) -> None:
        self.adv_panel.setVisible(show)
        arrow = "▾" if show else "▸"
        self.adv_toggle.setText(f"Advanced options (file renaming, strict verification, extra folders) {arrow}")

    def _toggle_advanced(self) -> None:
        self._set_advanced(not self.adv_panel.isVisible())

    def load(self, job, types: list[str], kind: str, platform: str, ios_estimate: dict | None = None) -> None:
        folder_key = str(job.folder)
        is_new_job = folder_key != self._loaded_folder
        self.job = job
        self._loaded_folder = folder_key
        self.types = types
        ios = platform == "ios"
        self.rename_hint.setVisible(ios)
        self.reread.setVisible(kind == "mtp")

        # Reset defaults only when opening a brand-new job (preserve user picks when clicking Back -> Next).
        if is_new_job:
            self.by_source.setChecked(True)
            self.rename.setChecked(False)
            self.jpgs.setChecked(True)
            self.standard.setChecked(True)
            self.reread.setChecked(False)
            self.contacts.setChecked(not ios)
            self._set_advanced(False)

        if ios:
            text = "iPhone contacts need a temporary local backup and your iPhone passcode (typed on the phone). "
            if ios_estimate and ios_estimate.get("minutes"):
                text += f"Estimated time for this iPhone: about {ios_estimate['minutes']} minute(s)."
            self.contacts_hint.setText(text)
        elif kind == "adb":
            self.contacts_hint.setText("Read over USB debugging. Nothing is installed on the phone.")
        else:
            self.contacts_hint.setText(messages.plain(messages.CONTACTS_PICKUP))

        for reason, cb in self.include.items():
            state = selection.reason_state(job.store, reason)
            cb.blockSignals(True)
            cb.setChecked(bool(state))
            cb.setEnabled(state is not None)
            cb.blockSignals(False)
        self.update_space()

    def _include(self, reason: str, on: bool) -> None:
        if self.job is not None:
            selection.set_reason(self.job.store, reason, on)
            self.update_space()

    def options(self) -> JobOptions:
        return JobOptions(layout="month" if self.by_month.isChecked() else "source",
                          rename_to_date=self.rename.isChecked(), jpg_copies=self.jpgs.isChecked(),
                          verify="strict" if self.strict.isChecked() else "standard",
                          mtp_reread=self.strict.isChecked() and self.reread.isChecked(),
                          photos="image" in self.types, videos="video" in self.types, audio="audio" in self.types,
                          contacts=self.contacts.isChecked())

    def update_space(self) -> None:
        if self.job is None:
            return
        opts = self.options()
        totals = self.job.totals(opts)
        try:
            space = self.job.space_check(opts)
        except OSError:
            self.space.setTextFormat(Qt.TextFormat.RichText)
            self.space.setText("<b>" + messages.DRIVE_REMOVED + "</b>")
            self.start_btn.setEnabled(False)
            return
        text = (f"{totals['files']:,} files ({human(totals['bytes'])}). Space needed with margin: "
                f"{human(space.needed)}. Free: {human(space.free)}.")
        if space.fat32:
            text += "<br>" + messages.FAT32_WARNING
        if not space.ok:
            text += "<br><b>" + messages.NOT_ENOUGH_SPACE.format(need=human(space.needed), free=human(space.free)) + "</b>"
        self.space.setTextFormat(Qt.TextFormat.RichText)
        self.space.setText(text)
        self.start_btn.setEnabled(space.ok and totals["files"] > 0)

    def _start(self) -> None:
        self.startRequested.emit(self.options())
