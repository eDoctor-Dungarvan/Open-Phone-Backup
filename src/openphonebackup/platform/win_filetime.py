"""Set a PC file's Created and Modified times (plan section 11.1)."""

from __future__ import annotations

import os
from datetime import datetime

from ..core.naming import long_path

_EPOCH_AS_FILETIME = 116444736000000000


def _filetime(dt: datetime) -> int:
    return _EPOCH_AS_FILETIME + int(round(dt.timestamp() * 10_000_000))


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _CreateFileW = _k32.CreateFileW
    _CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                             wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _CreateFileW.restype = wintypes.HANDLE
    _SetFileTime = _k32.SetFileTime
    _SetFileTime.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    _SetFileTime.restype = wintypes.BOOL
    _CloseHandle = _k32.CloseHandle
    _CloseHandle.argtypes = [wintypes.HANDLE]
    _INVALID = wintypes.HANDLE(-1).value

    FILE_WRITE_ATTRIBUTES = 0x0100
    SHARE_ALL = 0x1 | 0x2 | 0x4
    OPEN_EXISTING = 3
    FILE_FLAG_BACKUP_SEMANTICS = 0x02000000

    def set_times(path: str | os.PathLike[str], when: datetime) -> None:
        ft = ctypes.c_ulonglong(_filetime(when))
        h = _CreateFileW(long_path(path), FILE_WRITE_ATTRIBUTES, SHARE_ALL, None, OPEN_EXISTING,
                         FILE_FLAG_BACKUP_SEMANTICS, None)
        if h in (None, _INVALID):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not _SetFileTime(h, ctypes.byref(ft), None, ctypes.byref(ft)):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            _CloseHandle(h)

else:  # tests on non-Windows: only the modified time can be set

    def set_times(path: str | os.PathLike[str], when: datetime) -> None:
        ts = when.timestamp()
        os.utime(path, (ts, ts))
