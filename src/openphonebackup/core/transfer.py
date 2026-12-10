"""Transfer engine (plan section 9).

Per file:
 1. Stream from the phone into a staging file in _backup-info/incoming, hashing SHA-256
    on the fly (and MD5 for strict checks).
 2. Flush + fsync, check bytes == phone size.
 3. Duplicate check (same size + SHA-256 already copied in this job).
 4. Best date taken (ExifTool on the staged copy, then file name, then phone mtime).
 5. Build the destination name (layout, rename, sanitise, fit length, " (2)" on clashes)
    and os.replace() the staged file into place.
 6. Set Created/Modified times, record 'copied' (batched commits).
 7. Strict: compare with the phone's own hash (ADB) or a re-read (MTP, optional).
 8. Hand the file to the background Verifier.

Device problems raise JobPaused; the controller waits for the phone (or drive) to come
back and calls run() again. Every state needed to continue is in the job database.
"""

from __future__ import annotations

import collections
import errno
import logging
import os
import sqlite3
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .. import messages
from ..backends.base import (
    DeviceBackend, DeviceGone, DeviceLocked, EntryReadError, EntryVanished, NotAuthorized,
    ReadStalled, RemoteEntry, STALL_SECONDS,
)
from ..platform.win_filetime import set_times
from .dates import TakenDate, best_date
from .dedupe import HashingSink, NullHashingSink, hash_file
from .diskspace import FAT32_MAX_FILE, LOW_SPACE, free_bytes
from .naming import (
    build_dir, build_name, fit_path, long_path, numbered, sanitize_relpath, to_local_path,
)
from .power import keep_awake
from .rules import Rules
from .store import (
    COPIED, COPYING, FAILED, PENDING, SKIPPED_DUPLICATE, VANISHED, VERIFIED, JobStore,
)
from .verify import Verifier

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 4
STAGING = "_backup-info/incoming"
FREE_SPACE_CHECK_BYTES = 256 * 1024 * 1024
PROGRESS_EVERY = 0.2
SPEED_WINDOW = 30.0

PAUSE_DEVICE_GONE = "device_gone"
PAUSE_LOCKED = "locked"
PAUSE_NOT_AUTHORIZED = "not_authorized"
PAUSE_STALLED = "stalled"
PAUSE_DISK_FULL = "disk_full"
PAUSE_DRIVE_REMOVED = "drive_removed"
PAUSE_OPERATOR = "operator"

_DRIVE_GONE_WINERRORS = {3, 21, 53, 55, 59, 64, 67, 433, 1167, 1231}
_DISK_FULL_WINERRORS = {39, 112}
_SHARING_WINERRORS = {5, 32, 33}


class JobPaused(Exception):
    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason
        self.message = message


class JobCancelled(Exception):
    pass


class TargetWriteError(Exception):
    """Writing to the PC failed. Kept apart from OSError so backends can't mistake it
    for a USB/socket error."""

    def __init__(self, err: OSError):
        super().__init__(str(err))
        self.err = err


@dataclass
class TransferOptions:
    layout: str = "source"           # "source" | "month"
    rename_to_date: bool = False
    verify: str = "standard"         # "standard" | "strict"
    mtp_reread: bool = False         # strict over MTP: re-read from the phone and compare
    fat32: bool = False
    stall_seconds: float = STALL_SECONDS
    retry_backoff: tuple[float, ...] = (2.0, 5.0, 10.0)
    rename_retry: tuple[int, float] = (5, 1.0)      # attempts, seconds between


@dataclass
class TransferProgress:
    total_files: int = 0
    total_bytes: int = 0
    done_files: int = 0
    done_bytes: int = 0
    copied: int = 0
    verified: int = 0
    duplicates: int = 0
    failed: int = 0
    current_name: str = ""
    current_done: int = 0
    current_size: int = 0
    speed_bps: float = 0.0
    eta_seconds: float | None = None
    stalled: bool = False


class TransferEvents:
    """Callbacks from the engine thread. The Qt controller turns them into signals."""

    def progress(self, p: TransferProgress) -> None: ...
    def issue(self, text: str) -> None: ...
    def file_copied(self, fid: int, dest_path: str) -> None: ...
    def sub_progress(self, label: str, done: int, total: int) -> None: ...


