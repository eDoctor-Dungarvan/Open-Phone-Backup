"""Step 5: Done. Summary, warnings, folder actions, gentle review note."""

from __future__ import annotations

import html
import os
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout,
    QWidget,
)

from ... import CREATOR_NAME, REVIEW_URL, messages
from ...core.diskspace import human
from ..style import set_role


def open_path(path: Path) -> None:
    if path.exists() and os.name == "nt":
        os.startfile(str(path))


class DonePage(QWidget):
    newJobRequested = Signal()
    resumeRequested = Signal(str)
    cleanupRequested = Signal()
    lookForContactsRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.job = None
        lay = QVBoxLayout(self)
        lay.setSpacing(12)

        self.title = QLabel("Backup finished")
        set_role(self.title, heading=True)
        lay.addWidget(self.title)

        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(30)
        lay.addLayout(self.grid)
        self.labels: dict[str, QLabel] = {}
        self.values: dict[str, QLabel] = {}
        for i, key in enumerate(["Copied and checked", "Duplicates skipped", "Could not copy", "JPG copies",
                                 "Contacts"]):
            k = QLabel(key)
            set_role(k, muted=True)
            v = QLabel("-")
            set_role(v, subheading=True)
            self.grid.addWidget(k, 0, i)
            self.grid.addWidget(v, 1, i)
            self.labels[key] = k
            self.values[key] = v

        self.warnings = QLabel()
        self.warnings.setWordWrap(True)
        self.warnings.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.warnings)

        folder_row = QHBoxLayout()
        self.folder = QLineEdit()
        self.folder.setReadOnly(True)
        self.copy_path_btn = QPushButton("Copy path")
        self.copy_path_btn.clicked.connect(self._copy_path)
        folder_row.addWidget(self.folder, 1)
        folder_row.addWidget(self.copy_path_btn)
        lay.addLayout(folder_row)

        # Gentle, non-pushy support card
        support = QFrame()
        set_role(support, card=True)
        slay = QHBoxLayout(support)
        slay.setContentsMargins(14, 10, 14, 10)
        snote = QLabel(
            f"Found OpenPhoneBackup helpful? It's 100% free for home &amp; repair-shop use — "
            f"if it saved your day, please consider leaving a quick "
            f"<a href='{REVIEW_URL}'><b>Google Review for {CREATOR_NAME}</b></a>. "
            f"It doesn't cost a cent and helps our little repair shop keep the lights on!"
        )
        snote.setWordWrap(True)
        snote.setTextFormat(Qt.TextFormat.RichText)
        snote.setOpenExternalLinks(True)
        set_role(snote, muted=True)
        slay.addWidget(snote)
        lay.addWidget(support)

        lay.addStretch(1)

        row = QHBoxLayout()
        self.open_folder = QPushButton("Open backup folder")
        self.open_folder.clicked.connect(lambda: open_path(self.job.folder) if self.job else None)
        self.open_report = QPushButton("Open report")
        self.open_report.clicked.connect(
            lambda: open_path(self.job.folder / "_backup-info" / "report.html") if self.job else None
        )
        self.open_contacts = QPushButton("Open contacts folder")
        self.open_contacts.clicked.connect(lambda: open_path(self.job.folder / "Contacts") if self.job else None)
        self.look_contacts = QPushButton("Look for contacts file")
        self.look_contacts.clicked.connect(self.lookForContactsRequested)
        self.cleanup = QPushButton("How to free up space")
        self.cleanup.clicked.connect(self.cleanupRequested)
        self.resume_btn = QPushButton("Resume backup")
        self.resume_btn.clicked.connect(lambda: self.resumeRequested.emit(str(self.job.folder)) if self.job else None)
        self.resume_btn.hide()
        new = QPushButton("New backup")
        set_role(new, primary=True)
        new.clicked.connect(self.newJobRequested)
        for b in (self.open_folder, self.open_report, self.open_contacts, self.look_contacts,
                  self.cleanup, self.resume_btn):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(new)
        lay.addLayout(row)

    def _copy_path(self) -> None:
        if self.folder.text():
            QApplication.clipboard().setText(self.folder.text())
            self.copy_path_btn.setText("Copied!")

    def show_job(self, job, status: str, contacts: dict | None, contacts_only: bool = False) -> None:
        self.job = job
        self.copy_path_btn.setText("Copy path")
        c = job.store.count_by_status()
        b = job.store.bytes_by_status()
        conv = dict(job.store.query("SELECT status, COUNT(*) FROM conversion GROUP BY status"))
        if contacts_only:
            self.title.setText("Contacts export finished" if status == "complete" else "Contacts export stopped")
        else:
            self.title.setText({"complete": "Backup finished", "cancelled": "Backup stopped (can be resumed)"}
                               .get(status, "Backup finished with problems"))

        for key in ("Copied and checked", "Duplicates skipped", "Could not copy", "JPG copies"):
            self.labels[key].setVisible(not contacts_only)
            self.values[key].setVisible(not contacts_only)

        self.values["Copied and checked"].setText(f"{c.get('verified', 0):,} ({human(b.get('verified', 0))})")
        self.values["Duplicates skipped"].setText(f"{c.get('skipped_duplicate', 0):,}")
        self.values["Could not copy"].setText(f"{c.get('failed', 0) + c.get('vanished', 0):,}")
        self.values["JPG copies"].setText(f"{conv.get('done', 0):,}")
        if contacts and contacts.get("ok"):
            self.values["Contacts"].setText(f"{contacts['count']:,}")
        else:
            self.values["Contacts"].setText("not exported" if contacts else "-")

        warnings = [html.escape(messages.plain(n["message"])) for n in job.store.notices()]
        if contacts and not contacts.get("ok"):
            warnings.append("Contacts: " + html.escape(str(contacts.get("reason", ""))))
        if c.get("failed", 0) or c.get("vanished", 0):
            warnings.append("Some files could not be copied. See the report (errors.csv) for the list.")
        self.warnings.setText("<br>".join(f"⚠ {w}" for w in warnings))
        self.warnings.setVisible(bool(warnings))
        self.folder.setText(str(job.folder))

        has_contacts = (job.folder / "Contacts").exists()
        self.open_contacts.setVisible(has_contacts)
        android = job.meta.get("platform") == "android"
        # Show "Look for contacts file" on Android whenever contacts weren't exported (including ADB fallback).
        self.look_contacts.setVisible(android and not (contacts or {}).get("ok"))
        # In v0.1, hide the unimplemented Android cleanup button; keep iPhone space-freeing instructions.
        self.cleanup.setVisible(not android and not contacts_only)
        self.resume_btn.setVisible(status != "complete" and not contacts_only)
