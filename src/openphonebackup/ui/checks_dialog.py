"""Setup & Drivers dialog: checks Apple driver, output folder, ADB, and ExifTool,
with 1-click official download/install actions for missing components."""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton,
    QVBoxLayout,
)

from .. import APP_NAME, messages
from ..core.job_controller import Worker
from ..platform import tools_setup
from .style import BAD_COLOR, OK_COLOR, set_role

log = logging.getLogger(__name__)


def run_checks(output_root: str, exiftool_path: str, adb_server) -> list[dict]:
    """Run environment checks off the UI thread.
    Returns list of {"id": str, "ok": bool, "optional": bool, "text": str}."""
    from ..platform import apple_service
    from ..platform.exiftool import ExifTool

    out: list[dict] = []

    # 1. Output folder
    try:
        if not (output_root or "").strip():
            raise OSError("empty path")
        root = Path(output_root)
        root.mkdir(parents=True, exist_ok=True)
        probe = root / ".openphonebackup-write-test"
        probe.write_text("ok")
        probe.unlink()
        out.append({"id": "output", "ok": True, "optional": False, "text": messages.CHECK_OUTPUT_OK})
    except OSError:
        out.append({"id": "output", "ok": False, "optional": False, "text": messages.CHECK_OUTPUT_FAIL})

    # 2. ExifTool (bundled)
    try:
        with ExifTool(exiftool_path) as et:
            ver = et.version()
        out.append({"id": "exiftool", "ok": True, "optional": False,
                    "text": f"{messages.CHECK_EXIFTOOL_OK} (v{ver})"})
    except Exception:
        out.append({"id": "exiftool", "ok": False, "optional": True, "text": messages.CHECK_EXIFTOOL_FAIL})

    # 3. Android ADB (optional fast mode; File transfer / MTP works without it!)
    if adb_server is not None:
        if adb_server.is_installed():
            try:
                adb_server.client()
                out.append({"id": "adb", "ok": True, "optional": True, "text": messages.CHECK_ADB_OK})
            except Exception:
                out.append({"id": "adb", "ok": False, "optional": True, "text": messages.CHECK_ADB_FAIL})
        else:
            out.append({"id": "adb", "ok": False, "optional": True, "text": messages.CHECK_ADB_NOT_DOWNLOADED})

    # 4. Apple Mobile Device Service (needed for iPhones)
    st = apple_service.status()
    apple_ok = st.ok or bool(st.service_name)
    out.append({
        "id": "apple",
        "ok": apple_ok,
        "optional": True,
        "text": messages.CHECK_APPLE_OK if apple_ok else messages.CHECK_APPLE_MISSING,
    })

    return out


