"""Read a local COPY of the iPhone's PhotoData/Photos.sqlite (plan section 6.3).

Used to tag DCIM files (normal / hidden / recently deleted / not in library) and to
estimate how many photos exist only in iCloud. The schema changes between iOS versions,
so everything is defensive: missing tables or columns mean "no information", never an
error that stops a job.
"""

from __future__ import annotations

import logging
import shutil
import sqlite3
import tempfile
import threading
from pathlib import Path

from ..backends.base import BackendError, RemoteEntry

log = logging.getLogger(__name__)

ASSET_TABLES = ("ZASSET", "ZGENERICASSET")   # iOS 14+, iOS 13 and older
LIBRARY_FILES = ("PhotoData/Photos.sqlite", "PhotoData/Photos.sqlite-wal", "PhotoData/Photos.sqlite-shm")


def fetch(backend, storage_id: str = "afc") -> dict | None:
    """Copy Photos.sqlite (+wal/shm) from the phone into a private temp folder, read it,
    delete the copy (it holds the customer's library data)."""
    tmp = Path(tempfile.mkdtemp(prefix="openphonebackup-photos-"))
    try:
        for remote in LIBRARY_FILES:
            local = tmp / remote.rsplit("/", 1)[-1]
            entry = RemoteEntry(storage_id, remote, 0, None, handle=remote)
            try:
                with open(local, "wb") as f:
                    backend.read(entry, f, lambda n: None, threading.Event())
            except (BackendError, OSError) as e:
                local.unlink(missing_ok=True)
                if remote.endswith(".sqlite"):
                    log.info("Photos library not readable: %s", e)
                    return None
        return read_library(tmp / "Photos.sqlite")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _columns(db: sqlite3.Connection, table: str) -> set[str]:
    return {r[1].upper() for r in db.execute(f"PRAGMA table_info({table})")}


def read_library(db_path: Path | str) -> dict | None:
    """{"tags": {(DIR, FILE): tag}, "asset_count": int, "table": str} or None."""
    try:
        # A private temp copy: opened normally so SQLite can replay the copied -wal file.
        db = sqlite3.connect(str(db_path))
    except sqlite3.Error as e:
        log.warning("Photos.sqlite can't be opened: %s", e)
        return None
    try:
        tables = {r[0].upper() for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        table = next((t for t in ASSET_TABLES if t in tables), None)
        if table is None:
            log.warning("Photos.sqlite: no asset table (tables: %s)", sorted(tables)[:20])
            return None
        cols = _columns(db, table)
        if not {"ZDIRECTORY", "ZFILENAME"} <= cols:
            log.warning("Photos.sqlite: %s lacks ZDIRECTORY/ZFILENAME", table)
            return None
        trashed = "ZTRASHEDSTATE" if "ZTRASHEDSTATE" in cols else None
        hidden = "ZHIDDEN" if "ZHIDDEN" in cols else None
        sel = ["ZDIRECTORY", "ZFILENAME", trashed or "0", hidden or "0"]
        tags: dict[tuple[str, str], str] = {}
        live = 0
        for directory, filename, is_trashed, is_hidden in db.execute(f"SELECT {', '.join(sel)} FROM {table}"):
            if not directory or not filename:
                continue
            if is_trashed:
                tag = "recently_deleted"
            else:
                live += 1
                tag = "hidden" if is_hidden else "normal"
            tags[(str(directory).strip("/").upper(), str(filename).upper())] = tag
        return {"tags": tags, "asset_count": live, "table": table}
    except sqlite3.Error as e:
        log.warning("Photos.sqlite read failed: %s", e)
        return None
    finally:
        db.close()
