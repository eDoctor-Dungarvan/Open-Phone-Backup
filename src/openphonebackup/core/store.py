"""Per-job SQLite database and the global job index (plan section 16).

The job DB lives in <job>/_backup-info/job.sqlite. Writes are committed in small
batches (at most COMMIT_EVERY file updates or COMMIT_SECONDS), so a crash loses at most
~50 files of state; resume logic re-checks anything that was in flight.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

from .. import __version__

COMMIT_EVERY = 50
COMMIT_SECONDS = 2.0

# File status values (section 16).
PENDING = "pending"
COPYING = "copying"
COPIED = "copied"
VERIFIED = "verified"
FAILED = "failed"
SKIPPED_DUPLICATE = "skipped_duplicate"
EXCLUDED = "excluded"
VANISHED = "vanished"
DELETED = "deleted"

# Job status values.
JOB_SCANNING = "scanning"
JOB_SCANNED = "scanned"
JOB_RUNNING = "running"
JOB_PAUSED = "paused"
JOB_COMPLETE = "complete"
JOB_CANCELLED = "cancelled"
UNFINISHED_JOB_STATES = (JOB_SCANNING, JOB_SCANNED, JOB_RUNNING, JOB_PAUSED, JOB_CANCELLED)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS job (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    device_uid TEXT, platform TEXT, manufacturer TEXT, model TEXT, os_version TEXT,
    device_name TEXT, backend TEXT, ticket TEXT, customer TEXT,
    created TEXT, updated TEXT, status TEXT, options_json TEXT, app_version TEXT
);
CREATE TABLE IF NOT EXISTS storage (
    id TEXT PRIMARY KEY, label TEXT, total_bytes INTEGER, free_bytes INTEGER
);
CREATE TABLE IF NOT EXISTS file (
    id INTEGER PRIMARY KEY,
    storage TEXT NOT NULL,
    remote_path TEXT NOT NULL,
    remote_dir TEXT NOT NULL,
    size INTEGER NOT NULL,
    remote_mtime REAL,
    handle TEXT,
    hidden_flag INTEGER NOT NULL DEFAULT 0,
    media_type TEXT NOT NULL,
    ext TEXT,
    sniffed_ext TEXT,
    category TEXT NOT NULL,
    cat_group TEXT NOT NULL,
    priority INTEGER NOT NULL,
    category_dir TEXT NOT NULL,
    excluded_reason TEXT,
    selected INTEGER NOT NULL DEFAULT 1,
    group_id INTEGER,
    role TEXT,
    ios_tag TEXT,
    dest_relpath TEXT,
    original_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    sha256 TEXT,
    remote_hash TEXT,
    verify_level TEXT,
    date_taken TEXT,
    date_source TEXT,
    duplicate_of INTEGER,
    error TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    scan_gen INTEGER NOT NULL DEFAULT 0,
    UNIQUE(storage, remote_path)
);
CREATE INDEX IF NOT EXISTS file_status ON file(status);
CREATE INDEX IF NOT EXISTS file_hash ON file(size, sha256);
CREATE INDEX IF NOT EXISTS file_dir ON file(storage, remote_dir);
CREATE INDEX IF NOT EXISTS file_catdir ON file(category_dir);
CREATE INDEX IF NOT EXISTS file_group ON file(group_id);
CREATE TABLE IF NOT EXISTS conversion (
    file_id INTEGER PRIMARY KEY, status TEXT, dest_relpath TEXT, error TEXT
);
CREATE TABLE IF NOT EXISTS deletion (
    file_id INTEGER, deleted_at TEXT, method TEXT, result TEXT
);
CREATE TABLE IF NOT EXISTS nomedia_dir (
    storage TEXT NOT NULL, dir TEXT NOT NULL, PRIMARY KEY (storage, dir)
);
CREATE TABLE IF NOT EXISTS notice (
    id INTEGER PRIMARY KEY, created TEXT, kind TEXT UNIQUE, message TEXT
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""

FILE_COLUMNS = (
    "storage", "remote_path", "remote_dir", "size", "remote_mtime", "handle", "hidden_flag",
    "media_type", "ext", "sniffed_ext", "category", "cat_group", "priority", "category_dir",
    "excluded_reason", "selected", "group_id", "role", "ios_tag", "original_name", "scan_gen",
)


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class JobStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=DELETE")   # also safe on network shares
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.execute("PRAGMA foreign_keys=OFF")
        self._db.executescript(_SCHEMA)
        self._in_tx = False
        self._pending = 0
        self._last_commit = time.monotonic()

    # --- transactions ------------------------------------------------------------------

    def _begin(self) -> None:
        if not self._in_tx:
            self._db.execute("BEGIN")
            self._in_tx = True

    def commit(self) -> None:
        with self._lock:
            if self._in_tx:
                self._db.execute("COMMIT")
                self._in_tx = False
            self._pending = 0
            self._last_commit = time.monotonic()

    def _wrote(self, n: int = 1) -> None:
        self._pending += n
        if self._pending >= COMMIT_EVERY or time.monotonic() - self._last_commit >= COMMIT_SECONDS:
            self.commit()

    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            self._begin()
            cur = self._db.execute(sql, tuple(params))
            self._wrote()
            return cur

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, tuple(params)).fetchall()

    def query_one(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._db.execute(sql, tuple(params)).fetchone()

    def scalar(self, sql: str, params: Iterable[Any] = ()) -> Any:
        row = self.query_one(sql, params)
        return row[0] if row else None

    @contextmanager
    def batch(self) -> Iterator[None]:
        """Group many writes into one transaction (scan inserts)."""
        with self._lock:
            self._begin()
            try:
                yield
            finally:
                self.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self.commit()
            finally:
                self._db.close()

    def reopen(self) -> None:
        """Reopen the SQLite connection in place (e.g. after an external drive reconnects)."""
        with self._lock:
            try:
                self._db.close()
            except Exception:
                pass
            self._db = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
            self._db.row_factory = sqlite3.Row
            self._db.execute("PRAGMA journal_mode=DELETE")
            self._db.execute("PRAGMA synchronous=FULL")
            self._db.execute("PRAGMA foreign_keys=OFF")
            self._in_tx = False
            self._pending = 0
            self._last_commit = time.monotonic()

    # --- job -----------------------------------------------------------------------------

    def init_job(self, **fields: Any) -> None:
        with self._lock:
            if self.query_one("SELECT id FROM job WHERE id = 1"):
                self.update_job(**fields)
                return
            fields.setdefault("created", now_iso())
            fields.setdefault("status", JOB_SCANNING)
            fields["updated"] = now_iso()
            fields["app_version"] = __version__
            cols = ", ".join(["id", *fields])
            marks = ", ".join(["1"] + ["?"] * len(fields))
            self.execute(f"INSERT INTO job ({cols}) VALUES ({marks})", fields.values())
            self.commit()

    def job(self) -> dict[str, Any]:
        row = self.query_one("SELECT * FROM job WHERE id = 1")
        return dict(row) if row else {}

    def update_job(self, **fields: Any) -> None:
        if not fields:
            return
        fields["updated"] = now_iso()
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.execute(f"UPDATE job SET {sets} WHERE id = 1", fields.values())
        self.commit()

    def options(self) -> dict[str, Any]:
        raw = self.scalar("SELECT options_json FROM job WHERE id = 1")
        return json.loads(raw) if raw else {}

    def set_options(self, options: dict[str, Any]) -> None:
        self.update_job(options_json=json.dumps(options, sort_keys=True))

    # --- meta / notices ---------------------------------------------------------------------

    def set_meta(self, key: str, value: Any) -> None:
        self.execute("INSERT INTO meta (key, value) VALUES (?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                     (key, json.dumps(value)))

    def get_meta(self, key: str, default: Any = None) -> Any:
        raw = self.scalar("SELECT value FROM meta WHERE key = ?", (key,))
        return json.loads(raw) if raw is not None else default

    def add_notice(self, kind: str, message: str) -> None:
        """Warnings for the report and the Done page (one per kind, latest wins)."""
        self.execute("INSERT INTO notice (created, kind, message) VALUES (?, ?, ?) "
                     "ON CONFLICT(kind) DO UPDATE SET message = excluded.message",
                     (now_iso(), kind, message))

    def notices(self) -> list[sqlite3.Row]:
        return self.query("SELECT kind, message FROM notice ORDER BY id")

    # --- storages and scan inserts -------------------------------------------------------------

    def add_storage(self, sid: str, label: str, total: int | None, free: int | None) -> None:
        self.execute("INSERT INTO storage (id, label, total_bytes, free_bytes) VALUES (?, ?, ?, ?) "
                     "ON CONFLICT(id) DO UPDATE SET label = excluded.label, "
                     "total_bytes = excluded.total_bytes, free_bytes = excluded.free_bytes",
                     (sid, label, total, free))

    def upsert_files(self, rows: list[dict[str, Any]], accurate_mtime: bool = True) -> None:
        """Insert scanned entries. On a rescan, refresh handles; a file whose size (or
        accurate mtime by more than 2 seconds) changed on the phone is reset so it gets
        copied again. Inaccurate MTP/PTP mtimes never invalidate already-verified files."""
        if not rows:
            return
        cols = ", ".join(FILE_COLUMNS)
        marks = ", ".join("?" * len(FILE_COLUMNS))
        if accurate_mtime:
            changed = (
                "file.size != excluded.size OR ("
                "file.remote_mtime IS NOT NULL AND excluded.remote_mtime IS NOT NULL "
                "AND ABS(file.remote_mtime - excluded.remote_mtime) > 2.0)"
            )
        else:
            changed = "file.size != excluded.size"
        sql = (
            f"INSERT INTO file ({cols}) VALUES ({marks}) "
            "ON CONFLICT(storage, remote_path) DO UPDATE SET "
            "handle = excluded.handle, scan_gen = excluded.scan_gen, "
            f"status = CASE WHEN {changed} THEN 'pending' ELSE file.status END, "
            f"dest_relpath = CASE WHEN {changed} THEN NULL ELSE file.dest_relpath END, "
            "size = excluded.size, remote_mtime = COALESCE(excluded.remote_mtime, file.remote_mtime)"
        )
        with self._lock:
            self._begin()
            self._db.executemany(sql, [tuple(r.get(c) for c in FILE_COLUMNS) for r in rows])
            self._wrote(len(rows))

    def clear_nomedia(self) -> None:
        self.execute("DELETE FROM nomedia_dir")

    def add_nomedia(self, storage: str, folder: str) -> None:
        self.execute("INSERT OR IGNORE INTO nomedia_dir (storage, dir) VALUES (?, ?)", (storage, folder))

    # --- files ------------------------------------------------------------------------------

    def file(self, fid: int) -> sqlite3.Row | None:
        return self.query_one("SELECT * FROM file WHERE id = ?", (fid,))

    def update_file(self, fid: int, **fields: Any) -> None:
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.execute(f"UPDATE file SET {sets} WHERE id = ?", [*fields.values(), fid])

    def find_duplicate(self, size: int, sha256: str, exclude_id: int) -> int | None:
        return self.scalar(
            "SELECT id FROM file WHERE size = ? AND sha256 = ? AND id != ? "
            "AND status IN ('copied', 'verified') ORDER BY id LIMIT 1",
            (size, sha256, exclude_id),
        )

    def count_by_status(self) -> dict[str, int]:
        return {r[0]: r[1] for r in self.query("SELECT status, COUNT(*) FROM file GROUP BY status")}

    def bytes_by_status(self) -> dict[str, int]:
        return {r[0]: r[1] or 0 for r in self.query("SELECT status, SUM(size) FROM file GROUP BY status")}

    # --- conversions -------------------------------------------------------------------------

    def set_conversion(self, fid: int, status: str, dest: str | None = None, error: str | None = None) -> None:
        self.execute("INSERT INTO conversion (file_id, status, dest_relpath, error) VALUES (?, ?, ?, ?) "
                     "ON CONFLICT(file_id) DO UPDATE SET status = excluded.status, "
                     "dest_relpath = excluded.dest_relpath, error = excluded.error",
                     (fid, status, dest, error))


class GlobalIndex:
    """%LOCALAPPDATA%\\OpenPhoneBackup\\jobs.sqlite: which job folders exist for which phone."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(self.path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS jobs ("
            " job_folder TEXT PRIMARY KEY, device_uid TEXT, model TEXT, customer TEXT, ticket TEXT,"
            " status TEXT, total INTEGER, done INTEGER, created TEXT, updated TEXT)"
        )
        self._db.commit()

    def upsert(self, job_folder: Path | str, **fields: Any) -> None:
        fields["updated"] = now_iso()
        with self._lock:
            row = self._db.execute("SELECT job_folder FROM jobs WHERE job_folder = ?",
                                   (str(job_folder),)).fetchone()
            if row:
                sets = ", ".join(f"{k} = ?" for k in fields)
                self._db.execute(f"UPDATE jobs SET {sets} WHERE job_folder = ?",
                                 [*fields.values(), str(job_folder)])
            else:
                fields.setdefault("created", now_iso())
                cols = ", ".join(["job_folder", *fields])
                marks = ", ".join("?" * (len(fields) + 1))
                self._db.execute(f"INSERT INTO jobs ({cols}) VALUES ({marks})",
                                 [str(job_folder), *fields.values()])
            self._db.commit()

    def for_device(self, device_uid: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM jobs WHERE device_uid = ? ORDER BY updated DESC",
                                    (device_uid,)).fetchall()
        return [dict(r) for r in rows if Path(r["job_folder"]).exists()]

    def unfinished(self) -> list[dict[str, Any]]:
        marks = ", ".join("?" * len(UNFINISHED_JOB_STATES))
        with self._lock:
            rows = self._db.execute(f"SELECT * FROM jobs WHERE status IN ({marks}) ORDER BY updated DESC",
                                    UNFINISHED_JOB_STATES).fetchall()
        return [dict(r) for r in rows if Path(r["job_folder"]).exists()]

    def remove(self, job_folder: Path | str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM jobs WHERE job_folder = ?", (str(job_folder),))
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()
