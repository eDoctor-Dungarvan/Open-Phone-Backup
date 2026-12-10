"""Step 4: Backup. Progress, counters, pause/cancel, issues, disconnect banner."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QListWidget, QPushButton, QVBoxLayout, QWidget

from ... import messages
from ..style import set_role
from ..widgets.banner import Banner
from ..widgets.progress_panel import ProgressPanel

STAGES = {"contacts": "Exporting contacts...", "copying": "Copying photos and videos...",
          "jpg": "Making JPG copies of HEIC photos...", "report": "Writing the report...", "done": "Finished."}


class BackupPage(QWidget):
    pauseRequested = Signal()
    resumeRequested = Signal()
    cancelRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.is_paused = False
        lay = QVBoxLayout(self)
        self.banner = Banner()
        lay.addWidget(self.banner)
        self.stage = QLabel("Starting...")
        set_role(self.stage, heading=True)
        lay.addWidget(self.stage)
        self.tip = QLabel()
        self.tip.setWordWrap(True)
        set_role(self.tip, muted=True)
        lay.addWidget(self.tip)
        self.panel = ProgressPanel()
        lay.addWidget(self.panel)
        lay.addWidget(QLabel("Latest problems:"))
        self.issues = QListWidget()
        self.issues.setMaximumHeight(160)
        lay.addWidget(self.issues)
        lay.addStretch(1)
        row = QHBoxLayout()
        row.addStretch(1)
        self.pause_btn = QPushButton("Pause")
        self.pause_btn.clicked.connect(self._pause_clicked)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.cancelRequested)
        row.addWidget(self.pause_btn)
        row.addWidget(self.cancel_btn)
        lay.addLayout(row)

    def reset(self, kind: str | None) -> None:
        self.is_paused = False
        self.pause_btn.setText("Pause")
        self.pause_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.panel.reset()
        self.issues.clear()
        self.banner.clear()
        self.stage.setText("Starting...")
        tips = {"mtp": messages.MTP_SCREEN_TIMEOUT_TIP, "ptp": messages.plain(messages.PTP_KEEP_ORIGINALS)}
        self.tip.setText(tips.get(kind or "", ""))

    def _pause_clicked(self) -> None:
        if self.is_paused:
            self.is_paused = False
            self.pause_btn.setText("Pause")
            self.resumeRequested.emit()
        else:
            self.is_paused = True
            self.pause_btn.setText("Continue")
            self.pauseRequested.emit()

    def on_stage(self, name: str) -> None:
        self.stage.setText(STAGES.get(name, name))
        self.pause_btn.setEnabled(name == "copying")
        if name in ("report", "done"):
            self.cancel_btn.setEnabled(False)
        if name == "contacts":
            self.panel.set_busy("Reading contacts from phone...")

    def on_progress(self, p) -> None:
        self.panel.update_progress(p)

    def on_sub_progress(self, label: str, done: int, total: int) -> None:
        self.panel.update_sub_progress(label, done, total)

    def on_issue(self, text: str) -> None:
        self.issues.insertItem(0, f"{datetime.now():%H:%M:%S}  {messages.plain(text)}")
        while self.issues.count() > 100:
            self.issues.takeItem(self.issues.count() - 1)

    def on_paused(self, reason: str, message: str, on_continue=None) -> None:
        self.panel.set_paused()
        if reason == "operator":
            return
        button = "Continue" if reason == "disk_full" else None
        self.banner.show_message(message, button, on_continue)

    def on_resumed(self) -> None:
        self.is_paused = False
        self.pause_btn.setText("Pause")
        self.banner.clear()
