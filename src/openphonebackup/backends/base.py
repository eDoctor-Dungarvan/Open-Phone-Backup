"""Device backend interface (plan section 4.3).

Rules:
- Backends never touch the PC disk except by writing into the sink they are given.
- All device paths use "/" separators and are relative to the storage root.
- Backend errors map to the small exception set below.
- iPhone backends are read-only (tests/unit/test_readonly_guard.py checks this).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, BinaryIO, Callable, Iterator, Literal, Protocol, runtime_checkable

CHUNK_SIZE = 1024 * 1024  # 1 MiB
STALL_SECONDS = 20.0


@dataclass(frozen=True)
class DeviceInfo:
    uid: str                  # adb serial / WPD serial / iPhone UDID
    platform: Literal["android", "ios"]
    manufacturer: str
    model: str
    os_version: str
    name: str                 # e.g. "John's iPhone"
    battery_pct: int | None


@dataclass(frozen=True)
class Storage:
    id: str                   # "internal", "sd:XXXX-XXXX", "afc"
    label: str                # "Internal storage", "SD card"
    total_bytes: int | None
    free_bytes: int | None
    handle: Any = field(default=None, compare=False)  # backend-specific root (path / WPD id)


@dataclass
class RemoteEntry:
    storage_id: str
    path: str                 # POSIX path relative to storage root, "DCIM/Camera/IMG_1.jpg"
    size: int
    mtime: datetime | None    # timezone-aware (UTC) when known
    handle: Any               # backend-specific (WPD object id, absolute device path)
    hidden_flag: bool = False

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[-1]

    @property
    def parent(self) -> str:
        return self.path.rsplit("/", 1)[0] if "/" in self.path else ""

    def with_(self, **changes: Any) -> "RemoteEntry":
        return replace(self, **changes)


@dataclass(frozen=True)
class BackendCaps:
    can_delete: bool
    can_remote_hash: bool
    accurate_mtime: bool
    sees_raw_filesystem: bool


@dataclass(frozen=True)
class DeleteResult:
    entry: RemoteEntry
    ok: bool
    method: str
    error: str | None = None


# --- Exceptions -----------------------------------------------------------------


class BackendError(Exception):
    """Base for all backend errors. `detail` goes to the log, never to the operator."""

    def __init__(self, message: str = "", detail: str | None = None):
        super().__init__(message)
        self.detail = detail or message


class DeviceGone(BackendError):
    """Device disconnected (cable, battery, USB mode switch). Pause the job."""


class DeviceLocked(BackendError):
    """Screen locked / storages hidden until unlock."""


class NotAuthorized(BackendError):
    """ADB unauthorized, iPhone not trusted."""


class ReadStalled(BackendError):
    """No bytes for STALL_SECONDS."""


class EntryVanished(BackendError):
    """File no longer on the phone."""


class EntryReadError(BackendError):
    """This one file can't be read (I/O error on the phone, bad storage)."""


# --- Interface -------------------------------------------------------------------

PruneFn = Callable[[str], bool]          # dir path relative to storage root -> skip it
ProgressFn = Callable[[int], None]       # bytes since last call


@runtime_checkable
class DeviceBackend(Protocol):
    kind: str                 # "adb" | "mtp" | "afc" | "ptp" | "fake"
    caps: BackendCaps

    def info(self) -> DeviceInfo: ...
    def storages(self) -> list[Storage]: ...
    def walk(self, storage: Storage, prune: PruneFn) -> Iterator[RemoteEntry]: ...
    def read(self, entry: RemoteEntry, sink: BinaryIO,
             progress: ProgressFn, cancel: threading.Event) -> int: ...
    def read_head(self, entry: RemoteEntry, n: int) -> bytes: ...
    def remote_hash(self, entry: RemoteEntry, algo: str) -> str | None: ...
    def stat(self, entry: RemoteEntry) -> RemoteEntry | None: ...   # None = vanished
    def delete(self, entries: list[RemoteEntry]) -> list[DeleteResult]: ...  # Android only
    def close(self) -> None: ...


def check_cancel(cancel: threading.Event) -> None:
    """Backends call this between chunks. The transfer watchdog sets the event on a stall."""
    if cancel.is_set():
        raise ReadStalled("read cancelled")
