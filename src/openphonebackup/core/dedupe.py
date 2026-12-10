"""Hashing while streaming, and duplicate detection (plan section 8).

Duplicate = same size AND same SHA-256 as a file already copied in this job. Files that
belong to a Live Photo / AAE / edited-render group are never skipped as duplicates, so a
group is never split.
"""

from __future__ import annotations

import hashlib
import os
from typing import BinaryIO

from .naming import long_path


class HashingSink:
    """File-like sink that hashes everything written to it (SHA-256, optionally MD5)."""

    def __init__(self, f: BinaryIO, md5: bool = False):
        self._f = f
        self.sha256 = hashlib.sha256()
        self.md5 = hashlib.md5() if md5 else None
        self.written = 0

    def write(self, data: bytes) -> int:
        self._f.write(data)
        self.sha256.update(data)
        if self.md5 is not None:
            self.md5.update(data)
        self.written += len(data)
        return len(data)

    def flush(self) -> None:
        self._f.flush()


class NullHashingSink(HashingSink):
    """Hashes without storing (MTP re-read check)."""

    def __init__(self) -> None:
        self.sha256 = hashlib.sha256()
        self.md5 = None
        self.written = 0

    def write(self, data: bytes) -> int:
        self.sha256.update(data)
        self.written += len(data)
        return len(data)

    def flush(self) -> None:
        pass


def hash_file(path: str | os.PathLike[str], algo: str = "sha256", chunk: int = 1 << 20) -> str:
    h = hashlib.new(algo)
    with open(long_path(path), "rb") as f:
        while True:
            block = f.read(chunk)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def is_group_member(row) -> bool:
    return row["group_id"] is not None