class ChecksDialog(QDialog):
    done_signal = Signal(list)
    dl_progress = Signal(int, int)
    dl_done = Signal(bool, str)

    def __init__(self, settings, adb_server=None, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.adb_server = adb_server
        self._cancel_dl = threading.Event()
        self._workers: list[Worker] = []

        self.setWindowTitle(f"{APP_NAME} - Setup & Drivers")
        self.setMinimumWidth(680)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(12)

        self._intro = QLabel(
            "<b>Quick PC check:</b> Android phones work immediately over standard File transfer (MTP) "
            "with no extra drivers. Optional tools below enable fast Android mode (ADB) and full iPhone backups."
        )
        self._intro.setWordWrap(True)
        self._intro.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self._intro)

        self.status_box = QFrame()
        set_role(self.status_box, card=True)
        sb_lay = QVBoxLayout(self.status_box)
        sb_lay.setContentsMargins(14, 12, 14, 12)
        self.text = QLabel("Checking this PC...")
        self.text.setWordWrap(True)
        self.text.setTextFormat(Qt.TextFormat.RichText)
        sb_lay.addWidget(self.text)
        lay.addWidget(self.status_box)

        # 1-click helper action buttons
        actions = QFrame()
        self.actions_box = actions
        set_role(actions, card=True)
        act_lay = QVBoxLayout(actions)
        act_lay.setContentsMargins(14, 12, 14, 12)
        act_lay.setSpacing(10)
        act_title = QLabel("Optional 1-click downloads & drivers")
        set_role(act_title, subheading=True)
        act_lay.addWidget(act_title)

        row1 = QHBoxLayout()
        self.adb_btn = QPushButton("Download Android Tools (ADB, ~8 MB)")
        self.adb_btn.setToolTip("Downloads official platform-tools directly from Google (dl.google.com).")
        self.adb_btn.clicked.connect(self._download_adb)
        row1.addWidget(self.adb_btn)
        row1.addStretch(1)
        act_lay.addLayout(row1)

        row_apple = QHBoxLayout()
        row_apple.setSpacing(8)
        self.apple_btn = QPushButton("Install Apple Devices (Microsoft Store)")
        self.apple_btn.setToolTip("Recommended on Windows 10/11: opens Apple Devices in the Microsoft Store.")
        self.apple_btn.clicked.connect(tools_setup.open_apple_devices_store)
        self.itunes_btn = QPushButton("Download iTunes 64-bit (no Store needed)")
        self.itunes_btn.setToolTip(
            "Direct official standalone installer from apple.com (use if Microsoft Store isn't available)."
        )
        self.itunes_btn.clicked.connect(lambda: tools_setup.open_url(tools_setup.ITUNES_WIN64_URL))
        row_apple.addWidget(self.apple_btn)
        row_apple.addWidget(self.itunes_btn)
        row_apple.addStretch(1)
        act_lay.addLayout(row_apple)

        self._apple_note = QLabel(
            "<b>For iPhones:</b> Install either <b>Apple Devices</b> or standalone <b>iTunes</b> "
            "(either one installs Apple's USB driver, and you don't need to open iTunes or sign in to Apple ID), "
            "then click <b>Re-check</b>."
        )
        self._apple_note.setTextFormat(Qt.TextFormat.RichText)
        self._apple_note.setWordWrap(True)
        set_role(self._apple_note, muted=True)
        act_lay.addWidget(self._apple_note)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        sam_btn = QPushButton("Samsung USB Driver page")
        sam_btn.clicked.connect(lambda: tools_setup.open_url(tools_setup.SAMSUNG_DRIVER_URL))
        goo_btn = QPushButton("Google USB Driver page")
        goo_btn.clicked.connect(lambda: tools_setup.open_url(tools_setup.GOOGLE_DRIVER_URL))
        self._driver_note = QLabel(
            "Android USB drivers are only needed if Windows shows a driver warning in USB debugging mode. "
            "OpenPhoneBackup only talks to phones over USB: if a firewall pop-up ever appears for "
            "<b>adb.exe</b>, you can safely click <b>Cancel</b> (or Allow); USB backups work either way."
        )
        self._driver_note.setTextFormat(Qt.TextFormat.RichText)
        self._driver_note.setWordWrap(True)
        set_role(self._driver_note, muted=True)
        row2.addWidget(sam_btn)
        row2.addWidget(goo_btn)
        row2.addStretch(1)
        act_lay.addLayout(row2)
        act_lay.addWidget(self._driver_note)

        self.dl_bar = QProgressBar()
        self.dl_bar.setRange(0, 100)
        self.dl_bar.hide()
        act_lay.addWidget(self.dl_bar)
        self.dl_status = QLabel("")
        self.dl_status.setWordWrap(True)
        set_role(self.dl_status, muted=True)
        self.dl_status.hide()
        act_lay.addWidget(self.dl_status)
        lay.addWidget(actions)

        bottom = QHBoxLayout()
        self.recheck_btn = QPushButton("Re-check")
        self.recheck_btn.clicked.connect(self._start_check)
        bottom.addWidget(self.recheck_btn)
        bottom.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.accept)
        buttons.accepted.connect(self.accept)
        bottom.addWidget(buttons)
        lay.addLayout(bottom)

        self.done_signal.connect(self._show)
        self.dl_progress.connect(self._on_dl_progress)
        self.dl_done.connect(self._on_dl_done)
        self._fit_height()
        self._start_check()

    def _fit_height(self) -> None:
        """Grow the dialog to the exact height-for-width needed so wrapped labels
        and buttons are never vertically squished when check results load."""
        lay = self.layout()
        if lay is None:
            return
        for w in (self.text, self.status_box, self.dl_status, self.dl_bar):
            w.updateGeometry()
        for sub in (self.status_box.layout(), self.actions_box.layout(), lay):
            if sub is not None:
                sub.invalidate()
        lay.activate()
        width = max(self.width(), self.minimumWidth(), lay.sizeHint().width())
        outer_w = max(240, width - 36)
        inner_w = max(200, width - 64)
        for lbl, w_avail in (
            (self._intro, outer_w),
            (self.text, inner_w),
            (self._apple_note, inner_w),
            (self._driver_note, inner_w),
        ):
            lbl.setMinimumHeight(0)
            lbl.setMinimumHeight(lbl.heightForWidth(w_avail) if lbl.hasHeightForWidth()
                                 else lbl.sizeHint().height())
        for box in (self.status_box, self.actions_box):
            box.updateGeometry()
            if box.layout() is not None:
                box.layout().invalidate()
        lay.invalidate()
        lay.activate()
        h = lay.totalHeightForWidth(width) if lay.hasHeightForWidth() else lay.sizeHint().height()
        if h > 0:
            self.setMinimumHeight(h)
            self.resize(width, max(self.height(), h))

    def _spawn(self, fn, name: str) -> Worker:
        w = Worker(fn, name, self)
        self._workers.append(w)
        w.finished.connect(lambda w=w: self._workers.remove(w) if w in self._workers else None)
        w.start()
        return w

    def _start_check(self) -> None:
        self.recheck_btn.setEnabled(False)
        self.text.setText("Checking this PC...")
        args = (self.settings.output_root, self.settings.effective_exiftool_path(), self.adb_server)
        self._spawn(lambda: self.done_signal.emit(run_checks(*args)), "first-run-checks")

    def _show(self, results: list) -> None:
        self.recheck_btn.setEnabled(True)
        rows = []
        by_id = {r["id"]: r for r in results}
        for r in results:
            if r["ok"]:
                mark = f"<span style='color:{OK_COLOR}'>✔</span>"
            elif r.get("optional"):
                mark = "<span style='color:#C68A00'>●</span>"
            else:
                mark = f"<span style='color:{BAD_COLOR}'>✘</span>"
            rows.append(f"<p style='margin:4px 0'>{mark}&nbsp; {r['text']}</p>")
        self.text.setText("".join(rows))
        adb_ok = by_id.get("adb", {}).get("ok", False)
        self.adb_btn.setText("Re-download Android Tools (ADB)" if adb_ok else "Download Android Tools (ADB, ~8 MB)")
        self._fit_height()

    def _download_adb(self) -> None:
        self._cancel_dl.clear()
        self.adb_btn.setEnabled(False)
        self.recheck_btn.setEnabled(False)
        self.dl_bar.setValue(0)
        self.dl_bar.show()
        self.dl_status.setText("Downloading official Android Platform Tools from Google...")
        self.dl_status.show()
        self._fit_height()

        def work() -> None:
            try:
                tools_setup.download_adb(
                    progress=lambda got, total: self.dl_progress.emit(got, total),
                    cancel=self._cancel_dl,
                )
                if self.adb_server is not None:
                    self.adb_server.refresh_exe()
                self.dl_done.emit(True, "Android Tools (ADB) installed successfully.")
            except Exception as e:
                log.warning("ADB download failed: %s", e)
                self.dl_done.emit(False, f"Could not download Android Tools: {e}")

        self._spawn(work, "download-adb")

    def _on_dl_progress(self, got: int, total: int) -> None:
        if total > 0:
            self.dl_bar.setRange(0, 100)
            self.dl_bar.setValue(min(100, int(100 * got / total)))
            self.dl_status.setText(f"Downloading... {got / 1e6:.1f} MB of {total / 1e6:.1f} MB")
        else:
            self.dl_bar.setRange(0, 0)
            self.dl_status.setText(f"Downloading... {got / 1e6:.1f} MB")

    def _on_dl_done(self, ok: bool, msg: str) -> None:
        self.adb_btn.setEnabled(True)
        self.recheck_btn.setEnabled(True)
        self.dl_bar.hide()
        self.dl_status.setText(msg)
        self._fit_height()
        if ok:
            self._start_check()

    def done(self, result: int) -> None:
        self._cancel_dl.set()
        for w in list(self._workers):
            if w.isRunning():
                w.wait(5000)
        super().done(result)
