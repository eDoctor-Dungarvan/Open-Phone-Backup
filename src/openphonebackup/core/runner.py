"""Drive a whole job: contacts, transfer, JPG copies, report, with pause/resume.

Qt-free: the CLI uses it directly, the UI's JobController runs it in a QThread and turns
the RunnerEvents callbacks into signals.

Pauses (plan section 10):
  device gone / locked / unauthorised / stalled -> wait for the same phone, reopen, go on
  disk full                                     -> wait for free space or "Continue"
  drive removed                                 -> wait for the job folder, reopen the DB
  operator pause                                -> wait until resumed
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from .. import messages
from ..backends.base import BackendError, DeviceBackend, DeviceGone
from .convert import Converter
from .diskspace import LOW_SPACE, free_bytes
from .job import Job
from .report import write_all
from .store import JOB_CANCELLED
from .transfer import (
    PAUSE_DEVICE_GONE, PAUSE_DISK_FULL, PAUSE_DRIVE_REMOVED, PAUSE_OPERATOR, STAGING, Control,
    JobCancelled, JobPaused, TransferEvents,
)

log = logging.getLogger(__name__)

RETRY_SECONDS = 2.0


class RunnerEvents(TransferEvents):
    def stage(self, name: str) -> None: ...                    # contacts / copying / jpg / report / done
    def paused(self, reason: str, message: str) -> None: ...
    def resumed(self) -> None: ...
    def contacts_done(self, summary: dict) -> None: ...
    def passcode_needed(self) -> None: ...
    def finished(self, status: str) -> None: ...
    def sub_progress(self, label: str, done: int, total: int) -> None: ...


@dataclass
class RunControl(Control):
    resume: threading.Event = field(default_factory=threading.Event)   # "Continue" after disk full


class BackupRunner:
    def __init__(self, job: Job, opener: Callable[[], DeviceBackend], events: RunnerEvents | None = None,
                 control: RunControl | None = None, exiftool=None, contacts: Callable[[DeviceBackend], dict] | None = None,
                 contacts_first: bool = True, make_jpgs: bool | None = None, workers: int | None = None,
                 shop_name: str = ""):
        self.job = job
        self.opener = opener
        self.events = events or RunnerEvents()
        self.control = control or RunControl()
        self.exiftool = exiftool
        self.contacts_fn = contacts
        self.contacts_first = contacts_first
        self.make_jpgs = job.options().jpg_copies if make_jpgs is None else make_jpgs
        self.workers = workers
        self.shop_name = shop_name
        self.backend: DeviceBackend | None = None
        self.converter: Converter | None = None
        self.contacts_summary: dict | None = job.store.get_meta("contacts")

    def _on_jpg_done(self, fid: int, ok: bool) -> None:
        if self.converter:
            done, total = self.converter.progress_counts()
            if total:
                self.events.sub_progress(f"Making JPG copies of HEIC photos ({done:,} of {total:,})...", done, total)

    # --- main -----------------------------------------------------------------------------

    def run(self) -> str:
        status = "complete"
        events = _Forward(self)
        try:
            if self.make_jpgs:
                self.converter = Converter(self.job.store, self.job.folder, self.job.rules.types["heic"],
                                           self.workers, on_done=self._on_jpg_done)
                self.converter.submit_missing()
            self.backend = self._open_with_wait()
            if self.contacts_fn and self.contacts_first:
                self._contacts()
            self.events.stage("copying")
            while True:
                try:
                    self.job.transfer(self.backend, self.control, events, exiftool=self.exiftool,
                                      reconnect=self._reopen)
                    break
                except JobPaused as p:
                    self._handle_pause(p)
            if self.contacts_fn and not self.contacts_first:
                self._contacts()
            if self.converter:
                self.events.stage("jpg")
                self.converter.submit_missing()
                done, total = self.converter.progress_counts()
                if total:
                    self.events.sub_progress(f"Making JPG copies of HEIC photos ({done:,} of {total:,})...", done, total)
                self.converter.wait()
                self.events.sub_progress("", 0, 0)
            if self.job.is_finished():
                self.job.mark_complete()
        except JobCancelled:
            status = "cancelled"
            try:
                self.job.store.update_job(status=JOB_CANCELLED)
            except sqlite3.Error as e:
                log.warning("can't record job cancel: %s", e)
        finally:
            if self.converter:
                self.converter.shutdown(wait=status == "complete")
            if self.backend is not None:
                try:
                    self.backend.close()
                except Exception:
                    pass
            self.events.stage("report")
            try:
                write_all(self.job.store, self.job.folder, contacts=self.contacts_summary,
                          shop_name=self.shop_name)
            except Exception:
                log.exception("report failed")
            try:
                (self.job.folder / STAGING).rmdir()     # only if empty
            except OSError:
                pass
        self.events.stage("done")
        self.events.finished(status)
        return status

    # --- contacts ---------------------------------------------------------------------------

    def _contacts(self) -> None:
        if self.contacts_summary and self.contacts_summary.get("ok"):
            return     # already exported in an earlier run of this job
        from ..contacts.sources.ios_backup import ContactsCancelled

        self.events.stage("contacts")
        while True:
            if self.control.cancel.is_set():
                raise JobCancelled()
            try:
                summary = self.contacts_fn(self.backend)
                break
            except ContactsCancelled as e:
                raise JobCancelled() from e
            except DeviceGone:
                # Disconnect during contacts export: pause and retry after reconnect (plan 12A.5).
                self._handle_pause(JobPaused(PAUSE_DEVICE_GONE, messages.DISCONNECTED))
                continue
            except BackendError as e:
                log.warning("contacts interrupted: %s", e)
                summary = {"ok": False, "reason": "The phone disconnected during the contacts export."}
                break
            except Exception as e:
                log.exception("contacts failed")
                summary = {"ok": False, "reason": f"Contacts could not be exported ({type(e).__name__})."}
                break
        self.events.sub_progress("", 0, 0)
        self.contacts_summary = summary
        try:
            self.job.store.set_meta("contacts", summary)
            self.job.store.commit()
        except sqlite3.Error as e:
            log.warning("can't save contacts summary: %s", e)
        self.events.contacts_done(summary)

    # --- pauses -----------------------------------------------------------------------------

    def _handle_pause(self, p: JobPaused) -> None:
        log.info("job paused: %s (%s)", p.reason, p.message)
        self.events.paused(p.reason, p.message)
        if p.reason == PAUSE_OPERATOR:
            while self.control.pause.is_set():
                if self.control.cancel.wait(0.3):
                    raise JobCancelled()
        elif p.reason == PAUSE_DISK_FULL:
            self.control.resume.clear()
            while True:
                if self.control.cancel.wait(RETRY_SECONDS):
                    raise JobCancelled()
                try:
                    if self.control.resume.is_set() or free_bytes(self.job.folder) > LOW_SPACE * 2:
                        break
                except OSError:
                    pass
        elif p.reason == PAUSE_DRIVE_REMOVED:
            while not self.job.folder.exists():
                if self.control.cancel.wait(RETRY_SECONDS):
                    raise JobCancelled()
            self._reopen_job()
        else:   # the phone: gone, locked, not authorised, stalled
            if self.backend is not None:
                try:
                    self.backend.close()
                except Exception:
                    pass
            self.backend = self._open_with_wait()
        self.events.resumed()

    def _open_with_wait(self) -> DeviceBackend:
        while True:
            if self.control.cancel.is_set():
                raise JobCancelled()
            try:
                return self.opener()
            except BackendError as e:
                log.debug("phone not ready yet: %s", e)
            except Exception as e:
                log.debug("open failed: %s", e)
            if self.control.cancel.wait(RETRY_SECONDS):
                raise JobCancelled()

    def _reopen(self) -> DeviceBackend:
        """Used by the engine after repeated stalls."""
        time.sleep(1)
        return self._open_with_wait()

    def _reopen_job(self) -> None:
        # Reopen in place so JobController.job and DonePage keep pointing to a live SQLite store.
        self.job.reopen()
        if self.converter:
            self.converter.store = self.job.store


class _Forward(TransferEvents):
    """Engine events -> runner events, plus HEIC files to the converter."""

    def __init__(self, runner: BackupRunner):
        self.r = runner

    def progress(self, p) -> None:
        self.r.events.progress(p)

    def issue(self, text: str) -> None:
        self.r.events.issue(text)

    def file_copied(self, fid: int, dest_path: str) -> None:
        if self.r.converter:
            self.r.converter.submit(fid)
        self.r.events.file_copied(fid, dest_path)

    def sub_progress(self, label: str, done: int, total: int) -> None:
        self.r.events.sub_progress(label, done, total)


def pause_message(reason: str) -> str:
    return {
        PAUSE_DISK_FULL: messages.DISK_FULL.format(gb=1),
        PAUSE_DRIVE_REMOVED: messages.DRIVE_REMOVED,
    }.get(reason, messages.DISCONNECTED)
