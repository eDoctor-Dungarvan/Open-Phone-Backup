"""Background verification of copied files (plan section 9, step 8).

Standard: size match + re-read of the local file gives the same SHA-256.
Strict:   Standard + the phone's own hash matched (ADB), or a re-read from the phone
          matched (MTP, optional). The remote part runs in the transfer thread because
          it needs the device; this thread only touches the PC disk.
"""

from __future__ import annotations

import logging
import os
import queue
import threading
from pathlib import Path
from typing import Callable

from .dedupe import hash_file
from .naming import long_path, to_local_path
from .store import COPIED, PENDING, VERIFIED, JobStore

log = logging.getLogger(__name__)


class Verifier:
    def __init__(self, store: JobStore, job_root: Path,
                 on_verified: Callable[[int, str], None] | None = None,
                 on_issue: Callable[[str], None] | None = None):
        self.store = store
        self.job_root = job_root
        self.on_verified = on_verified or (lambda fid, status: None)
        self.on_issue = on_issue or (lambda text: None)
        self._q: "queue.Queue[int | None]" = queue.Queue()
        self._thread: threading.Thread | None = None
        self._busy = threading.Event()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="verify", daemon=True)
        self._thread.start()

    def submit(self, file_id: int) -> None:
        self._q.put(file_id)

    def submit_unverified(self) -> int:
        """Queue every 'copied' file (resume after a crash or pause)."""
        ids = [r[0] for r in self.store.query("SELECT id FROM file WHERE status = ?", (COPIED,))]
        for fid in ids:
            self.submit(fid)
        return len(ids)

    def join(self) -> None:
        """Wait until the queue is empty."""
        self._q.join()

    def stop(self) -> None:
        if self._thread and self._thread.is_alive():
            self._q.put(None)
            self._thread.join(timeout=30)

    def _run(self) -> None:
        while True:
            fid = self._q.get()
            try:
                if fid is None:
                    return
                self._verify(fid)
            except Exception:  # never kill the thread
                log.exception("verify failed for file %s", fid)
            finally:
                self._q.task_done()

    def _verify(self, fid: int) -> None:
        row = self.store.file(fid)
        if row is None or row["status"] != COPIED or not row["dest_relpath"]:
            return
        path = to_local_path(self.job_root, row["dest_relpath"])
        try:
            size = os.stat(long_path(path)).st_size
            digest = hash_file(path) if size == row["size"] else None
        except OSError as e:
            log.warning("verify: can't read %s: %s", path, e)
            self.on_issue(f"Could not re-read {row['dest_relpath']} for checking. It will be copied again.")
            self.store.update_file(fid, status=PENDING, dest_relpath=None, error=f"verify read: {e}")
            return
        if digest == row["sha256"]:
            level = "strict" if row["remote_hash"] else "standard"
            self.store.update_file(fid, status=VERIFIED, verify_level=level)
            self.on_verified(fid, VERIFIED)
        else:
            log.error("verify mismatch for %s (size %s vs %s)", path, size, row["size"])
            self.on_issue(f"Check failed for {row['dest_relpath']}. It will be copied again.")
            try:
                os.remove(long_path(path))
            except OSError:
                pass
            self.store.update_file(fid, status=PENDING, dest_relpath=None, error="verify mismatch")
