"""iPhone over AFC using pymobiledevice3. READ-ONLY (plan section 6.3).

pymobiledevice3 (v11) is asyncio-based: the backend runs a private event loop in its
own thread and every call is submitted to it, so any worker thread can use the backend.

All device access goes through _ReadOnlyAfc, which exposes only list, stat and read.
This module must never contain a write, rename or delete call
(tests/unit/test_readonly_guard.py).

License: pymobiledevice3 is GPL-3.0-or-later (see README).
UNVERIFIED on real iPhones until docs/phase0-findings.md says otherwise.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import threading
from datetime import timezone
from typing import Any, BinaryIO, Coroutine, Iterator

from pymobiledevice3 import exceptions as X
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.afc import AfcService

from .. import messages
from .base import (
    STALL_SECONDS, BackendCaps, DeleteResult, DeviceGone, DeviceInfo, DeviceLocked,
    EntryReadError, EntryVanished, NotAuthorized, ProgressFn, PruneFn, ReadStalled,
    RemoteEntry, Storage, check_cancel,
)

log = logging.getLogger(__name__)

STORAGE_ID = "afc"
WALK_ROOTS = ("DCIM", "PhotoData/Mutations/DCIM")
READ_CHUNK = 1024 * 1024
STAT_BATCH = 32


class _Loop:
    """A private asyncio loop in a daemon thread."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name="afc-loop", daemon=True)
        self.thread.start()

    def run(self, coro: Coroutine[Any, Any, Any], timeout: float | None = None) -> Any:
        fut = asyncio.run_coroutine_threadsafe(coro, self.loop)
        try:
            return fut.result(timeout)
        except concurrent.futures.TimeoutError:
            fut.cancel()
            raise

    def stop(self) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=5)


class _ReadOnlyAfc:
    """The only door to the iPhone's file system: list, stat and read."""

    def __init__(self, afc: AfcService):
        self.__afc = afc

    async def listdir(self, path: str) -> list[str]:
        return await self.__afc.listdir(path)

    async def stat(self, path: str) -> dict:
        return await self.__afc.stat(path)

    async def device_info(self) -> dict:
        return await self.__afc.get_device_info()

    async def open_for_reading(self, path: str) -> int:
        return await self.__afc.fopen(path, "r")

    async def read(self, handle: int, n: int) -> bytes:
        return await self.__afc.fread(handle, n)

    async def release(self, handle: int) -> None:
        await self.__afc.fclose(handle)

    async def disconnect(self) -> None:
        await self.__afc.__aexit__(None, None, None)


def map_error(e: BaseException, what: str = "") -> Exception:
    detail = f"{what}: {type(e).__name__}: {e}"
    if isinstance(e, X.AfcFileNotFoundError):
        return EntryVanished(detail)
    if isinstance(e, (X.PasswordRequiredError, X.PasscodeRequiredError)):
        return DeviceLocked(messages.plain(messages.IPHONE_LOCKED), detail=detail)
    if isinstance(e, (X.NotPairedError, X.PairingDialogResponsePendingError, X.UserDeniedPairingError,
                      X.InvalidHostIDError, X.NotTrustedError, X.PairingError, X.FatalPairingError)):
        return NotAuthorized(messages.plain(messages.IPHONE_NOT_TRUSTED), detail=detail)
    if isinstance(e, (asyncio.TimeoutError, TimeoutError, concurrent.futures.TimeoutError)):
        return ReadStalled(detail)
    if isinstance(e, (X.NoDeviceConnectedError, X.DeviceNotFoundError, X.ConnectionTerminatedError,
                      X.MuxException, X.ConnectionFailedError, ConnectionError, BrokenPipeError)):
        return DeviceGone(detail)
    if isinstance(e, X.LockdownError) and "password" in str(e).lower():
        return DeviceLocked(messages.plain(messages.IPHONE_LOCKED), detail=detail)
    if isinstance(e, X.AfcException):
        if "password" in str(e).lower() or "protected" in str(e).lower():
            return DeviceLocked(messages.plain(messages.IPHONE_LOCKED), detail=detail)
        return EntryReadError(detail)
    if isinstance(e, OSError):
        return DeviceGone(detail)
    return EntryReadError(detail)


