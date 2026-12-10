"""WPD device access: enumerate devices, walk objects, read streams.

Everything here must run in one thread per WpdDevice (call com.com_init() first).
"""

from __future__ import annotations

import ctypes
import logging
import threading
from ctypes import POINTER, byref, c_ulong, c_ushort, c_wchar_p, cast
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

import comtypes
from comtypes import COMError, GUID

from . import com
from .com import api

log = logging.getLogger(__name__)

# HRESULTs we map (see map_com_error)
HR_GEN_FAILURE = 0x8007001F          # "A device attached to the system is not functioning"
HR_NOT_READY = 0x80070015
HR_BUSY = 0x800700AA
HR_SEM_TIMEOUT = 0x80070079
HR_DEVICE_NOT_CONNECTED = 0x8007048F
HR_NO_SUCH_DEVICE = 0x800701B1
HR_NOT_FOUND = 0x80070490
HR_FILE_NOT_FOUND = 0x80070002
HR_PATH_NOT_FOUND = 0x80070003
HR_ACCESS_DENIED = 0x80070005
HR_INVALID_HANDLE = 0x80070006
HR_IO_DEVICE = 0x8007045D
HR_CRC = 0x80070017
HR_WPD_DEVICE_NOT_OPEN = 0x80042002
HR_NOINTERFACE = 0x80004002
HR_NOTIMPL = 0x80004001

GONE_HRESULTS = {HR_DEVICE_NOT_CONNECTED, HR_NO_SUCH_DEVICE, HR_WPD_DEVICE_NOT_OPEN,
                 HR_INVALID_HANDLE, HR_NOT_READY}
VANISHED_HRESULTS = {HR_NOT_FOUND, HR_FILE_NOT_FOUND, HR_PATH_NOT_FOUND}
STALL_HRESULTS = {HR_SEM_TIMEOUT, HR_BUSY}


def hresult(e: COMError) -> int:
    return e.hresult & 0xFFFFFFFF


_OLE_EPOCH = datetime(1899, 12, 30)


def decode_date(value) -> datetime | None:
    """WPD dates: VT_DATE, VT_FILETIME or "YYYY/MM/DD:HH:MM:SS" strings.

    VT_DATE is local time computed with the PC's *current* UTC offset (Windows'
    FileTimeToLocalFileTime behaviour, checked on a WPD storage volume: a May file read in
    October was off by one hour with a DST-aware conversion). So undo it with today's offset.
    """
    try:
        if isinstance(value, tuple):
            kind, raw = value
            if kind == "oadate":
                if raw <= 0:
                    return None
                offset = datetime.now().astimezone().utcoffset() or timedelta(0)
                return (_OLE_EPOCH + timedelta(days=raw) - offset).replace(tzinfo=timezone.utc)
            if kind == "filetime":
                if raw <= 0:
                    return None
                return datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=raw // 10)
        if isinstance(value, str):
            for fmt in ("%Y/%m/%d:%H:%M:%S.%f", "%Y/%m/%d:%H:%M:%S", "%Y%m%dT%H%M%S"):
                try:
                    return datetime.strptime(value.strip(), fmt).astimezone(timezone.utc)
                except ValueError:
                    continue
    except (OverflowError, OSError, ValueError):
        return None
    return None


@dataclass
class WpdDeviceSummary:
    pnp_id: str
    friendly_name: str
    manufacturer: str
    description: str


@dataclass
class ObjInfo:
    object_id: str
    name: str
    is_folder: bool
    size: int
    modified: datetime | None
    hidden: bool
    content_type: str


_OBJ_KEYS = [com.WPD_OBJECT_ID, com.WPD_OBJECT_PARENT_ID, com.WPD_OBJECT_NAME,
             com.WPD_OBJECT_ORIGINAL_FILE_NAME, com.WPD_OBJECT_CONTENT_TYPE, com.WPD_OBJECT_SIZE,
             com.WPD_OBJECT_DATE_MODIFIED, com.WPD_OBJECT_ISHIDDEN]


