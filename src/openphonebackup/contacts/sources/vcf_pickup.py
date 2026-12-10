"""Android without USB debugging: pick up a .vcf the customer exported on the phone.

The operator is told to use Contacts > Export to internal storage; we look for the newest
.vcf in the storage root, Download/ and Documents/ (works over MTP and ADB).
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from ...backends.base import DeviceBackend, RemoteEntry
from ..vcard_read import parse_vcards

log = logging.getLogger(__name__)

PICKUP_FOLDERS = {"", "download", "documents"}


def find_newest_vcf(backend: DeviceBackend) -> RemoteEntry | None:
    best: RemoteEntry | None = None

    def prune(folder: str) -> bool:
        return folder.lower() not in PICKUP_FOLDERS

    for storage in backend.storages():
        for entry in backend.walk(storage, prune):
            if entry.parent.lower() not in PICKUP_FOLDERS or not entry.name.lower().endswith(".vcf"):
                continue
            if entry.size == 0:
                continue
            if best is None or (entry.mtime is not None and (best.mtime is None or entry.mtime > best.mtime)):
                best = entry
    return best


def pickup(backend: DeviceBackend, dest_dir: Path):
    """Copy the newest .vcf into dest_dir and parse it. Returns (contacts, entry, errors)
    or (None, None, []) when none is found."""
    entry = find_newest_vcf(backend)
    if entry is None:
        return None, None, []
    dest_dir.mkdir(parents=True, exist_ok=True)
    local = dest_dir / "original-from-phone.vcf"
    with open(local, "wb") as f:
        backend.read(entry, f, lambda n: None, threading.Event())
    raw = local.read_bytes()
    text = raw.decode("utf-8-sig", "replace")
    contacts, errors = parse_vcards(text)
    log.info("vCard pickup: %s -> %d contacts", entry.path, len(contacts))
    return contacts, entry, errors