class IosAfcBackend:
    kind = "afc"
    caps = BackendCaps(can_delete=False, can_remote_hash=False, accurate_mtime=True,
                       sees_raw_filesystem=False)

    def __init__(self, udid: str, pair_timeout: float | None = 1.0, timeout: float = STALL_SECONDS):
        self.udid = udid
        self.timeout = timeout
        self._loop = _Loop()
        self._lockdown = None
        self._afc: _ReadOnlyAfc | None = None
        try:
            self._call(self._connect(pair_timeout), "connect", timeout=60)
        except BaseException:
            self._loop.stop()
            raise

    async def _connect(self, pair_timeout: float | None) -> None:
        self._lockdown = await create_using_usbmux(serial=self.udid, autopair=True, pair_timeout=pair_timeout)
        afc = AfcService(self._lockdown)
        await afc.__aenter__()
        self._afc = _ReadOnlyAfc(afc)

    def _call(self, coro: Coroutine[Any, Any, Any], what: str, timeout: float | None = None) -> Any:
        try:
            return self._loop.run(coro, timeout if timeout is not None else self.timeout)
        except (DeviceGone, DeviceLocked, NotAuthorized, ReadStalled, EntryVanished, EntryReadError):
            raise
        except Exception as e:
            raise map_error(e, what) from e

    # --- info ---------------------------------------------------------------------------

    def _value(self, domain: str | None, key: str | None) -> Any:
        async def get():
            return await self._lockdown.get_value(domain=domain, key=key)
        try:
            return self._call(get(), f"get_value {domain}/{key}")
        except Exception as e:
            log.debug("lockdown value %s/%s unavailable: %s", domain, key, e)
            return None

    def info(self) -> DeviceInfo:
        lv = self._lockdown.all_values
        return DeviceInfo(
            uid=self.udid, platform="ios", manufacturer="Apple",
            model=self._lockdown.display_name or lv.get("ProductType", "iPhone"),
            os_version="iOS " + str(lv.get("ProductVersion", "?")),
            name=str(lv.get("DeviceName", "iPhone")),
            battery_pct=self.battery(),
        )

    def battery(self) -> int | None:
        v = self._value("com.apple.mobile.battery", "BatteryCurrentCapacity")
        return int(v) if isinstance(v, int) else None

    def storages(self) -> list[Storage]:
        total = free = None
        try:
            di = self._call(self._afc.device_info(), "device info")
            total, free = int(di.get("FSTotalBytes", 0)) or None, int(di.get("FSFreeBytes", 0)) or None
        except (EntryReadError, ReadStalled) as e:
            log.info("AFC device info unavailable: %s", e)
        return [Storage(STORAGE_ID, "iPhone photos", total, free, handle="/")]

    # --- walk ---------------------------------------------------------------------------

    def walk(self, storage: Storage, prune: PruneFn) -> Iterator[RemoteEntry]:
        for root in WALK_ROOTS:
            yield from self._walk_root(storage.id, root, prune)

    def _walk_root(self, sid: str, root: str, prune: PruneFn) -> Iterator[RemoteEntry]:
        stack = [root]
        while stack:
            folder = stack.pop()
            try:
                names = self._call(self._afc.listdir(folder), f"listdir {folder}")
            except EntryVanished:
                continue
            paths = [f"{folder}/{n}" for n in sorted(names)]
            for i in range(0, len(paths), STAT_BATCH):
                batch = paths[i:i + STAT_BATCH]
                stats = self._call(self._stat_many(batch), f"stat {folder}")
                for path, st in zip(batch, stats):
                    if st is None:
                        continue
                    if st.get("st_ifmt") == "S_IFDIR":
                        if not prune(path):
                            stack.append(path)
                    elif st.get("st_ifmt") == "S_IFREG":
                        yield self._entry(sid, path, st)

    async def _stat_many(self, paths: list[str]) -> list[dict | None]:
        async def one(p: str):
            try:
                return await self._afc.stat(p)
            except X.AfcFileNotFoundError:
                return None
        return list(await asyncio.gather(*(one(p) for p in paths)))

    @staticmethod
    def _entry(sid: str, path: str, st: dict) -> RemoteEntry:
        mtime = st.get("st_mtime")
        if mtime is not None:
            mtime = mtime.astimezone(timezone.utc)
        name = path.rsplit("/", 1)[-1]
        return RemoteEntry(sid, path, int(st.get("st_size", 0)), mtime, handle=path,
                           hidden_flag=name.startswith("."))

    # --- read ---------------------------------------------------------------------------

    def read(self, entry: RemoteEntry, sink: BinaryIO, progress: ProgressFn,
             cancel: threading.Event) -> int:
        path = entry.handle or entry.path
        handle = self._call(self._afc.open_for_reading(path), f"open {path}")
        total = 0
        try:
            while True:
                check_cancel(cancel)
                try:
                    data = self._call(self._afc.read(handle, READ_CHUNK), f"read {path}")
                except EntryReadError:
                    # pymobiledevice3 never reads past the stat size itself; if an iOS
                    # version reports an error there, all expected bytes are already in.
                    if entry.size and total >= entry.size:
                        return total
                    raise
                if not data:
                    return total
                sink.write(data)
                total += len(data)
                progress(len(data))
        finally:
            try:
                self._call(self._afc.release(handle), f"release {path}", timeout=10)
            except Exception as e:
                log.debug("AFC handle release failed: %s", e)

    def read_head(self, entry: RemoteEntry, n: int) -> bytes:
        path = entry.handle or entry.path
        handle = self._call(self._afc.open_for_reading(path), f"open {path}")
        try:
            return self._call(self._afc.read(handle, n), f"head {path}")
        finally:
            try:
                self._call(self._afc.release(handle), f"release {path}", timeout=10)
            except Exception as e:
                log.debug("AFC handle release failed: %s", e)

    def remote_hash(self, entry: RemoteEntry, algo: str) -> str | None:
        return None

    def stat(self, entry: RemoteEntry) -> RemoteEntry | None:
        try:
            st = self._call(self._afc.stat(entry.handle or entry.path), f"stat {entry.path}")
        except EntryVanished:
            return None
        return self._entry(entry.storage_id, entry.path, st).with_(handle=entry.handle)

    # --- notices -------------------------------------------------------------------------

    def scan_notices(self) -> list[tuple[str, str]]:
        return [("ios_not_available", messages.IPHONE_NOT_AVAILABLE_OVER_USB)]

    def delete(self, entries: list[RemoteEntry]) -> list[DeleteResult]:
        raise PermissionError("iPhone backends are read-only")

    def close(self) -> None:
        try:
            if self._afc is not None:
                self._call(self._afc.disconnect(), "disconnect", timeout=10)
            if self._lockdown is not None:
                self._call(self._lockdown.close(), "lockdown close", timeout=10)
        except Exception as e:
            log.debug("AFC close: %s", e)
        finally:
            self._loop.stop()


def list_udids() -> list[tuple[str, str]]:
    """[(udid, connection_type)] from usbmux. Raises if usbmuxd isn't reachable."""
    from pymobiledevice3 import usbmux

    async def go():
        return [(d.serial, d.connection_type) for d in await usbmux.list_devices()]

    return asyncio.run(go())


def probe(udid: str, pair_timeout: float = 0.5, autopair: bool = True) -> str:
    """Quick status for the DeviceWatcher: "ready" | "not_trusted" | "locked" | "gone"."""

    async def go():
        ld = await create_using_usbmux(serial=udid, autopair=autopair, pair_timeout=pair_timeout)
        await ld.close()

    try:
        asyncio.run(go())
        return "ready"
    except Exception as e:
        err = map_error(e, "probe")
        if isinstance(err, NotAuthorized):
            return "not_trusted"
        if isinstance(err, DeviceLocked):
            return "locked"
        if isinstance(err, DeviceGone):
            return "gone"
        log.info("iPhone probe: %s", e)
        return "error"