class WpdManager:
    def __init__(self) -> None:
        com.com_init()
        self.mgr = com.create(api.PortableDeviceManager, api.IPortableDeviceManager)

    def refresh(self) -> None:
        try:
            self.mgr.RefreshDeviceList()
        except COMError as e:
            log.debug("RefreshDeviceList: %s", e)

    def device_ids(self) -> list[str]:
        cnt = c_ulong(0)
        self.mgr._IPortableDeviceManager__com_GetDevices(None, byref(cnt))
        if not cnt.value:
            return []
        arr = (c_wchar_p * cnt.value)()
        self.mgr._IPortableDeviceManager__com_GetDevices(cast(arr, POINTER(c_wchar_p)), byref(cnt))
        ids = [arr[i] for i in range(cnt.value)]
        for i in range(cnt.value):
            com.task_free(cast(arr, POINTER(ctypes.c_void_p))[i])
        return ids

    def _str(self, fn: str, pnp: str) -> str:
        n = c_ulong(0)
        meth = getattr(self.mgr, "_IPortableDeviceManager__com_" + fn)
        try:
            meth(pnp, None, byref(n))
            if not n.value:
                return ""
            buf = ctypes.create_unicode_buffer(n.value)
            meth(pnp, cast(buf, POINTER(c_ushort)), byref(n))
            return buf.value
        except (COMError, OSError):
            return ""

    def summaries(self) -> list[WpdDeviceSummary]:
        self.refresh()
        out = []
        for pnp in self.device_ids():
            out.append(WpdDeviceSummary(pnp, self._str("GetDeviceFriendlyName", pnp),
                                        self._str("GetDeviceManufacturer", pnp),
                                        self._str("GetDeviceDescription", pnp)))
        return out


