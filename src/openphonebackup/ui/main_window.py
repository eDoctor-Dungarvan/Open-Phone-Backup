"""Main window: header, step bar, pages, subtle footer (plan section 15)."""

from __future__ import annotations

import logging
import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMainWindow, QMessageBox, QPushButton,
    QStackedWidget, QStyle, QSystemTrayIcon, QVBoxLayout, QWidget,
)

from .. import APP_NAME, CREATOR_NAME, REVIEW_URL, WEBSITE_URL, __version__, logs
from ..core.job_controller import JobController
from ..resources import icon_file
from .about_dialog import AboutDialog
from .checks_dialog import ChecksDialog
from .pages.backup import BackupPage
from .pages.cleanup import CleanupPage
from .pages.connect import ConnectPage
from .pages.done import DonePage
from .pages.options import OptionsPage
from .pages.scan import ScanPage
from .settings_dialog import SettingsDialog
from .style import set_role
from .widgets.step_bar import StepBar

log = logging.getLogger(__name__)

STEP_CONNECT, STEP_SCAN, STEP_OPTIONS, STEP_BACKUP, STEP_DONE = range(5)


class MainWindow(QMainWindow):
    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.setWindowTitle(f"{APP_NAME} v{__version__} — Phone Photo, Video & Contacts Backup")
        self.setMinimumSize(1100, 720)
        ico_path = icon_file()
        app_icon = QIcon(str(ico_path)) if ico_path.exists() else self.style().standardIcon(
            QStyle.StandardPixmap.SP_DriveHDIcon
        )
        self.setWindowIcon(app_icon)

        self.ctl = JobController(
            use_adb=settings.adb_enabled,
            rules_path=settings.effective_rules_path(),
            small_image_kb=settings.small_image_kb,
            exiftool_path=settings.effective_exiftool_path(),
            shop_name=settings.shop_name,
            parent=self,
        )
        self.contacts_summary: dict | None = None
        self.last_status = ""
        self._contacts_only_run = False

        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(18, 12, 18, 10)

        header = QHBoxLayout()
        if ico_path.exists():
            pic = QLabel()
            pic.setPixmap(app_icon.pixmap(36, 36))
            header.addWidget(pic)
        title = QLabel(
            f"{APP_NAME}  <span style='font-size:10.5pt; font-weight:400'>v{__version__}</span>"
        )
        title.setTextFormat(Qt.TextFormat.RichText)
        set_role(title, heading=True)
        header.addWidget(title)
        header.addStretch(1)

        checks = QPushButton("Setup && Drivers")
        checks.clicked.connect(self._checks)
        settings_btn = QPushButton("Settings")
        settings_btn.clicked.connect(self._settings)
        about_btn = QPushButton("About")
        about_btn.clicked.connect(self._about)
        header.addWidget(checks)
        header.addWidget(settings_btn)
        header.addWidget(about_btn)
        root.addLayout(header)

        self.steps = StepBar()
        root.addWidget(self.steps)

        self.stack = QStackedWidget()
        self.connect_page = ConnectPage(settings)
        self.scan_page = ScanPage()
        self.options_page = OptionsPage()
        self.backup_page = BackupPage()
        self.done_page = DonePage()
        self.cleanup_page = CleanupPage()
        for page in (self.connect_page, self.scan_page, self.options_page, self.backup_page, self.done_page,
                     self.cleanup_page):
            self.stack.addWidget(page)
        root.addWidget(self.stack, 1)

        footer = QLabel(
            f"Free &amp; open-source tool by <b>{CREATOR_NAME}</b> &middot; "
            f"<a href='{WEBSITE_URL}'>{WEBSITE_URL.replace('https://', '')}</a> &middot; "
            f"<a href='{REVIEW_URL}'>Leave a Google Review</a>"
        )
        footer.setTextFormat(Qt.TextFormat.RichText)
        footer.setOpenExternalLinks(True)
        footer.setAlignment(Qt.AlignmentFlag.AlignRight)
        set_role(footer, muted=True)
        footer.setStyleSheet("font-size: 9.5pt;")
        root.addWidget(footer)

        self.setCentralWidget(central)

        self.tray = QSystemTrayIcon(app_icon, self)
        self.tray.setToolTip(APP_NAME)
        self.tray.show()
        self._wire()
        self.go(STEP_CONNECT)
        self.ctl.start()
        if not settings.first_run_done:
            settings.first_run_done = True
            self._checks()

    # --- wiring -----------------------------------------------------------------------------

    def _wire(self) -> None:
        c = self.ctl
        c.phonesChanged.connect(self._refresh_connect)
        c.phoneDetails.connect(lambda d: self._refresh_connect())
        self.connect_page.phoneChosen.connect(c.choose_phone)
        self.connect_page.scanRequested.connect(self._scan)
        self.connect_page.resumeRequested.connect(self._resume)
        self.connect_page.contactsOnlyRequested.connect(self._contacts_only)
        c.scanProgress.connect(self.scan_page.on_progress)
        c.scanDone.connect(lambda ok, msg: self.scan_page.on_done(ok, msg, c.job))
        self.scan_page.cancelRequested.connect(c.cancel_scan)
        self.scan_page.backRequested.connect(lambda: self.go(STEP_CONNECT))
        self.scan_page.nextRequested.connect(self._options)
        self.options_page.backRequested.connect(lambda: self.go(STEP_SCAN))
        self.options_page.startRequested.connect(self._start)
        c.progress.connect(self.backup_page.on_progress)
        c.subProgress.connect(self.backup_page.on_sub_progress)
        c.issue.connect(self.backup_page.on_issue)
        c.stage.connect(self.backup_page.on_stage)
        c.paused.connect(lambda r, m: self.backup_page.on_paused(r, m, c.resume))
        c.resumed.connect(self.backup_page.on_resumed)
        c.notice.connect(lambda t: self.backup_page.banner.show_message(t))
        c.contactsDone.connect(self._contacts_done)
        c.finished.connect(self._finished)
        c.passwordRequest.connect(self._ask_password)
        c.workerFailed.connect(self._worker_failed)
        c.jobReady.connect(self._contacts_job_ready)
        self.backup_page.pauseRequested.connect(c.pause)
        self.backup_page.resumeRequested.connect(c.resume)
        self.backup_page.cancelRequested.connect(self._cancel)
        self.done_page.newJobRequested.connect(self._new_job)
        self.done_page.resumeRequested.connect(self._resume)
        self.done_page.cleanupRequested.connect(self._cleanup)
        self.done_page.lookForContactsRequested.connect(c.look_for_contacts_file)
        self.cleanup_page.backRequested.connect(lambda: self.go(STEP_DONE))

    def go(self, step: int) -> None:
        pages = [self.connect_page, self.scan_page, self.options_page, self.backup_page, self.done_page]
        if step < len(pages):
            self.stack.setCurrentWidget(pages[step])
            self.steps.set_step(step)

    # --- step 1 ---------------------------------------------------------------------------------

    def _refresh_connect(self, *_):
        c = self.ctl
        phone = c.phone
        details = c.details if (c.details and phone and c.details.get("key") == phone.key) else None
        unfinished, previous = [], None
        if phone is not None:
            uid = (details or {}).get("info").uid if (details or {}).get("info") else phone.uid
            unfinished = c.unfinished_for(uid)
            previous = None if unfinished else c.previous_complete(uid, self.connect_page.output_root())
        elif not c.phones:
            unfinished = c.all_unfinished()
        self.connect_page.show_phones(c.phones, phone, details, unfinished, previous)

    def _scan(self, output: str, ticket: str, customer: str, existing) -> None:
        self._contacts_only_run = False
        self.scan_page.set_scanning(True)
        self.go(STEP_SCAN)
        self.ctl.scan(output, ticket, customer, existing)

    def _resume(self, folder: str) -> None:
        self._contacts_only_run = False
        try:
            job = self.ctl.open_job(folder)
        except Exception as e:
            QMessageBox.warning(self, APP_NAME, f"That backup can't be opened: {e}")
            return
        self.contacts_summary = job.store.get_meta("contacts")
        self.backup_page.reset(job.meta.get("backend"))
        self.go(STEP_BACKUP)
        self.ctl.start_backup(None)

    def _contacts_only(self, output: str, ticket: str, customer: str) -> None:
        self._contacts_only_run = True
        self.contacts_summary = None
        self.backup_page.reset(self.ctl.preferred_kind())
        self.go(STEP_BACKUP)
        self.ctl.contacts_only(output, ticket, customer)

    def _contacts_job_ready(self) -> None:
        self.ctl.start_backup(None, contacts_only=True)

    # --- steps 2-4 -------------------------------------------------------------------------------

    def _options(self) -> None:
        job = self.ctl.job
        if job is None:
            return
        self.options_page.load(
            job, self.scan_page.types(), self.ctl.kind or "", job.platform,
            ios_estimate=self.ctl.ios_estimate,
        )
        self.go(STEP_OPTIONS)

    def _start(self, options) -> None:
        self._contacts_only_run = False
        self.contacts_summary = None
        self.backup_page.reset(self.ctl.kind)
        self.go(STEP_BACKUP)
        self.ctl.start_backup(options)

    def _cancel(self) -> None:
        if QMessageBox.question(self, APP_NAME, "Stop the backup? It can be resumed later.") == \
                QMessageBox.StandardButton.Yes:
            self.ctl.cancel()

    def _ask_password(self) -> None:
        text, ok = QInputDialog.getText(
            self, "iPhone backup password",
            "This iPhone's backups are password protected.\nType the iPhone backup password "
            "(it is never stored), or leave it empty to skip contacts:", QLineEdit.EchoMode.Password)
        self.ctl.provide_password(text if ok else None)

    def _contacts_done(self, summary: dict) -> None:
        self.contacts_summary = summary
        if self.stack.currentWidget() is self.done_page and self.ctl.job:
            self.done_page.show_job(
                self.ctl.job, self.last_status, summary, contacts_only=self._contacts_only_run
            )

    def _finished(self, status: str) -> None:
        self.last_status = status
        job = self.ctl.job
        if job is None:
            return
        self.done_page.show_job(
            job, status, self.contacts_summary or job.store.get_meta("contacts"),
            contacts_only=self._contacts_only_run,
        )
        self.go(STEP_DONE)
        title = "Backup finished" if status == "complete" else "Backup stopped"
        self.tray.showMessage(APP_NAME, f"{title}: {job.meta.get('customer') or job.meta.get('model') or ''}",
                              QSystemTrayIcon.MessageIcon.Information, 15_000)
        if os.name == "nt":
            import winsound
            winsound.MessageBeep(winsound.MB_ICONASTERISK)
        else:
            QApplication.beep()

    def _worker_failed(self, text: str) -> None:
        log.error("worker failed: %s", text)
        self.backup_page.on_issue(f"Unexpected problem: {text}")

    # --- step 5 / misc -----------------------------------------------------------------------------

    def _new_job(self) -> None:
        self._contacts_only_run = False
        self.connect_page.reset_fields()
        self.contacts_summary = None
        self.go(STEP_CONNECT)
        self._refresh_connect()

    def _cleanup(self) -> None:
        job = self.ctl.job
        self.cleanup_page.show_for(job.platform if job else "android")
        self.stack.setCurrentWidget(self.cleanup_page)

    def _settings(self) -> None:
        old_adb = self.settings.adb_enabled
        dlg = SettingsDialog(self.settings, self)
        if dlg.exec():
            logs.set_level(self.settings.log_level)
            self.ctl.reload_settings(self.settings)
            self.connect_page.apply_settings()
            if self.settings.adb_enabled != old_adb:
                QMessageBox.information(
                    self, APP_NAME,
                    "Settings saved. Turning ADB on or off takes effect when OpenPhoneBackup restarts."
                )

    def _checks(self) -> None:
        ChecksDialog(self.settings, self.ctl.adb, self).exec()

    def _about(self) -> None:
        AboutDialog(self).exec()

    def closeEvent(self, event) -> None:
        if self.ctl.running:
            answer = QMessageBox.question(self, APP_NAME, "A backup is running. Stop it and close? "
                                          "It can be resumed later.")
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self.tray.hide()
        self.ctl.shutdown()
        event.accept()