@dataclass
class Control:
    pause: threading.Event = field(default_factory=threading.Event)
    cancel: threading.Event = field(default_factory=threading.Event)

    def stop_requested(self) -> bool:
        return self.pause.is_set() or self.cancel.is_set()


class _Sink:
    def __init__(self, inner: HashingSink):
        self.inner = inner

    def write(self, data: bytes) -> int:
        try:
            n = self.inner.write(data)
        except OSError as e:
            raise TargetWriteError(e) from e
        return n


def entry_from_row(row) -> RemoteEntry:
    mtime = row["remote_mtime"]
    return RemoteEntry(
        storage_id=row["storage"], path=row["remote_path"], size=row["size"],
        mtime=datetime.fromtimestamp(mtime, tz=timezone.utc) if mtime is not None else None,
        handle=row["handle"], hidden_flag=bool(row["hidden_flag"]),
    )


def render_base(remote_path: str) -> str | None:
    """IMG_1234 for PhotoData/Mutations/DCIM/100APPLE/IMG_1234/Adjustments/FullSizeRender.heic."""
    parts = remote_path.split("/")
    return parts[-3] if len(parts) >= 4 and parts[-2].lower() == "adjustments" else None


class TransferEngine:
    def __init__(self, store: JobStore, job_root: Path, rules: Rules, backend: DeviceBackend,
                 options: TransferOptions, verifier: Verifier, control: Control,
                 events: TransferEvents | None = None, exiftool=None,
                 reconnect: Callable[[], DeviceBackend] | None = None):
        self.store = store
        self.job_root = Path(job_root)
        self.rules = rules
        self.backend = backend
        self.opt = options
        self.verifier = verifier
        self.control = control
        self.events = events or TransferEvents()
        self.exiftool = exiftool
        self.reconnect = reconnect
        self.staging = self.job_root / STAGING
        self.platform = (store.job().get("platform") or "android")

        self._p = TransferProgress()
        self._speed: collections.deque[tuple[float, int]] = collections.deque()
        self._last_emit = 0.0
        self._bytes_since_space_check = FREE_SPACE_CHECK_BYTES   # check before the first file
        # Watchdog state
        self._read_lock = threading.Lock()
        self._read_active = False
        self._read_last = 0.0
        self._read_cancel = threading.Event()
        self._stalled = False
        self._stop_watchdog = threading.Event()

    # ================================================================== public =====

    def run(self) -> None:
        """Copy every pending file. Returns when nothing is left; raises JobPaused or
        JobCancelled otherwise."""
        self._prepare()
        watchdog = threading.Thread(target=self._watchdog, name="stall-watchdog", daemon=True)
        watchdog.start()
        try:
            with keep_awake():
                self._loop()
        finally:
            self._stop_watchdog.set()
            self.store.commit()
            self._emit(force=True)

    # ================================================================== setup ======

    def _prepare(self) -> None:
        self.staging.mkdir(parents=True, exist_ok=True)
        for leftover in self.staging.iterdir():  # orphan .part files from a crash/pause
            try:
                leftover.unlink()
            except OSError:
                log.warning("can't delete leftover %s", leftover)
        self.store.execute("UPDATE file SET status = ? WHERE status = ?", (PENDING, COPYING))
        self.store.commit()
        self.verifier.start()
        self.verifier.submit_unverified()
        self._reload_counters()

    def _reload_counters(self) -> None:
        rows = self.store.query(
            "SELECT status, COUNT(*), SUM(size) FROM file WHERE status != 'excluded' GROUP BY status")
        p = self._p
        p.total_files = sum(r[1] for r in rows)
        p.total_bytes = sum(r[2] or 0 for r in rows)
        by = {r[0]: (r[1], r[2] or 0) for r in rows}
        done = (COPIED, VERIFIED, SKIPPED_DUPLICATE, FAILED, VANISHED)
        p.done_files = sum(by.get(s, (0, 0))[0] for s in done)
        p.done_bytes = sum(by.get(s, (0, 0))[1] for s in done)
        p.copied = by.get(COPIED, (0, 0))[0] + by.get(VERIFIED, (0, 0))[0]
        p.verified = by.get(VERIFIED, (0, 0))[0]
        p.duplicates = by.get(SKIPPED_DUPLICATE, (0, 0))[0]
        p.failed = by.get(FAILED, (0, 0))[0] + by.get(VANISHED, (0, 0))[0]

    # ================================================================== main loop ==

    def _pending(self) -> list:
        return self.store.query(
            "SELECT * FROM file WHERE status = ? AND attempts < ? "
            "ORDER BY priority, COALESCE(group_id, id), "
            "CASE WHEN role = 'leader' THEN 0 ELSE 1 END, id",
            (PENDING, MAX_ATTEMPTS))

    def _loop(self) -> None:
        if self.backend.caps.can_remote_hash:
            self._prehash_same_size()
        while True:
            rows = self._pending()
            if not rows:
                self.store.commit()
                self.verifier.join()          # a failed check puts a file back to pending
                rows = self._pending()
                if not rows:
                    break
                self._reload_counters()
            for row in rows:
                self._check_control()
                self._process(row)
        self._fail_exhausted()
        self._reload_counters()

    def _fail_exhausted(self) -> None:
        self.store.execute(
            "UPDATE file SET status = ?, error = COALESCE(error, 'too many attempts') "
            "WHERE status = ? AND attempts >= ?", (FAILED, PENDING, MAX_ATTEMPTS))
        self.store.commit()

    def _check_control(self) -> None:
        if self.control.cancel.is_set():
            raise JobCancelled()
        if self.control.pause.is_set():
            raise JobPaused(PAUSE_OPERATOR, "Paused.")

    # ================================================================== per file ===

    def _process(self, row) -> None:
        fid = row["id"]
        entry = entry_from_row(row)
        if self.opt.fat32 and row["size"] > FAT32_MAX_FILE:
            self._done(fid, FAILED, error="fat32", note=messages.FAT32_SKIPPED)
            self.events.issue(f"{row['original_name']}: {messages.FAT32_SKIPPED}")
            return
        self._space_check(row["size"])
        if self._remote_duplicate(row):
            return

        self.store.update_file(fid, status=COPYING, attempts=row["attempts"] + 1)
        self._p.current_name = row["original_name"]
        self._p.current_size = row["size"]
        self._p.current_done = 0
        staged = self.staging / f"{fid}_part.{row['sniffed_ext'] or row['ext'] or 'bin'}"
        resized = False
        try:
            while True:
                try:
                    sha, md5, n = self._download_with_retries(row, entry, staged)
                except EntryVanished:
                    self._done(fid, VANISHED, error="no longer on the phone")
                    return
                except EntryReadError as e:
                    self._done(fid, FAILED, error=f"could not read: {e}")
                    self.events.issue(f"Could not read {row['original_name']} from the phone.")
                    return
                if n == entry.size:
                    break
                # Changed on the phone while copying (or a short read): re-stat, re-read once.
                fresh = self._stat(entry)
                if fresh is None:
                    self._done(fid, VANISHED, error="no longer on the phone")
                    return
                if resized:
                    self._done(fid, FAILED, error=f"size mismatch ({n} of {entry.size} bytes)")
                    return
                resized = True
                if fresh.size != entry.size:
                    self.store.update_file(fid, size=fresh.size,
                                           remote_mtime=fresh.mtime.timestamp() if fresh.mtime else None)
                    self._p.total_bytes += fresh.size - entry.size
                    entry = fresh
            self._finalize(row, entry, staged, sha, md5)
        except (DeviceGone, DeviceLocked, NotAuthorized) as e:
            self._abort_file(fid, staged, row["attempts"])
            raise self._device_pause(e) from e
        except TargetWriteError as e:
            self._abort_file(fid, staged, row["attempts"])
            pause = self._disk_pause(e.err)
            if pause:
                raise pause from e
            self._done(fid, FAILED, error=f"write failed: {e.err}")
            self.events.issue(f"Could not save {row['original_name']}: {e.err.strerror or e.err}")
        except (JobPaused, JobCancelled):
            self._abort_file(fid, staged, row["attempts"])
            raise

    def _abort_file(self, fid: int, staged: Path, attempts: int) -> None:
        """Put the file back to pending. A disconnect or pause is not the file's fault,
        so it doesn't use up one of its attempts."""
        _unlink(staged)
        try:
            self.store.update_file(fid, status=PENDING, attempts=attempts)
            self.store.commit()
        except sqlite3.Error as e:   # the job DB is on the backup drive, which may be gone
            log.warning("can't record pause for file %s: %s", fid, e)

    def _done(self, fid: int, status: str, **fields) -> None:
        row = self.store.file(fid)
        self.store.update_file(fid, status=status, **fields)
        p = self._p
        p.done_files += 1
        p.done_bytes += row["size"] if row else 0
        if status == SKIPPED_DUPLICATE:
            p.duplicates += 1
        elif status in (FAILED, VANISHED):
            p.failed += 1
        elif status == COPIED:
            p.copied += 1
        self._emit()

    # ---------------------------------------------------------------- download -----

    def _download_with_retries(self, row, entry: RemoteEntry, staged: Path) -> tuple[str, str | None, int]:
        read_errors = 0
        stalls = 0
        reconnected = False
        while True:
            self._check_control()
            try:
                return self._download(entry, staged)
            except ReadStalled:
                _unlink(staged)
                self._check_control()          # operator pause/cancel also aborts reads
                stalls += 1
                self.events.issue(f"{messages.STALLED} ({row['original_name']})")
                if stalls < 3:
                    continue
                if self.reconnect and not reconnected:
                    reconnected = True
                    stalls = 2
                    try:
                        self.backend.close()
                    except Exception:
                        pass
                    self.backend = self.reconnect()
                    continue
                raise JobPaused(PAUSE_STALLED, messages.STALLED)
            except EntryReadError:
                _unlink(staged)
                if read_errors >= len(self.opt.retry_backoff):
                    raise
                delay = self.opt.retry_backoff[read_errors]
                read_errors += 1
                log.info("read error on %s, retry %d in %.0fs", entry.path, read_errors, delay)
                if self.control.pause.wait(delay) or self.control.cancel.is_set():
                    self._check_control()

    def _download(self, entry: RemoteEntry, staged: Path) -> tuple[str, str | None, int]:
        strict = self.opt.verify == "strict"
        self._read_cancel.clear()
        self._stalled = False
        with self._read_lock:
            self._read_active = True
            self._read_last = time.monotonic()
        try:
            try:
                f = open_staging(staged)
            except OSError as e:
                raise TargetWriteError(e) from e
            with f:
                hs = HashingSink(f, md5=strict)
                self.backend.read(entry, _Sink(hs), self._on_bytes, self._read_cancel)
                try:
                    f.flush()
                    os.fsync(f.fileno())
                except OSError as e:
                    raise TargetWriteError(e) from e
            if self._stalled:
                raise ReadStalled(entry.path)
            return hs.sha256.hexdigest(), hs.md5.hexdigest() if hs.md5 else None, hs.written
        except ReadStalled:
            raise
        except Exception:
            if self._stalled:
                raise ReadStalled(entry.path)
            raise
        finally:
            with self._read_lock:
                self._read_active = False

    def _on_bytes(self, n: int) -> None:
        now = time.monotonic()
        with self._read_lock:
            self._read_last = now
        p = self._p
        p.current_done += n
        p.stalled = False
        self._bytes_since_space_check += n
        self._speed.append((now, n))
        self._emit()

    def _watchdog(self) -> None:
        tick = min(1.0, self.opt.stall_seconds / 4)
        while not self._stop_watchdog.wait(tick):
            with self._read_lock:
                active, last = self._read_active, self._read_last
            if self.control.stop_requested() and active:
                self._read_cancel.set()
            elif active and time.monotonic() - last > self.opt.stall_seconds and not self._read_cancel.is_set():
                log.warning("read stalled for %.0fs, cancelling", self.opt.stall_seconds)
                self._stalled = True
                self._p.stalled = True
                self._read_cancel.set()
                self._emit(force=True)

    # ---------------------------------------------------------------- finalize -----

    def _finalize(self, row, entry: RemoteEntry, staged: Path, sha: str, md5: str | None) -> None:
        fid = row["id"]
        size = entry.size
        if row["group_id"] is None:
            dup = self.store.find_duplicate(size, sha, fid)
            if dup:
                _unlink(staged)
                self._done(fid, SKIPPED_DUPLICATE, duplicate_of=dup, sha256=sha)
                return

        taken = self._taken(row, entry, staged)
        group_date = self._group_date(row) or (taken.when if taken else None)
        edited_base = None
        if row["role"] == "render":
            leader = self.store.file(row["group_id"]) if row["group_id"] else None
            edited_base = leader["original_name"] if leader else render_base(row["remote_path"])
        name = build_name(
            row["original_name"], sniffed_ext=row["sniffed_ext"],
            edited=row["role"] == "render", edited_base=edited_base,
            rename_date=group_date if self.opt.rename_to_date else None,
        )
        folder = build_dir(row["category_dir"], self.opt.layout, group_date)
        rel = fit_path(str(self.job_root), sanitize_relpath(f"{folder}/{name}"))
        final_rel = self._place(staged, rel, sha, size)
        final = to_local_path(self.job_root, final_rel)
        best_when = taken.when if taken else group_date
        if best_when:
            try:
                set_times(final, best_when)
            except OSError as e:
                log.warning("can't set dates on %s: %s", final, e)
        notes = []
        if final_rel.rsplit("/", 1)[-1] != row["original_name"]:
            notes.append(f"renamed from {row['original_name']}")
        self.store.update_file(
            fid, status=COPIED, sha256=sha, dest_relpath=final_rel,
            date_taken=taken.when.isoformat() if taken else None,
            date_source=taken.source if taken else None,
            error=None, note="; ".join(filter(None, [row["note"], *notes])) or None,
        )
        self._done_copied(fid)

        if self.opt.verify == "strict" and not self._strict_remote_check(row, entry, sha, md5):
            # The phone's copy differs from ours: copy again (counts as an attempt).
            _unlink(final)
            self.store.update_file(fid, status=PENDING, dest_relpath=None, error="phone hash mismatch")
            self._p.done_files -= 1
            self._p.done_bytes -= size
            self._p.copied -= 1
            self.events.issue(f"Check against the phone failed for {row['original_name']}; copying again.")
            return
        self.verifier.submit(fid)
        self.events.file_copied(fid, final)

    def _done_copied(self, fid: int) -> None:
        row = self.store.file(fid)
        p = self._p
        p.done_files += 1
        p.done_bytes += row["size"] if row else 0
        p.copied += 1
        self._emit()

    def _taken(self, row, entry: RemoteEntry, staged: Path) -> TakenDate | None:
        meta = None
        if self.exiftool is not None and row["media_type"] in ("image", "video"):
            try:
                meta = self.exiftool.read_dates([staged])[0]
            except Exception as e:
                log.warning("ExifTool failed on %s: %s", row["original_name"], e)
        # Phone mtime is the last resort (over MTP it can be the indexing date).
        return best_date(meta, row["original_name"], row["media_type"], entry.mtime,
                         self.rules.filename_dates)

    def _group_date(self, row) -> datetime | None:
        """Live Photo members, AAE files and renders use their photo's date."""
        if row["group_id"] is None or row["group_id"] == row["id"]:
            return None
        leader = self.store.file(row["group_id"])
        if leader and leader["date_taken"]:
            return datetime.fromisoformat(leader["date_taken"])
        return None

    def _place(self, staged: Path, rel: str, sha: str, size: int) -> str:
        """Move the staged file to rel, or to "name (2).ext" if rel holds other content.
        Same content already there (crash before the DB commit, incremental job): reuse."""
        candidate = rel
        n = 1
        while True:
            final = to_local_path(self.job_root, candidate)
            try:
                os.makedirs(long_path(os.path.dirname(final)), exist_ok=True)
                st = os.stat(long_path(final))
            except FileNotFoundError:
                self._replace(staged, final)
                return candidate
            except OSError as e:
                raise TargetWriteError(e) from e
            if st.st_size == size:
                try:
                    if hash_file(final) == sha:
                        _unlink(staged)
                        return candidate
                except OSError as e:
                    raise TargetWriteError(e) from e
            n += 1
            folder, _, name = rel.rpartition("/")
            candidate = f"{folder}/{numbered(name, n)}" if folder else numbered(name, n)

    def _replace(self, src: Path, dst: str) -> None:
        attempts, pause = self.opt.rename_retry
        for i in range(attempts):
            try:
                os.replace(long_path(src), long_path(dst))
                return
            except PermissionError as e:  # antivirus / indexer holding the file
                if i == attempts - 1:
                    raise TargetWriteError(e) from e
                time.sleep(pause)
            except OSError as e:
                if getattr(e, "winerror", None) in _SHARING_WINERRORS and i < attempts - 1:
                    time.sleep(pause)
                    continue
                raise TargetWriteError(e) from e

    # ---------------------------------------------------------------- strict --------

    def _strict_remote_check(self, row, entry: RemoteEntry, sha: str, md5: str | None) -> bool:
        if self.backend.caps.can_remote_hash:
            for algo, local in (("sha256", sha), ("md5", md5)):
                if local is None:
                    continue
                try:
                    remote = self.backend.remote_hash(entry, algo)
                except (DeviceGone, DeviceLocked, NotAuthorized):
                    raise
                except ReadStalled as e:
                    raise JobPaused(PAUSE_STALLED, messages.STALLED) from e
                except (EntryReadError, EntryVanished) as e:
                    log.warning("remote %s check failed for %s: %s", algo, entry.path, e)
                    return False
                if remote is None:
                    continue
                if remote.lower() == local:
                    self.store.update_file(row["id"], remote_hash=f"{algo}:{remote.lower()}")
                    return True
                log.error("remote %s mismatch for %s", algo, entry.path)
                return False
            return True   # no hash tool on the phone: standard verification only
        if self.opt.mtp_reread:
            sink = NullHashingSink()
            self._read_cancel.clear()
            self._stalled = False
            with self._read_lock:
                self._read_active = True
                self._read_last = time.monotonic()

            def on_reread_bytes(n: int) -> None:
                with self._read_lock:
                    self._read_last = time.monotonic()
                self._p.stalled = False
                self._emit()

            try:
                self.backend.read(entry, sink, on_reread_bytes, self._read_cancel)
            except (DeviceGone, DeviceLocked, NotAuthorized):
                raise
            except ReadStalled as e:
                self._check_control()
                raise JobPaused(PAUSE_STALLED, messages.STALLED) from e
            except (EntryReadError, EntryVanished) as e:
                log.warning("MTP re-read failed for %s: %s", entry.path, e)
                return False
            finally:
                with self._read_lock:
                    self._read_active = False
            if self._stalled:
                self._check_control()
                raise JobPaused(PAUSE_STALLED, messages.STALLED)
            if sink.written == entry.size and sink.sha256.hexdigest() == sha:
                self.store.update_file(row["id"], remote_hash=f"reread:{sha}")
                return True
            return False
        return True

    def _prehash_same_size(self) -> None:
        """ADB: hash same-size files on the phone first, so duplicates aren't transferred."""
        rows = self.store.query(
            "SELECT * FROM file WHERE status IN ('pending', 'copied', 'verified') "
            "AND group_id IS NULL AND remote_hash IS NULL AND size IN ("
            "  SELECT size FROM file WHERE status IN ('pending', 'copied', 'verified') "
            "  AND group_id IS NULL GROUP BY size "
            "  HAVING COUNT(*) > 1 AND SUM(status = 'pending') > 0)")
        total = len(rows)
        for idx, row in enumerate(rows, 1):
            self._check_control()
            self.events.sub_progress("Checking for duplicate files on phone...", idx, total)
            try:
                digest = self.backend.remote_hash(entry_from_row(row), "sha256")
                algo = "sha256"
                if digest is None:
                    digest = self.backend.remote_hash(entry_from_row(row), "md5")
                    algo = "md5"
            except (DeviceGone, DeviceLocked, NotAuthorized) as e:
                raise self._device_pause(e) from e
            except Exception as e:
                log.info("remote hash failed for %s: %s", row["remote_path"], e)
                continue
            if digest:
                self.store.update_file(row["id"], remote_hash=f"{algo}:{digest.lower()}")
        if total:
            self.events.sub_progress("", 0, 0)
        self.store.commit()

    def _remote_duplicate(self, row) -> bool:
        if not row["remote_hash"] or row["group_id"] is not None:
            return False
        dup = self.store.scalar(
            "SELECT id FROM file WHERE size = ? AND remote_hash = ? AND id != ? "
            "AND status IN ('copied', 'verified') ORDER BY id LIMIT 1",
            (row["size"], row["remote_hash"], row["id"]))
        if not dup:
            return False
        sha = self.store.scalar("SELECT sha256 FROM file WHERE id = ?", (dup,))
        self._done(row["id"], SKIPPED_DUPLICATE, duplicate_of=dup, sha256=sha,
                   note="duplicate found by checksum on the phone")
        return True

    # ---------------------------------------------------------------- problems -----

    def _stat(self, entry: RemoteEntry) -> RemoteEntry | None:
        return self.backend.stat(entry)

    def _device_pause(self, e: Exception) -> JobPaused:
        if isinstance(e, DeviceLocked):
            return JobPaused(PAUSE_LOCKED, messages.UNLOCK_TO_CONTINUE)
        if isinstance(e, NotAuthorized):
            msg = messages.IPHONE_TRUST_LOST if self.platform == "ios" else messages.ADB_REVOKED_MID_JOB
            return JobPaused(PAUSE_NOT_AUTHORIZED, msg)
        return JobPaused(PAUSE_DEVICE_GONE, messages.DISCONNECTED)

    def _disk_pause(self, err: OSError) -> JobPaused | None:
        win = getattr(err, "winerror", None)
        if err.errno == errno.ENOSPC or win in _DISK_FULL_WINERRORS:
            return JobPaused(PAUSE_DISK_FULL, messages.DISK_FULL.format(gb=1))
        anchor = Path(self.job_root.anchor or self.job_root)
        if win in _DRIVE_GONE_WINERRORS or not self.job_root.exists() or not anchor.exists():
            return JobPaused(PAUSE_DRIVE_REMOVED, messages.DRIVE_REMOVED)
        return None

    def _space_check(self, upcoming: int) -> None:
        if self._bytes_since_space_check < FREE_SPACE_CHECK_BYTES and upcoming < FREE_SPACE_CHECK_BYTES:
            return
        self._bytes_since_space_check = 0
        try:
            free = free_bytes(self.job_root)
        except OSError as e:
            pause = self._disk_pause(e)
            if pause:
                raise pause from e
            return
        if free - upcoming < LOW_SPACE:
            need = (LOW_SPACE + upcoming - free) / (1024 ** 3)
            raise JobPaused(PAUSE_DISK_FULL, messages.DISK_FULL.format(gb=f"{max(need, 0.1):.1f}"))

    # ---------------------------------------------------------------- progress -----

    def _emit(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_emit < PROGRESS_EVERY:
            return
        self._last_emit = now
        while self._speed and now - self._speed[0][0] > SPEED_WINDOW:
            self._speed.popleft()
        p = self._p
        if len(self._speed) >= 2:
            span = max(now - self._speed[0][0], 1.0)
            p.speed_bps = sum(n for _, n in self._speed) / span
        else:
            p.speed_bps = 0.0
        remaining = max(0, p.total_bytes - p.done_bytes - p.current_done)
        p.eta_seconds = remaining / p.speed_bps if p.speed_bps > 0 else None
        try:
            p.verified = int(self.store.scalar("SELECT COUNT(*) FROM file WHERE status = ?", (VERIFIED,)) or 0)
        except Exception:
            pass
        self.events.progress(replace(p))


def open_staging(path: Path):
    return open(long_path(path), "wb")


def _unlink(path: Path | str) -> None:
    try:
        os.remove(long_path(path))
    except FileNotFoundError:
        pass
    except OSError as e:
        log.warning("can't delete %s: %s", path, e)
