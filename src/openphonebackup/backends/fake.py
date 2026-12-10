"""Local-folder backend for tests, with failure injection (plan section 6.5).

A FakePhone is the "physical" phone: folders on disk plus failure settings that survive
reconnects. A FakeBackend is one connection to it. After a simulated disconnect the
phone stays gone until replug() is called; then a new FakeBackend can be opened.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO, Iterator

from .base import (
    BackendCaps, DeleteResult, DeviceGone, DeviceInfo, DeviceLocked, EntryReadError,
    EntryVanished, ProgressFn, PruneFn, ReadStalled, RemoteEntry, Storage, check_cancel,
)

FAKE_CHUNK = 64 * 1024


@dataclass
class FakePhone:
    storages: dict[str, Path]                          # storage id -> local folder
    platform: str = "android"
    uid: str = "FAKE0001"
    model: str = "Fake Phone"
    manufacturer: str = "FakeCo"
    caps: BackendCaps = field(default_factory=lambda: BackendCaps(
        can_delete=True, can_remote_hash=True, accurate_mtime=True, sees_raw_filesystem=True))
    kind: str = "fake"
    battery_pct: int | None = 80

    # Failure injection
    disconnect_after_bytes: int | None = None   # total bytes read across the session
    stall_paths: set[str] = field(default_factory=set)        # "internal:DCIM/x.jpg"
    stall_once: bool = True
    vanish_paths: set[str] = field(default_factory=set)
    read_errors: dict[str, int] = field(default_factory=dict)  # key -> failures left (-1 = forever)
    locked: bool = False
    bytes_per_second: int | None = None
    unplug_marker: Path | None = None      # while this file exists the phone is "unplugged"

    connected: bool = True
    bytes_read: int = 0
    reads: list[str] = field(default_factory=list)
    hash_calls: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def unplug(self) -> None:
        self.connected = False

    def replug(self) -> None:
        self.disconnect_after_bytes = None
        self.connected = True

    def open(self) -> "FakeBackend":
        if not self.connected:
            raise DeviceGone("fake phone not connected")
        return FakeBackend(self)


def _key(entry: RemoteEntry) -> str:
    return f"{entry.storage_id}:{entry.path}"


class FakeBackend:
    def __init__(self, phone: FakePhone):
        self.phone = phone
        self.kind = phone.kind
        self.caps = phone.caps
        self._closed = False

    def _alive(self) -> None:
        marker = self.phone.unplug_marker
        if self._closed or not self.phone.connected or (marker is not None and marker.exists()):
            raise DeviceGone("fake phone disconnected")

    def info(self) -> DeviceInfo:
        self._alive()
        p = self.phone
        return DeviceInfo(uid=p.uid, platform=p.platform, manufacturer=p.manufacturer,  # type: ignore[arg-type]
                          model=p.model, os_version="14", name=p.model, battery_pct=p.battery_pct)

    def storages(self) -> list[Storage]:
        self._alive()
        if self.phone.locked:
            raise DeviceLocked("fake phone locked")
        out = []
        for sid, root in self.phone.storages.items():
            label = "Internal storage" if sid == "internal" else "SD card"
            out.append(Storage(id=sid, label=label, total_bytes=64 << 30, free_bytes=32 << 30,
                               handle=str(root)))
        return out

    def walk(self, storage: Storage, prune: PruneFn) -> Iterator[RemoteEntry]:
        self._alive()
        root = Path(storage.handle)
        for dirpath, dirnames, filenames in os.walk(root):
            self._alive()
            rel_dir = Path(dirpath).relative_to(root).as_posix()
            rel_dir = "" if rel_dir == "." else rel_dir
            dirnames[:] = sorted(d for d in dirnames if not prune(f"{rel_dir}/{d}".lstrip("/")))
            for name in sorted(filenames):
                rel = f"{rel_dir}/{name}".lstrip("/")
                full = Path(dirpath) / name
                st = full.stat()
                yield RemoteEntry(
                    storage_id=storage.id, path=rel, size=st.st_size,
                    mtime=datetime.fromtimestamp(int(st.st_mtime), tz=timezone.utc),
                    handle=str(full), hidden_flag=name.startswith("."),
                )

    def _local(self, entry: RemoteEntry) -> Path:
        return Path(self.phone.storages[entry.storage_id]) / entry.path

    def read(self, entry: RemoteEntry, sink: BinaryIO, progress: ProgressFn,
             cancel: threading.Event) -> int:
        self._alive()
        p = self.phone
        key = _key(entry)
        p.reads.append(key)
        if key in p.vanish_paths or not self._local(entry).exists():
            raise EntryVanished(entry.path)
        left = p.read_errors.get(key, 0)
        if left:
            if left > 0:
                p.read_errors[key] = left - 1
            raise EntryReadError(f"I/O error reading {entry.path}")
        if key in p.stall_paths:
            if p.stall_once:
                p.stall_paths.discard(key)
            while not cancel.wait(0.05):
                self._alive()
            raise ReadStalled(entry.path)
        total = 0
        with open(self._local(entry), "rb") as f:
            while True:
                check_cancel(cancel)
                self._alive()
                chunk = f.read(FAKE_CHUNK)
                if not chunk:
                    break
                with p._lock:
                    if p.disconnect_after_bytes is not None and \
                            p.bytes_read + len(chunk) > p.disconnect_after_bytes:
                        cut = max(0, p.disconnect_after_bytes - p.bytes_read)
                        sink.write(chunk[:cut])
                        p.bytes_read += cut
                        p.connected = False
                        raise DeviceGone("fake cable pulled")
                    p.bytes_read += len(chunk)
                sink.write(chunk)
                total += len(chunk)
                progress(len(chunk))
                if p.bytes_per_second:
                    time.sleep(len(chunk) / p.bytes_per_second)
        return total

    def read_head(self, entry: RemoteEntry, n: int) -> bytes:
        self._alive()
        with open(self._local(entry), "rb") as f:
            return f.read(n)

    def remote_hash(self, entry: RemoteEntry, algo: str) -> str | None:
        self._alive()
        if not self.caps.can_remote_hash:
            return None
        self.phone.hash_calls += 1
        h = hashlib.new(algo)
        with open(self._local(entry), "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()

    def stat(self, entry: RemoteEntry) -> RemoteEntry | None:
        self._alive()
        local = self._local(entry)
        if _key(entry) in self.phone.vanish_paths or not local.exists():
            return None
        st = local.stat()
        return entry.with_(size=st.st_size,
                           mtime=datetime.fromtimestamp(int(st.st_mtime), tz=timezone.utc))

    def delete(self, entries: list[RemoteEntry]) -> list[DeleteResult]:
        self._alive()
        if not self.caps.can_delete:
            raise PermissionError("fake backend is read-only")
        results = []
        for e in entries:
            try:
                self._local(e).unlink()
                results.append(DeleteResult(e, True, "fake"))
            except OSError as ex:
                results.append(DeleteResult(e, False, "fake", str(ex)))
        return results

    def close(self) -> None:
        self._closed = True
