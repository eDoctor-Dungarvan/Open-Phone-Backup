"""Step 2: Scan and select. Live scan progress, category tree, filters, totals."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ...core import selection
from ...core.diskspace import free_bytes, human
from ..style import set_role
from ..widgets.category_tree import CategoryTree


class ScanPage(QWidget):
    nextRequested = Signal()
    backRequested = Signal()
    cancelRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.job = None
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.progress = QLabel("Scanning...")
        set_role(self.progress, subheading=True)
        top.addWidget(self.progress, 1)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.cancelRequested)
        top.addWidget(self.cancel_btn)
        lay.addLayout(top)

        self.notices = QLabel()
        self.notices.setWordWrap(True)
        self.notices.setTextFormat(Qt.TextFormat.RichText)
        self.notices.hide()
        lay.addWidget(self.notices)

        filters = QHBoxLayout()
        filters.addWidget(QLabel("Show and copy:"))
        self.photos = QCheckBox("Photos")
        self.videos = QCheckBox("Videos")
        self.audio = QCheckBox("Audio")
        self.photos.setChecked(True)
        self.videos.setChecked(True)
        for cb in (self.photos, self.videos, self.audio):
            cb.toggled.connect(self.refresh)
            filters.addWidget(cb)
        filters.addStretch(1)
        lay.addLayout(filters)

        self.tree = CategoryTree()
        self.tree.toggled.connect(self._toggled)
        lay.addWidget(self.tree, 1)

        self.totals = QLabel()
        set_role(self.totals, subheading=True)
        lay.addWidget(self.totals)

        nav = QHBoxLayout()
        self.back_btn = QPushButton("Back")
        self.back_btn.clicked.connect(self.backRequested)
        nav.addWidget(self.back_btn)
        nav.addStretch(1)
        self.next_btn = QPushButton("Next: options")
        set_role(self.next_btn, primary=True)
        self.next_btn.clicked.connect(self.nextRequested)
        nav.addWidget(self.next_btn)
        lay.addLayout(nav)
        self.set_scanning(True)

    def types(self) -> list[str]:
        return selection.media_types(self.photos.isChecked(), self.videos.isChecked(), self.audio.isChecked())

    def set_scanning(self, scanning: bool) -> None:
        self.cancel_btn.setVisible(scanning)
        self.back_btn.setEnabled(not scanning)
        self.next_btn.setEnabled(not scanning)
        self.tree.setEnabled(not scanning)
        for cb in (self.photos, self.videos, self.audio):
            cb.setEnabled(not scanning)
        if scanning:
            self.tree.clear()
            self.totals.clear()
            self.notices.hide()
            self.progress.setText("Scanning...")

    def on_progress(self, p) -> None:
        self.progress.setText(f"Scanning... {p.folders:,} folders, {p.files:,} files, "
                              f"{p.media:,} photos/videos found, {int(p.elapsed)} s")

    def on_done(self, ok: bool, message: str, job) -> None:
        self.set_scanning(False)
        if not ok:
            self.progress.setText(message or "Scan failed.")
            self.next_btn.setEnabled(False)
            return
        self.job = job
        stats = job.store.get_meta("scan_stats", {})
        self.progress.setText(f"Scan finished: {stats.get('files', 0):,} files in {stats.get('folders', 0):,} "
                              f"folders ({stats.get('seconds', 0):.0f} s).")
        notes = [n["message"] for n in job.store.notices()]
        self.notices.setText("<br>".join(f"⚠ {n}" for n in notes))
        self.notices.setVisible(bool(notes))
        self.refresh()

    def refresh(self) -> None:
        if self.job is None:
            return
        types = self.types()
        self.tree.populate(selection.build_tree(self.job.store, types))
        t = selection.selection_totals(self.job.store, types, sorted(self.job.rules.types["heic"]))
        try:
            free = human(free_bytes(self.job.folder))
        except OSError:
            free = "?"
        self.totals.setText(f"Selected: {t['files']:,} files, {human(t['bytes'])}.   Free on backup drive: {free}")
        self.next_btn.setEnabled(t["files"] > 0)

    def _toggled(self, path: str, reason, selected: bool) -> None:
        if self.job is None:
            return
        selection.set_selected(self.job.store, path, reason, selected)
        self.refresh()
