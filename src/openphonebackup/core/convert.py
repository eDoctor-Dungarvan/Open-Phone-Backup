"""HEIC -> JPG copies (plan section 12).

Originals are never touched. Copies go to "JPG copies/<same category path>/<name>.jpg",
quality 92, EXIF and ICC profile kept, file dates copied from the original. Runs in a
process pool (CPU cores minus 1); failures are logged and never fail the backup.

Orientation: pillow-heif applies the HEIF rotation (irot/imir) to the pixels and resets
the EXIF Orientation tag to 1 (keeping the old value in info["original_orientation"]), so
writing its EXIF as-is applies the rotation exactly once. [VERIFY with real portrait,
landscape and selfie iPhone photos in Phase 0.]
"""

from __future__ import annotations

import logging
import os
import threading
from concurrent.futures import Future, ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .naming import long_path, to_local_path
from .store import JobStore

log = logging.getLogger(__name__)

JPG_ROOT = "JPG copies"
QUALITY = 92


def jpg_relpath(dest_relpath: str) -> str:
    folder, _, name = dest_relpath.rpartition("/")
    stem = name.rsplit(".", 1)[0] if "." in name else name
    return f"{JPG_ROOT}/{folder}/{stem}.jpg" if folder else f"{JPG_ROOT}/{stem}.jpg"


def convert_one(src: str, dst: str, quality: int = QUALITY) -> tuple[int, int]:
    """Worker-process entry point. Returns the output (width, height)."""
    import pillow_heif
    from PIL import Image

    from ..platform.win_filetime import set_times

    pillow_heif.register_heif_opener()
    os.makedirs(long_path(os.path.dirname(dst)), exist_ok=True)
    tmp = dst + ".part"
    with Image.open(long_path(src)) as im:
        exif = im.info.get("exif") or b""
        icc = im.info.get("icc_profile")
        rgb = im if im.mode in ("RGB", "L") else im.convert("RGB")
        kwargs = {"quality": quality}
        if exif:
            kwargs["exif"] = exif
        if icc:
            kwargs["icc_profile"] = icc
        rgb.save(long_path(tmp), "JPEG", **kwargs)
        size = rgb.size
    os.replace(long_path(tmp), long_path(dst))
    st = os.stat(long_path(src))
    set_times(dst, datetime.fromtimestamp(st.st_mtime, tz=timezone.utc))
    return size


class Converter:
    def __init__(self, store: JobStore, job_root: Path, heic_exts: set[str], workers: int | None = None,
                 on_done: Callable[[int, bool], None] | None = None):
        self.store = store
        self.job_root = Path(job_root)
        self.heic_exts = {e.lower() for e in heic_exts}
        self.workers = workers or max(1, (os.cpu_count() or 2) - 1)
        self.on_done = on_done or (lambda fid, ok: None)
        self._pool: ProcessPoolExecutor | None = None
        self._futures: dict[int, Future] = {}
        self._lock = threading.Lock()
        self._done_count = 0
        self._callbacks_pending = 0
        self._all_callbacks_done = threading.Event()
        self._all_callbacks_done.set()

    def _ensure_pool(self) -> ProcessPoolExecutor:
        if self._pool is None:
            self._pool = ProcessPoolExecutor(max_workers=self.workers)
        return self._pool

    def wants(self, row) -> bool:
        return (row["ext"] or "").lower() in self.heic_exts and row["role"] not in ("aae", "xmp")

    def submit(self, fid: int) -> bool:
        row = self.store.file(fid)
        if row is None or not row["dest_relpath"] or not self.wants(row) or fid in self._futures:
            return False
        rel = jpg_relpath(row["dest_relpath"])
        src = to_local_path(self.job_root, row["dest_relpath"])
        dst = to_local_path(self.job_root, rel)
        self.store.set_conversion(fid, "pending", rel)
        try:
            fut = self._ensure_pool().submit(convert_one, src, dst)
        except RuntimeError as e:   # pool shut down
            log.warning("conversion not started for %s: %s", rel, e)
            return False
        with self._lock:
            self._futures[fid] = fut
            self._callbacks_pending += 1
            self._all_callbacks_done.clear()
        fut.add_done_callback(lambda f, fid=fid, rel=rel: self._finished(fid, rel, f))
        return True

    def _finished(self, fid: int, rel: str, fut: Future) -> None:
        try:
            fut.result()
            self.store.set_conversion(fid, "done", rel)
            ok = True
        except Exception as e:
            log.warning("HEIC conversion failed for file %s: %s", fid, e)
            self.store.set_conversion(fid, "failed", rel, f"{type(e).__name__}: {e}")
            ok = False
        finally:
            with self._lock:
                self._done_count += 1
                self._callbacks_pending = max(0, self._callbacks_pending - 1)
                if self._callbacks_pending == 0:
                    self._all_callbacks_done.set()
        self.on_done(fid, ok)

    def progress_counts(self) -> tuple[int, int]:
        with self._lock:
            return self._done_count, len(self._futures)

    def submit_missing(self) -> int:
        """Queue every copied HEIC that has no finished JPG copy (resume)."""
        if not self.heic_exts:
            return 0
        marks = ", ".join("?" * len(self.heic_exts))
        rows = self.store.query(
            f"SELECT f.id FROM file f LEFT JOIN conversion c ON c.file_id = f.id "
            f"WHERE f.status IN ('copied', 'verified') AND LOWER(f.ext) IN ({marks}) "
            f"AND (c.status IS NULL OR c.status = 'pending')", sorted(self.heic_exts))
        return sum(1 for r in rows if self.submit(r[0]))

    def pending(self) -> int:
        return sum(1 for f in self._futures.values() if not f.done())

    def wait(self) -> None:
        for fut in list(self._futures.values()):
            try:
                fut.result()
            except Exception:
                pass
        self._all_callbacks_done.wait(timeout=30.0)
        self.store.commit()

    def shutdown(self, wait: bool = True) -> None:
        if self._pool is not None:
            self._pool.shutdown(wait=wait, cancel_futures=not wait)
            self._pool = None
