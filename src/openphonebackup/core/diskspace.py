"""Free space, filesystem type and the pre-start space check (plan section 9)."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

GB = 1024 ** 3
MARGIN = 1 * GB
LOW_SPACE = 1 * GB
FAT32_MAX_FILE = 4 * GB - 1
HEIC_JPG_FACTOR = 1.5


def existing_ancestor(path: Path | str) -> Path:
    p = Path(path).absolute()
    while not p.exists() and p.parent != p:
        p = p.parent
    return p


def free_bytes(path: Path | str) -> int:
    return shutil.disk_usage(existing_ancestor(path)).free


def filesystem_type(path: Path | str) -> str:
    """"NTFS", "FAT32", "exFAT", "ReFS"... ("" when unknown)."""
    if os.name != "nt":
        return ""
    import ctypes

    root = os.path.splitdrive(str(existing_ancestor(path)))[0]
    if not root:
        return ""
    root = root.rstrip("\\") + "\\"
    fs = ctypes.create_unicode_buffer(64)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(root, None, 0, None, None, None, fs, len(fs))
    return fs.value if ok else ""


def is_fat32(path: Path | str) -> bool:
    return filesystem_type(path).upper() in ("FAT32", "FAT")


@dataclass(frozen=True)
class SpaceCheck:
    needed: int
    free: int
    fat32: bool
    too_big_for_fat32: int   # files that will be skipped

    @property
    def ok(self) -> bool:
        return self.free >= self.needed


def check_space(target: Path | str, selected_bytes: int, heic_bytes: int, make_jpgs: bool,
                big_files: int = 0) -> SpaceCheck:
    needed = selected_bytes + MARGIN
    if make_jpgs:
        needed += int(heic_bytes * HEIC_JPG_FACTOR)
    fat = is_fat32(target)
    return SpaceCheck(needed=needed, free=free_bytes(target), fat32=fat,
                      too_big_for_fat32=big_files if fat else 0)


def human(n: int | float | None) -> str:
    if n is None:
        return "?"
    n = float(n)
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            if unit == "bytes":
                return f"{int(n)} bytes"
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"
