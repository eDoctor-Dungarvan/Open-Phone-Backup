"""Backup progress: overall bar, current file, MB/s, ETA, counters."""

from __future__ import annotations

from PySide6.QtWidgets import QGridLayout, QLabel, QProgressBar, QVBoxLayout, QWidget

from ...core.diskspace import human
from ..style import set_role


def fmt_eta(seconds: float | None) -> str:
    if not seconds:
        return "--"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h} h {m:02d} min" if h else f"{m} min {s:02d} s"


class ProgressPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(True)
        self.bar.setMinimumHeight(30)
        lay.addWidget(self.bar)
        self.current = QLabel("")
        set_role(self.current, muted=True)
        lay.addWidget(self.current)
        self.file_bar = QProgressBar()
        self.file_bar.setRange(0, 1000)
        self.file_bar.setMaximumHeight(10)
        self.file_bar.setTextVisible(False)
        self.file_bar.hide()
        lay.addWidget(self.file_bar)
        grid = QGridLayout()
        grid.setHorizontalSpacing(30)
        self.values: dict[str, QLabel] = {}
        for i, key in enumerate(["Speed", "Time left", "Copied", "Verified", "Duplicates skipped", "Failed"]):
            k = QLabel(key)
            set_role(k, muted=True)
            v = QLabel("-")
            set_role(v, subheading=True)
            grid.addWidget(k, 0, i)
            grid.addWidget(v, 1, i)
            self.values[key] = v
        lay.addLayout(grid)

    def reset(self) -> None:
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.bar.setFormat("0%")
        self.current.setText("")
        self.file_bar.setValue(0)
        self.file_bar.hide()
        for v in self.values.values():
            v.setText("-")

    def set_busy(self, label: str) -> None:
        self.bar.setRange(0, 0)   # indeterminate busy pulse while waiting for phone/contacts
        self.current.setText(label)

    def update_sub_progress(self, label: str, done: int, total: int) -> None:
        if not label and total == 0:
            self.bar.setRange(0, 1000)
            return
        self.current.setText(label)
        if total > 0:
            self.bar.setRange(0, 1000)
            self.bar.setValue(min(1000, int(1000 * done / total)))
            self.bar.setFormat(f"{int(100 * done / total)}%   ({done:,} of {total:,})")
        else:
            self.bar.setRange(0, 0)

    def set_paused(self) -> None:
        self.values["Speed"].setText("-")
        self.values["Time left"].setText("paused")

    def update_progress(self, p) -> None:
        if self.bar.maximum() == 0:
            self.bar.setRange(0, 1000)
        done = p.done_bytes + p.current_done
        frac = done / p.total_bytes if p.total_bytes else (1.0 if p.done_files >= p.total_files else 0.0)
        self.bar.setValue(int(min(1.0, frac) * 1000))
        self.bar.setFormat(f"{frac * 100:.0f}%   {p.done_files:,} of {p.total_files:,} files   "
                           f"{human(done)} of {human(p.total_bytes)}")
        self.current.setText(("Waiting for the phone... " if p.stalled else "") + (p.current_name or ""))
        if p.current_size > 50 * 1024 * 1024:
            self.file_bar.show()
            self.file_bar.setValue(int(1000 * p.current_done / max(p.current_size, 1)))
        else:
            self.file_bar.hide()
        self.values["Speed"].setText(f"{p.speed_bps / 1e6:.1f} MB/s" if p.speed_bps else "-")
        self.values["Time left"].setText(fmt_eta(p.eta_seconds))
        self.values["Copied"].setText(f"{p.copied:,}")
        self.values["Verified"].setText(f"{p.verified:,}")
        self.values["Duplicates skipped"].setText(f"{p.duplicates:,}")
        self.values["Failed"].setText(f"{p.failed:,}")
