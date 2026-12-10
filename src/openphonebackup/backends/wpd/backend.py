"""Shared WPD backend (Android MTP, iPhone PTP).

Object ids are only trusted inside the session that produced them. Handles are stored
as "<session>|<object id>"; after a reconnect they are re-resolved from the path, so a
reused object id can never point at a different file.
"""

from __future__ import annotations

import logging
import threading
import uuid
from typing import BinaryIO, Iterator

from comtypes import COMError

from ..base import (
    BackendCaps, DeleteResult, DeviceGone, DeviceInfo, DeviceLocked, EntryReadError,
    EntryVanished, ProgressFn, PruneFn, ReadStalled, RemoteEntry, Storage,
)
from . import com
from .client import (
    GONE_HRESULTS, HR_ACCESS_DENIED, HR_GEN_FAILURE, STALL_HRESULTS, VANISHED_HRESULTS,
    ObjInfo, WpdDevice, WpdManager, hresult,
)

log = logging.getLogger(__name__)

INFO_BATCH = 200


class WpdBackend:
    kind = "wpd"
    platform = "android"
    caps = BackendCaps(can_delete=False, can_remote_hash=False, accurate_mtime=False,
                       sees_raw_filesystem=False)

    def __init__(self, pnp_id: str, uid_hint: str | None = None):
        com.com_init()
        self.pnp_id = pnp_id
        self.uid_hint = uid_hint
        try:
            self.dev = WpdDevice(pnp_id, write=False)   # read-only access
            self.props = self.dev.device_properties()
        except COMError as e:
            raise self._map(e, "open") from e
        self.session = uuid.uuid4().hex[:8]
        self._storage_roots: dict[str, str] = {}
        self._children: dict[str, list[ObjInfo]] = {}

    # --- errors ------------------------------------------------------------------------

    def _present(self) -> bool:
        try:
            m = WpdManager()
            m.refresh()
            return self.pnp_id.lower() in (i.lower() for i in m.device_ids())
        except Exception:
            return False

    def _map(self, e: COMError, what: str) -> Exception:
        hr = hresult(e)
        detail = f"{what}: hr=0x{hr:08X} {e}"
        if hr in VANISHED_HRESULTS:
            return EntryVanished(detail)
        if hr in STALL_HRESULTS:
            return ReadStalled(detail)
        if hr in GONE_HRESULTS or not self._present():
            return DeviceGone(detail)
        if hr == HR_ACCESS_DENIED:
            return DeviceLocked(detail)
        if hr == HR_GEN_FAILURE:
            return self._gen_failure(detail)
        return EntryReadError(detail)

    def _gen_failure(self, detail: str) -> Exception:
        return EntryReadError(detail)

    # --- info / storages ------------------------------------------------------------------

    def info(self) -> DeviceInfo:
        p = self.props
        return DeviceInfo(
            uid=self.uid_hint or p.get("serial") or self.pnp_id,
            platform=self.platform,  # type: ignore[arg-type]
            manufacturer=p.get("manufacturer") or "",
            model=p.get("model") or "",
            os_version=p.get("firmware") or "",
            name=p.get("friendly_name") or p.get("model") or "",
            battery_pct=p.get("battery"),
        )

    def _storage_id(self, st: dict, index: int, fixed_seen: bool) -> str:
        removable = st["type"] in (com.STORAGE_REMOVABLE_RAM, com.STORAGE_REMOVABLE_ROM)
        if not removable and not fixed_seen:
            return "internal"
        serial = st.get("serial") or ""
        return f"sd:{serial}" if serial and len(serial) <= 16 else f"sd:{index}"

    def storages(self) -> list[Storage]:
        try:
            raw = self.dev.storages()
        except COMError as e:
            raise self._map(e, "storages") from e
        if not raw:
            raise DeviceLocked("no storages visible (phone locked?)")
        out = []
        fixed_seen = False
        for i, st in enumerate(raw):
            sid = self._storage_id(st, i, fixed_seen)
            if sid == "internal":
                fixed_seen = True
            label = st["description"] or st["name"] or ("Internal storage" if sid == "internal" else "SD card")
            self._storage_roots[sid] = st["object_id"]
            out.append(Storage(sid, label, st["capacity"], st["free"], handle=st["object_id"]))
        return out

    # --- walk ----------------------------------------------------------------------------

    def _list(self, folder_oid: str) -> list[ObjInfo]:
        cached = self._children.get(folder_oid)
        if cached is not None:
            return cached
        try:
            ids = self.dev.children(folder_oid)
            infos: list[ObjInfo] = []
            for i in range(0, len(ids), INFO_BATCH):
                infos += self.dev.infos(ids[i:i + INFO_BATCH])
        except COMError as e:
            raise self._map(e, "list") from e
        self._children[folder_oid] = infos
        return infos

    def walk(self, storage: Storage, prune: PruneFn) -> Iterator[RemoteEntry]:
        stack = [(storage.handle, "")]
        while stack:
            oid, rel = stack.pop()
            children = self._list(oid)
            for info in sorted(children, key=lambda i: (i.name.lower(), i.name)):
                child_rel = f"{rel}/{info.name}" if rel else info.name
                if info.is_folder:
                    if not prune(child_rel):
                        stack.append((info.object_id, child_rel))
                    continue
                yield RemoteEntry(storage.id, child_rel, info.size, info.modified,
                                  handle=f"{self.session}|{info.object_id}", hidden_flag=info.hidden)
            self._children.pop(oid, None)   # keep memory flat on big phones

    def _resolve(self, entry: RemoteEntry) -> str:
        handle = str(entry.handle or "")
        if handle.startswith(self.session + "|"):
            return handle.split("|", 1)[1]
        if not self._storage_roots:
            self.storages()
        oid = self._storage_roots.get(entry.storage_id)
        if oid is None:
            raise EntryVanished(f"storage {entry.storage_id} not present")
        for part in entry.path.split("/"):
            items = self._list(oid)
            # Prefer exact case match (Android allows IMG.jpg and img.jpg in one folder).
            info = next((i for i in items if i.name == part), None)
            if info is None:
                low = part.lower()
                info = next((i for i in items if i.name.lower() == low), None)
            if info is None:
                raise EntryVanished(entry.path)
            oid = info.object_id
        entry.handle = f"{self.session}|{oid}"
        return oid

    # --- read -------------------------------------------------------------------------

    def read(self, entry: RemoteEntry, sink: BinaryIO, progress: ProgressFn,
             cancel: threading.Event) -> int:
        oid = self._resolve(entry)

        def write(data: bytes) -> None:
            sink.write(data)
            progress(len(data))

        done = threading.Event()

        def watch_cancel() -> None:
            while not done.wait(0.25):
                if cancel.is_set():
                    com.com_init()
                    self.dev.cancel()
                    return

        t = threading.Thread(target=watch_cancel, name="wpd-cancel", daemon=True)
        t.start()
        try:
            n = self.dev.read_object(oid, write, cancel.is_set)
        except COMError as e:
            if cancel.is_set():
                raise ReadStalled("read cancelled") from e
            raise self._map(e, f"read {entry.path}") from e
        finally:
            done.set()
            t.join(timeout=1.0)
        if n < 0:
            raise ReadStalled("read cancelled")
        return n

    def read_head(self, entry: RemoteEntry, n: int) -> bytes:
        try:
            return self.dev.read_head(self._resolve(entry), n)
        except COMError as e:
            raise self._map(e, f"head {entry.path}") from e

    def remote_hash(self, entry: RemoteEntry, algo: str) -> str | None:
        return None

    def stat(self, entry: RemoteEntry) -> RemoteEntry | None:
        try:
            oid = self._resolve(entry)
            info = self.dev.object_info(oid)
        except EntryVanished:
            return None
        except COMError as e:
            err = self._map(e, f"stat {entry.path}")
            if isinstance(err, EntryVanished):
                return None
            raise err from e
        return entry.with_(size=info.size, mtime=info.modified)

    def delete(self, entries: list[RemoteEntry]) -> list[DeleteResult]:
        raise NotImplementedError("Phone cleanup is not enabled until Phase 0 verification")

    def close(self) -> None:
        self.dev.close()
