"""One backup job: folder, database, scan, selection, transfer, finish.

Qt-free, so the CLI, the tests and the UI's JobController all drive the same code.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from pathlib import Path
from typing import Callable

from .. import logs
from ..backends.base import DeviceBackend, DeviceInfo
from ..resources import local_app_data
from . import selection
from .diskspace import SpaceCheck, check_space, is_fat32
from .naming import sanitize_component
from .rules import Rules
from .scanner import ScanProgress, ScanResult, Scanner
from .store import (
    COPIED, COPYING, JOB_CANCELLED, JOB_COMPLETE, JOB_PAUSED, JOB_RUNNING, JOB_SCANNED, JOB_SCANNING, PENDING,
    GlobalIndex, JobStore,
)
from .transfer import Control, JobCancelled, TransferEngine, TransferEvents, TransferOptions
from .verify import Verifier

log = logging.getLogger(__name__)

INFO_DIR = "_backup-info"


@dataclass
class JobOptions:
    layout: str = "source"           # "source" | "month"
    rename_to_date: bool = False
    jpg_copies: bool = True
    skip_duplicates: bool = True     # locked on in v1
    verify: str = "standard"         # "standard" | "strict"
    mtp_reread: bool = False
    photos: bool = True
    videos: bool = True
    audio: bool = False
    contacts: bool = True

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict | None) -> "JobOptions":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (data or {}).items() if k in names})

    def types(self) -> list[str]:
        return selection.media_types(self.photos, self.videos, self.audio)


def job_folder_name(info: DeviceInfo, ticket: str = "", customer: str = "",
                    when: datetime | None = None) -> str:
    when = when or datetime.now()
    parts = [when.strftime("%Y-%m-%d")]
    if ticket.strip():
        parts.append("Ticket-" + "-".join(ticket.split()))
    if customer.strip():
        parts.append("-".join(customer.split()))
    device = "-".join(f"{info.manufacturer} {info.model}".split()) or "Phone"
    parts.append(device)
    return sanitize_component("_".join(parts))[:120]


def global_index() -> GlobalIndex:
    return GlobalIndex(local_app_data() / "jobs.sqlite")


class Job:
    def __init__(self, folder: Path, rules: Rules, index: GlobalIndex | None = None):
        self.folder = Path(folder)
        self.info_dir = self.folder / INFO_DIR
        self.rules = rules
        self.store = JobStore(self.info_dir / "job.sqlite")
        self.index = index
        logs.attach_job_log(self.info_dir)

    # --- create / open -------------------------------------------------------------------

    @classmethod
    def create(cls, output_root: Path | str, info: DeviceInfo, backend_kind: str, rules: Rules,
               ticket: str = "", customer: str = "", index: GlobalIndex | None = None) -> "Job":
        root = Path(output_root)
        root.mkdir(parents=True, exist_ok=True)
        base = job_folder_name(info, ticket, customer)
        folder = root / base
        n = 2
        while folder.exists():
            folder = root / f"{base} ({n})"
            n += 1
        (folder / INFO_DIR).mkdir(parents=True)
        job = cls(folder, rules, index)
        job.store.init_job(
            device_uid=info.uid, platform=info.platform, manufacturer=info.manufacturer,
            model=info.model, os_version=info.os_version, device_name=info.name,
            backend=backend_kind, ticket=ticket, customer=customer, status=JOB_SCANNING,
        )
        job._index_update()
        log.info("created job %s for %s %s (%s)", folder, info.manufacturer, info.model, backend_kind)
        return job

    @classmethod
    def open(cls, folder: Path | str, rules: Rules, index: GlobalIndex | None = None) -> "Job":
        folder = Path(folder)
        if not (folder / INFO_DIR / "job.sqlite").exists():
            raise FileNotFoundError(f"No OpenPhoneBackup job in {folder}")
        return cls(folder, rules, index)

    def close(self) -> None:
        self._index_update()
        self.store.close()
        logs.detach_job_log()

    def reopen(self) -> None:
        """Reopen the job's SQLite store & log in place after a disconnected backup drive returns."""
        self.store.reopen()
        logs.attach_job_log(self.info_dir)

    @property
    def meta(self) -> dict:
        return self.store.job()

    @property
    def platform(self) -> str:
        return self.meta.get("platform") or "android"

    def options(self) -> JobOptions:
        return JobOptions.from_dict(self.store.options())

    def set_options(self, options: JobOptions) -> None:
        self.store.set_options(options.to_dict())

    def _index_update(self) -> None:
        if self.index is None:
            return
        m = self.store.job()
        counts = self.store.count_by_status()
        total = sum(v for k, v in counts.items() if k != "excluded")
        done = sum(counts.get(k, 0) for k in ("verified", "skipped_duplicate", "failed", "vanished"))
        self.index.upsert(self.folder, device_uid=m.get("device_uid"), model=m.get("model"),
                          customer=m.get("customer"), ticket=m.get("ticket"),
                          status=m.get("status"), total=total, done=done)

    # --- scan -----------------------------------------------------------------------------

    def scan(self, backend: DeviceBackend, progress: Callable[[ScanProgress], None] | None = None,
             cancel=None) -> ScanResult:
        self.store.update_job(status=JOB_SCANNING, backend=backend.kind)
        result = Scanner(backend, self.store, self.rules, self.platform, progress, cancel).run()
        self.store.update_job(status=JOB_SCANNED)
        self._index_update()
        return result

    def tree(self, options: JobOptions | None = None) -> list[selection.TreeNode]:
        return selection.build_tree(self.store, (options or self.options()).types())

    def totals(self, options: JobOptions | None = None) -> dict[str, int]:
        heic = sorted(self.rules.types.get("heic", ()))
        return selection.selection_totals(self.store, (options or self.options()).types(), heic)

    def space_check(self, options: JobOptions | None = None) -> SpaceCheck:
        opts = options or self.options()
        t = self.totals(opts)
        return check_space(self.folder, t["bytes"], t["heic_bytes"], opts.jpg_copies, t["big_files"])

    # --- transfer -------------------------------------------------------------------------

    def start(self, options: JobOptions) -> None:
        """Freeze the selection into statuses (call before the first transfer)."""
        self.set_options(options)
        selection.apply_selection(self.store, options.types())
        self.store.update_job(status=JOB_RUNNING)
        self._index_update()

    def transfer(self, backend: DeviceBackend, control: Control, events: TransferEvents | None = None,
                 exiftool=None, reconnect=None, verifier: Verifier | None = None,
                 stall_seconds: float | None = None) -> None:
        """Copy all pending files. Raises JobPaused / JobCancelled like the engine."""
        opts = self.options()
        topt = TransferOptions(layout=opts.layout, rename_to_date=opts.rename_to_date,
                               verify=opts.verify, mtp_reread=opts.mtp_reread,
                               fat32=is_fat32(self.folder))
        if stall_seconds is not None:
            topt.stall_seconds = stall_seconds
        owned_verifier = verifier is None
        verifier = verifier or Verifier(self.store, self.folder,
                                        on_issue=(events.issue if events else None))
        engine = TransferEngine(self.store, self.folder, self.rules, backend, topt, verifier,
                                control, events, exiftool, reconnect)
        self.store.update_job(status=JOB_RUNNING, backend=backend.kind)
        try:
            engine.run()
        except BaseException as e:
            try:
                self.store.update_job(status=JOB_CANCELLED if isinstance(e, JobCancelled) else JOB_PAUSED)
                self._index_update()
            except sqlite3.Error as db_err:   # backup drive gone: nothing to record now
                log.warning("can't record job pause: %s", db_err)
            raise
        finally:
            try:
                verifier.join()
            finally:
                if owned_verifier:
                    verifier.stop()
        self._index_update()

    def unfinished_counts(self) -> dict[str, int]:
        c = self.store.count_by_status()
        return {"pending": c.get(PENDING, 0) + c.get(COPYING, 0), "copied": c.get(COPIED, 0)}

    def is_finished(self) -> bool:
        u = self.unfinished_counts()
        return u["pending"] == 0 and u["copied"] == 0

    def mark_complete(self) -> None:
        self.store.update_job(status=JOB_COMPLETE)
        self._index_update()

    def progress_summary(self) -> dict[str, int]:
        c = self.store.count_by_status()
        total = sum(v for k, v in c.items() if k != "excluded")
        done = sum(c.get(k, 0) for k in ("verified", "skipped_duplicate", "failed", "vanished"))
        return {"total": total, "done": done, **c}

    def export_summary(self) -> str:
        return json.dumps(self.progress_summary(), indent=2)
