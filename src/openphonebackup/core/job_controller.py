"""Qt side of the job: worker QThreads and signals (plan sections 4.1 and 4.4).

The UI thread never does device or disk I/O. Each stage runs in its own QThread:
DeviceWatcher polling, phone details, scan, and the backup (BackupRunner). Results come
back as Qt signals.
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QThread, Signal

from .. import messages
from ..backends.base import BackendError, DeviceGone
from ..platform.adb_server import AdbServer
from ..platform.exiftool import ExifTool
from ..resources import exiftool_exe
from .devices import DeviceWatcher, PhoneState, open_backend
from .job import Job, JobOptions, global_index
from .rules import Rules, load_rules
from .runner import BackupRunner, RunControl, RunnerEvents
from .scanner import ScanCancelled
from .store import JOB_COMPLETE, UNFINISHED_JOB_STATES

log = logging.getLogger(__name__)

POLL_SECONDS = 2.0
POLL_SECONDS_BUSY = 5.0


class Worker(QThread):
    """Runs one callable in its own QThread."""

    failed = Signal(str)

    def __init__(self, fn: Callable[[], None], name: str, parent: QObject | None = None):
        super().__init__(parent)
        self.fn = fn
        self.setObjectName(name)

    def run(self) -> None:
        threading.current_thread().name = self.objectName()
        try:
            self.fn()
        except Exception as e:
            log.exception("worker %s failed", self.objectName())
            self.failed.emit(f"{type(e).__name__}: {e}")


class WatcherThread(QThread):
    phones = Signal(list)

    def __init__(self, adb: AdbServer | None, parent: QObject | None = None):
        super().__init__(parent)
        self.adb = adb
        self._stop = threading.Event()
        self.busy = False
        self.setObjectName("device-watcher")

    def run(self) -> None:
        threading.current_thread().name = self.objectName()
        watcher = DeviceWatcher(self.adb, use_adb=self.adb is not None)
        last = None
        while not self._stop.is_set():
            # Never open WPD sessions while a scan or transfer owns the phone (can stall MTP/PTP).
            if self.busy:
                self._stop.wait(POLL_SECONDS_BUSY)
                continue
            try:
                phones = watcher.poll()
            except Exception:
                log.exception("device poll failed")
                phones = []
            sig = [(p.key, p.status, tuple(p.connections), tuple(p.hints)) for p in phones]
            if sig != last:
                last = sig
                self.phones.emit(phones)
            self._stop.wait(POLL_SECONDS)

    def stop(self) -> None:
        self._stop.set()
        self.wait(10_000)


class _UiEvents(RunnerEvents):
    def __init__(self, ctl: "JobController"):
        self.ctl = ctl

    def progress(self, p) -> None:
        self.ctl.progress.emit(p)

    def issue(self, text: str) -> None:
        self.ctl.issue.emit(text)

    def stage(self, name: str) -> None:
        self.ctl.stage.emit(name)

    def paused(self, reason: str, message: str) -> None:
        self.ctl.paused.emit(reason, message)

    def resumed(self) -> None:
        self.ctl.resumed.emit()

    def contacts_done(self, summary: dict) -> None:
        self.ctl.contactsDone.emit(summary)

    def passcode_needed(self) -> None:
        self.ctl.notice.emit(messages.CONTACTS_IPHONE_PASSCODE)

    def finished(self, status: str) -> None:
        self.ctl.finished.emit(status)

    def sub_progress(self, label: str, done: int, total: int) -> None:
        self.ctl.subProgress.emit(label, done, total)


class JobController(QObject):
    phonesChanged = Signal(list)
    phoneDetails = Signal(object)          # {"info": DeviceInfo, "storages": [...], "kind": str} or {"error"}
    notice = Signal(str)
    scanProgress = Signal(object)
    scanDone = Signal(bool, str)           # ok, message
    progress = Signal(object)
    subProgress = Signal(str, int, int)    # label, done, total (for contacts / JPG / pre-hash)
    issue = Signal(str)
    paused = Signal(str, str)
    resumed = Signal()
    stage = Signal(str)
    contactsDone = Signal(dict)
    finished = Signal(str)
    passwordRequest = Signal()
    workerFailed = Signal(str)
    jobReady = Signal()

    def __init__(self, use_adb: bool = True, rules_path: str | None = None, small_image_kb: int | None = None,
                 exiftool_path: str | None = None, shop_name: str = "", parent: QObject | None = None):
        super().__init__(parent)
        self.adb = AdbServer() if use_adb else None
        self.exiftool_path = exiftool_path or str(exiftool_exe())
        self.rules_path = rules_path or ""
        self.small_image_kb = small_image_kb
        self.shop_name = shop_name
        self.rules: Rules = self._load_rules()
        self.index = global_index()
        self.phones: list[PhoneState] = []
        self.phone: PhoneState | None = None
        self.details: dict | None = None
        self.ios_estimate: dict | None = None
        self._last_details_fail = 0.0
        self.job: Job | None = None
        self.kind: str | None = None
        self.control: RunControl | None = None
        self.scan_cancel = threading.Event()
        self._workers: set[Worker] = set()
        self._password: str | None = None
        self._password_ready = threading.Event()
        self.running = False
        self.watcher = WatcherThread(self.adb, self)
        self.watcher.phones.connect(self._on_phones)

    def _load_rules(self) -> Rules:
        try:
            rules = load_rules(self.rules_path or None)
        except Exception as e:
            log.warning("custom rules file %r failed (%s); falling back to bundled default", self.rules_path, e)
            rules = load_rules(None)
        if self.small_image_kb is not None:
            rules.small_image_bytes = int(self.small_image_kb) * 1024
        return rules

    def reload_settings(self, settings) -> None:
        """Apply updated Settings immediately when idle (no restart needed for most options)."""
        self.rules_path = settings.rules_path or ""
        self.small_image_kb = settings.small_image_kb
        self.exiftool_path = settings.effective_exiftool_path()
        self.shop_name = settings.shop_name
        if not self.running:
            self.rules = self._load_rules()
            if self.adb:
                self.adb.refresh_exe()

    def start(self) -> None:
        self.watcher.start()

    def shutdown(self) -> None:
        if self.control:
            self.control.cancel.set()
        self.scan_cancel.set()
        self._password = None
        self._password_ready.set()
        self.watcher.stop()
        for w in list(self._workers):
            w.wait(15_000)
        if self.job:
            try:
                self.job.close()
            except Exception:
                pass
        if self.adb:
            self.adb.shutdown()

    def _spawn(self, fn: Callable[[], None], name: str) -> Worker:
        w = Worker(fn, name, self)
        w.failed.connect(self.workerFailed)
        w.finished.connect(lambda w=w: self._workers.discard(w))
        self._workers.add(w)
        w.start()
        return w

    # --- phones ---------------------------------------------------------------------------------

    def _on_phones(self, phones: list) -> None:
        self.phones = phones
        if self.phone is not None:
            same = [p for p in phones if p.key == self.phone.key]
            self.phone = same[0] if same else (phones[0] if len(phones) == 1 else None)
        elif len(phones) == 1:
            self.phone = phones[0]
        if self.phone is None:
            self.details = None
            self.ios_estimate = None
        self.phonesChanged.emit(phones)
        kind = self.preferred_kind()
        if self.phone and kind and not self.running:
            need = (
                self.details is None
                or self.details.get("key") != self.phone.key
                or (not self.details.get("loading") and self.details.get("kind") != kind)
                or (self.details.get("error") and (time.monotonic() - self._last_details_fail) >= 5.0)
            )
            if need:
                self.load_details()

    def choose_phone(self, phone: PhoneState) -> None:
        self.phone = phone
        self.details = None
        self.ios_estimate = None
        self.load_details()

    def preferred_kind(self) -> str | None:
        usable = self.phone.usable_backends() if self.phone else []
        return usable[0] if usable else None

    def load_details(self) -> None:
        phone, kind = self.phone, self.preferred_kind()
        if phone is None or kind is None:
            return
        self.details = {"key": phone.key, "kind": kind, "loading": True}

        def work() -> None:
            try:
                be = open_backend(phone, kind, self.adb)
                try:
                    info = be.info()
                    storages = be.storages()
                finally:
                    be.close()
                if phone.platform == "ios" and phone.udid:
                    try:
                        from ..contacts.sources.ios_backup import estimate
                        self.ios_estimate = estimate(phone.udid)
                    except Exception:
                        self.ios_estimate = None
                self.details = {"key": phone.key, "info": info, "storages": storages, "kind": kind}
            except Exception as e:
                log.info("phone details failed: %s", e)
                self._last_details_fail = time.monotonic()
                self.details = {"key": phone.key, "error": str(e), "kind": kind}
            self.phoneDetails.emit(self.details)

        self._spawn(work, "phone-details")

    # --- jobs -------------------------------------------------------------------------------------

    def unfinished_for(self, uid: str) -> list[dict]:
        return [j for j in self.index.for_device(uid) if j["status"] in UNFINISHED_JOB_STATES]

    def previous_complete(self, uid: str, output_root: str) -> dict | None:
        for j in self.index.for_device(uid):
            if j["status"] == JOB_COMPLETE and Path(j["job_folder"]).parent == Path(output_root):
                return j
        return None

    def all_unfinished(self) -> list[dict]:
        return self.index.unfinished()

    def _opener(self, uid: str, platform: str, kind: str):
        watcher = DeviceWatcher(self.adb, use_adb=self.adb is not None)

        def opener():
            phones = [p for p in watcher.poll() if p.platform == platform]
            match = [p for p in phones if uid in (p.uid, p.key, p.adb_serial, p.udid, p.wpd_serial)]
            if not match and len(phones) == 1 and not phones[0].uid:
                match = phones
            if not match:
                raise DeviceGone("phone not connected")
            usable = match[0].usable_backends()
            if not usable:
                raise DeviceGone(match[0].message)
            k = kind if kind in usable else usable[0]
            if k != kind:
                self.issue.emit(f"Continuing over {k.upper()} instead of {kind.upper()}.")
            return open_backend(match[0], k, self.adb)
        return opener

    def scan(self, output_root: str, ticket: str, customer: str, existing_folder: str | None = None) -> None:
        """Open the phone, create (or reopen) the job and scan, all in a worker."""
        phone, kind = self.phone, self.preferred_kind()
        if phone is None or kind is None:
            self.scanDone.emit(False, messages.plain(self.phone.message if self.phone else messages.NO_PHONE))
            return
        self.scan_cancel.clear()
        self.watcher.busy = True

        def work() -> None:
            try:
                try:
                    be = open_backend(phone, kind, self.adb)
                except BackendError as e:
                    self.scanDone.emit(False, messages.plain(str(e) or messages.DISCONNECTED))
                    return
                try:
                    info = be.info()
                    if self.job:
                        self.job.close()
                    if existing_folder:
                        self.job = Job.open(existing_folder, self.rules, self.index)
                    else:
                        self.job = Job.create(output_root, info, be.kind, self.rules, ticket, customer, self.index)
                    self.kind = be.kind
                    self.job.scan(be, self.scanProgress.emit, self.scan_cancel)
                    self.scanDone.emit(True, "")
                except ScanCancelled:
                    self.scanDone.emit(False, "Scan cancelled.")
                except BackendError as e:
                    log.warning("scan interrupted: %s", e)
                    self.scanDone.emit(False, messages.plain(messages.DISCONNECTED))
                finally:
                    be.close()
            finally:
                self.watcher.busy = False

        self._spawn(work, "scan")

    def cancel_scan(self) -> None:
        self.scan_cancel.set()

    def contacts_only(self, output_root: str, ticket: str, customer: str) -> None:
        """Connect page "Contacts only": a job folder with just Contacts/ and the report."""
        phone, kind = self.phone, self.preferred_kind()
        if phone is None or kind is None:
            return
        self.watcher.busy = True

        def work() -> None:
            try:
                be = open_backend(phone, kind, self.adb)
                try:
                    info = be.info()
                finally:
                    be.close()
            except BackendError as e:
                self.watcher.busy = False
                self.issue.emit(messages.plain(str(e) or messages.DISCONNECTED))
                self.finished.emit("cancelled")
                return
            if self.job:
                self.job.close()
            self.job = Job.create(output_root, info, kind, self.rules, ticket, customer, self.index)
            self.kind = kind
            self.jobReady.emit()

        self._spawn(work, "contacts-only-setup")

    def open_job(self, folder: str) -> Job:
        if self.job and Path(self.job.folder) == Path(folder):
            return self.job
        if self.job:
            self.job.close()
        self.job = Job.open(folder, self.rules, self.index)
        return self.job

    def start_backup(self, options: JobOptions | None = None, contacts_only: bool = False) -> None:
        job = self.job
        if job is None:
            return
        if options is not None:
            job.start(options)
        meta = job.meta
        opts = job.options()
        self.control = RunControl()
        self.running = True
        self.watcher.busy = True
        uid, platform, kind = meta["device_uid"], meta["platform"], meta.get("backend") or "adb"
        opener = self._opener(uid, platform, kind)
        title = f"Phone book - {meta.get('customer') or meta.get('model') or ''}".strip(" -")
        contacts = self._contacts_fn(job, platform, uid, title) if (opts.contacts or contacts_only) else None
        control = self.control

        def work() -> None:
            try:
                if contacts_only:
                    self._contacts_only(job, opener, contacts)
                    return
                try:
                    et = ExifTool(self.exiftool_path)
                    et.start()
                except Exception as e:   # dates then come from file names / phone times
                    log.warning("ExifTool unavailable: %s", e)
                    self.issue.emit(messages.CHECK_EXIFTOOL_FAIL)
                    et = None
                try:
                    BackupRunner(job, opener, _UiEvents(self), control, exiftool=et,
                                 contacts=contacts, contacts_first=True,
                                 shop_name=self.shop_name).run()
                finally:
                    if et is not None:
                        et.close()
            finally:
                self.running = False
                self.watcher.busy = False

        self._spawn(work, "backup")

    def _contacts_only(self, job: Job, opener, contacts) -> None:
        from ..contacts.sources.ios_backup import ContactsCancelled
        from .report import write_all

        ev = _UiEvents(self)
        ev.stage("contacts")
        be = None
        while be is None and not self.control.cancel.is_set():
            try:
                be = opener()
            except Exception:
                time.sleep(2)
        if be is None:
            ev.finished("cancelled")
            return
        try:
            summary = contacts(be)
        except ContactsCancelled:
            ev.finished("cancelled")
            return
        finally:
            be.close()
        job.store.set_meta("contacts", summary)
        ev.contacts_done(summary)
        job.mark_complete()
        write_all(job.store, job.folder, contacts=summary, shop_name=self.shop_name)
        ev.stage("done")
        ev.finished("complete")

    def _contacts_fn(self, job: Job, platform: str, udid: str, title: str):
        from ..contacts.export import export_android_adb, export_ios, export_vcf_pickup

        def run(backend):
            if platform == "ios":
                from ..contacts.sources.ios_backup import backup_will_encrypt

                password = None
                if backup_will_encrypt(udid):
                    password = self._ask_password()
                    if not password:
                        return {"ok": False, "reason": messages.plain(messages.CONTACTS_ENCRYPTED_NO_PASSWORD)}
                self.notice.emit(messages.CONTACTS_IPHONE_PASSCODE)
                try:
                    return export_ios(
                        udid, job.folder, title, password,
                        progress=lambda pct: self.subProgress.emit(
                            f"Reading iPhone contacts backup ({pct:.0f}%)...", int(pct), 100),
                        cancel=self.control.cancel,
                    )
                finally:
                    password = None
            if backend.kind == "adb":
                return export_android_adb(backend, job.folder, title)
            return export_vcf_pickup(backend, job.folder, title)
        return run

    def look_for_contacts_file(self) -> None:
        """Android without USB debugging: the operator exported a .vcf on the phone."""
        if self.job is None:
            return
        job = self.job
        meta = job.meta
        opener = self._opener(meta["device_uid"], meta["platform"], meta.get("backend") or "mtp")

        def work() -> None:
            from ..contacts.export import export_vcf_pickup
            from .report import write_all

            try:
                be = opener()
            except Exception:
                self.contactsDone.emit({"ok": False, "reason": messages.plain(messages.DISCONNECTED)})
                return
            try:
                summary = export_vcf_pickup(be, job.folder, f"Phone book - {meta.get('customer') or ''}")
            finally:
                be.close()
            job.store.set_meta("contacts", summary)
            write_all(job.store, job.folder, contacts=summary, shop_name=self.shop_name)
            self.contactsDone.emit(summary)

        self._spawn(work, "contacts-pickup")

    def _ask_password(self) -> str | None:
        """Called from a worker: ask the UI thread (masked field), wait for the answer."""
        self._password = None
        self._password_ready.clear()
        self.passwordRequest.emit()
        self._password_ready.wait(600)
        pw, self._password = self._password, None
        return pw

    def provide_password(self, password: str | None) -> None:
        self._password = password or None
        self._password_ready.set()

    def pause(self) -> None:
        if self.control:
            self.control.pause.set()

    def resume(self) -> None:
        if self.control:
            self.control.pause.clear()
            self.control.resume.set()

    def cancel(self) -> None:
        if self.control:
            self.control.cancel.set()
        self._password = None
        self._password_ready.set()