class WpdDevice:
    """An opened WPD device. Read-only unless write=True (only the Phase 0 spike asks)."""

    def __init__(self, pnp_id: str, write: bool = False):
        com.com_init()
        self.pnp_id = pnp_id
        self.dev = com.create(api.PortableDeviceFTM, api.IPortableDevice)
        info = com.new_values()
        info.SetStringValue(com.WPD_CLIENT_NAME, "OpenPhoneBackup")
        info.SetUnsignedIntegerValue(com.WPD_CLIENT_MAJOR_VERSION, 1)
        info.SetUnsignedIntegerValue(com.WPD_CLIENT_MINOR_VERSION, 0)
        info.SetUnsignedIntegerValue(com.WPD_CLIENT_REVISION, 0)
        info.SetUnsignedIntegerValue(com.WPD_CLIENT_SECURITY_QUALITY_OF_SERVICE, com.SECURITY_IMPERSONATION)
        access = com.GENERIC_READ | (com.GENERIC_WRITE if write else 0)
        info.SetUnsignedIntegerValue(com.WPD_CLIENT_DESIRED_ACCESS, access)
        self.dev.Open(pnp_id, info)
        self.content = self.dev.Content()
        self.props = self.content.Properties()
        self.resources = self.content.Transfer()
        self._bulk = None
        self._bulk_checked = False
        self._keys = com.new_keys(_OBJ_KEYS)

    def close(self) -> None:
        try:
            self.dev.Close()
        except COMError:
            pass

    def cancel(self) -> None:
        """Ask WPD to cancel any in-flight blocking operation (e.g. hung RemoteRead)."""
        try:
            self.dev.Cancel()
        except Exception:
            pass

    # --- properties ----------------------------------------------------------------------

    def values(self, object_id: str, keys: list) -> object:
        return self.props.GetValues(object_id, com.new_keys(keys))

    @staticmethod
    def get_str(values, key) -> str | None:
        try:
            return values.GetStringValue(key)
        except COMError:
            return None

    @staticmethod
    def get_u32(values, key) -> int | None:
        try:
            return int(values.GetUnsignedIntegerValue(key))
        except COMError:
            return None

    @staticmethod
    def get_u64(values, key) -> int | None:
        try:
            return int(values.GetUnsignedLargeIntegerValue(key))
        except COMError:
            return None

    @staticmethod
    def get_bool(values, key) -> bool | None:
        try:
            return bool(values.GetBoolValue(key))
        except COMError:
            return None

    @staticmethod
    def get_guid(values, key) -> str | None:
        try:
            return str(values.GetGuidValue(key)).upper()
        except COMError:
            return None

    @staticmethod
    def get_any(values, key):
        try:
            pv = values.GetValue(key)
        except COMError:
            return None
        try:
            return com.pv_to_python(pv)
        finally:
            com.prop_clear(pv)

    def device_properties(self) -> dict:
        v = self.values(com.DEVICE_OBJECT_ID, [
            com.WPD_DEVICE_MANUFACTURER, com.WPD_DEVICE_MODEL, com.WPD_DEVICE_SERIAL_NUMBER,
            com.WPD_DEVICE_FIRMWARE_VERSION, com.WPD_DEVICE_POWER_LEVEL, com.WPD_DEVICE_PROTOCOL,
            com.WPD_DEVICE_FRIENDLY_NAME, com.WPD_DEVICE_TYPE])
        return {
            "manufacturer": self.get_str(v, com.WPD_DEVICE_MANUFACTURER) or "",
            "model": self.get_str(v, com.WPD_DEVICE_MODEL) or "",
            "serial": self.get_str(v, com.WPD_DEVICE_SERIAL_NUMBER) or "",
            "firmware": self.get_str(v, com.WPD_DEVICE_FIRMWARE_VERSION) or "",
            "battery": self.get_u32(v, com.WPD_DEVICE_POWER_LEVEL),
            "protocol": self.get_str(v, com.WPD_DEVICE_PROTOCOL) or "",
            "friendly_name": self.get_str(v, com.WPD_DEVICE_FRIENDLY_NAME) or "",
            "device_type": self.get_u32(v, com.WPD_DEVICE_TYPE),
        }

    # --- objects --------------------------------------------------------------------------

    def children(self, object_id: str) -> list[str]:
        enum = self.content.EnumObjects(0, object_id, None)
        ids: list[str] = []
        while True:
            batch = com.enum_next(enum)
            if not batch:
                return ids
            ids.extend(batch)

    def storages(self) -> list[dict]:
        out = []
        for oid in self.children(com.DEVICE_OBJECT_ID):
            v = self.values(oid, [com.WPD_OBJECT_CONTENT_TYPE, com.WPD_FUNCTIONAL_OBJECT_CATEGORY,
                                  com.WPD_OBJECT_NAME, com.WPD_STORAGE_DESCRIPTION,
                                  com.WPD_STORAGE_CAPACITY, com.WPD_STORAGE_FREE_SPACE_IN_BYTES,
                                  com.WPD_STORAGE_TYPE, com.WPD_STORAGE_SERIAL_NUMBER,
                                  com.WPD_STORAGE_FILE_SYSTEM_TYPE])
            cat = self.get_guid(v, com.WPD_FUNCTIONAL_OBJECT_CATEGORY)
            if cat != str(com.WPD_FUNCTIONAL_CATEGORY_STORAGE).upper():
                continue
            out.append({
                "object_id": oid,
                "name": self.get_str(v, com.WPD_OBJECT_NAME) or "",
                "description": self.get_str(v, com.WPD_STORAGE_DESCRIPTION) or "",
                "capacity": self.get_u64(v, com.WPD_STORAGE_CAPACITY),
                "free": self.get_u64(v, com.WPD_STORAGE_FREE_SPACE_IN_BYTES),
                "type": self.get_u32(v, com.WPD_STORAGE_TYPE),
                "serial": self.get_str(v, com.WPD_STORAGE_SERIAL_NUMBER) or "",
                "filesystem": self.get_str(v, com.WPD_STORAGE_FILE_SYSTEM_TYPE) or "",
            })
        return out

    def _info_from_values(self, v, object_id: str | None = None) -> ObjInfo:
        oid = object_id or self.get_str(v, com.WPD_OBJECT_ID) or ""
        ctype = self.get_guid(v, com.WPD_OBJECT_CONTENT_TYPE) or ""
        is_folder = ctype in (str(com.WPD_CONTENT_TYPE_FOLDER).upper(),
                              str(com.WPD_CONTENT_TYPE_FUNCTIONAL_OBJECT).upper())
        name = self.get_str(v, com.WPD_OBJECT_ORIGINAL_FILE_NAME) or self.get_str(v, com.WPD_OBJECT_NAME) or oid
        return ObjInfo(
            object_id=oid, name=name, is_folder=is_folder,
            size=self.get_u64(v, com.WPD_OBJECT_SIZE) or 0,
            modified=decode_date(self.get_any(v, com.WPD_OBJECT_DATE_MODIFIED)),
            hidden=bool(self.get_bool(v, com.WPD_OBJECT_ISHIDDEN)),
            content_type=ctype,
        )

    def object_info(self, object_id: str) -> ObjInfo:
        return self._info_from_values(self.props.GetValues(object_id, self._keys), object_id)

    def bulk_supported(self) -> bool:
        if not self._bulk_checked:
            self._bulk_checked = True
            try:
                self._bulk = self.props.QueryInterface(com.IPortableDevicePropertiesBulk)
            except COMError as e:
                log.info("WPD bulk properties not supported (%s)", e)
                self._bulk = None
        return self._bulk is not None

    def infos(self, object_ids: list[str], timeout: float = 120.0) -> list[ObjInfo]:
        """Properties of many objects: one bulk request when supported, else one by one."""
        if not object_ids:
            return []
        if self.bulk_supported():
            try:
                return self._bulk_infos(object_ids, timeout)
            except (COMError, TimeoutError) as e:
                log.info("bulk property read failed, falling back: %s", e)
                self._bulk = None
        return [self.object_info(oid) for oid in object_ids]

    def _bulk_infos(self, object_ids: list[str], timeout: float) -> list[ObjInfo]:
        results: dict[str, ObjInfo] = {}
        done = threading.Event()
        status = {"hr": 0}
        owner = self

        class Callback(comtypes.COMObject):
            _com_interfaces_ = [com.IPortableDevicePropertiesBulkCallback]

            def IPortableDevicePropertiesBulkCallback_OnStart(self, this, ctx):
                return 0

            def IPortableDevicePropertiesBulkCallback_OnProgress(self, this, ctx, coll):
                try:
                    n = com.count_of(coll)
                    for i in range(n):
                        v = coll.GetAt(i)
                        info = owner._info_from_values(v)
                        results[info.object_id] = info
                except Exception:
                    log.exception("bulk OnProgress")
                return 0

            def IPortableDevicePropertiesBulkCallback_OnEnd(self, this, ctx, hr):
                status["hr"] = hr
                done.set()
                return 0

        cb = Callback()
        ids = com.new_propvariant_collection(object_ids)
        ctx = self._bulk.QueueGetValuesByObjectList(ids, self._keys, cb)
        self._bulk.Start(byref(ctx))
        if not done.wait(timeout):
            try:
                self._bulk.Cancel(byref(ctx))
            except COMError:
                pass
            raise TimeoutError("bulk property read timed out")
        if status["hr"] and status["hr"] & 0x80000000:
            raise COMError(status["hr"], "bulk read failed", None)
        missing = [oid for oid in object_ids if oid not in results]
        for oid in missing:   # some drivers skip objects in bulk mode
            results[oid] = self.object_info(oid)
        return [results[oid] for oid in object_ids]

    # --- data -----------------------------------------------------------------------------

    def open_stream(self, object_id: str):
        optimal, stream = self.resources.GetStream(object_id, com.WPD_RESOURCE_DEFAULT, com.STGM_READ, 0)
        return stream, int(optimal or 0)

    def read_object(self, object_id: str, write: Callable[[bytes], object],
                    should_stop: Callable[[], bool], chunk_hint: int = 512 * 1024) -> int:
        stream, optimal = self.open_stream(object_id)
        # Cap chunk size so cancellation / stall detection stays responsive over USB 2.0.
        size = min(optimal, chunk_hint) if optimal > 0 else chunk_hint
        total = 0
        while True:
            if should_stop():
                return -1
            buf, n = stream.RemoteRead(size)
            if not n:
                return total
            write(ctypes.string_at(buf, n))
            total += n

    def read_head(self, object_id: str, n: int) -> bytes:
        stream, _ = self.open_stream(object_id)
        buf, got = stream.RemoteRead(n)
        return ctypes.string_at(buf, got)

    def delete_objects(self, object_ids: list[str]) -> None:
        """Permanent delete, no recursion (files only). Used ONLY by the Phase 0 spike on
        its own test files. Requires the device to be opened with write=True."""
        coll = com.new_propvariant_collection(object_ids)
        self.content._IPortableDeviceContent__com_Delete(0, coll, None)

    def guid_str(self, g: GUID) -> str:
        return str(g).upper()
