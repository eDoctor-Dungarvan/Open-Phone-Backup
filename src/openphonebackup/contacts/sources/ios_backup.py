"""iPhone contacts through a local backup (plan section 12A.3).

Contacts are not in the AFC media area; the only USB route is a local backup. We start a
backup that KEEPS only the AddressBook files (pymobiledevice3 drains everything else
without storing it), extract AddressBook.sqlitedb, read it, and delete the temporary
backup (it holds the customer's data).

Since iOS 15.7.1 / 16.1 the iPhone asks for its passcode when a local backup starts.

Read-only guard: this module may only START a backup. It must not call restore, erase,
encryption or password functions (tests/unit/test_readonly_guard.py).

[VERIFY in Phase 0: passcode prompt behaviour, decrypting with the backup password,
whether filtered backups really skip storing Camera Roll files, time taken.]
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ...backends.base import DeviceGone, NotAuthorized
from ...backends.ios_afc import map_error
from ...core.diskspace import GB, free_bytes
from ..addressbook import read_addressbook
from ..model import Contact

log = logging.getLogger(__name__)

DOMAIN = "HomeDomain"
AB_FILES = ["Library/AddressBook/AddressBook.sqlitedb",
            "Library/AddressBook/AddressBook.sqlitedb-wal",
            "Library/AddressBook/AddressBook.sqlitedb-shm",
            "Library/AddressBook/AddressBookImages.sqlitedb",
            "Library/AddressBook/AddressBookImages.sqlitedb-wal",
            "Library/AddressBook/AddressBookImages.sqlitedb-shm"]
TEMP_SPACE_NEEDED = 2 * GB     # Manifest.db + kept files; everything else is discarded
PASSCODE_TIMEOUT = 120.0


class EncryptedBackupNoPassword(Exception):
    pass


class WrongBackupPassword(Exception):
    pass


class PasscodeTimeout(Exception):
    pass


class ContactsCancelled(Exception):
    pass


class NotEnoughSpace(Exception):
    def __init__(self, need: int, free: int):
        super().__init__(f"need {need}, free {free}")
        self.need = need
        self.free = free


@dataclass
class IosContactsResult:
    contacts: list[Contact]
    method: str
    encrypted: bool
    seconds: float


def _filter():
    from pymobiledevice3.services.mobilebackup2 import BackupSelectionRule, Mobilebackup2Service

    rules = [BackupSelectionRule(DOMAIN, p) for p in AB_FILES]
    return Mobilebackup2Service.selection_filter_callback(rules)


async def _lockdown(udid: str):
    from pymobiledevice3.lockdown import create_using_usbmux

    return await create_using_usbmux(serial=udid, autopair=True, pair_timeout=1.0)


def backup_will_encrypt(udid: str) -> bool:
    """True if the iPhone encrypts local backups (needs the customer's backup password)."""
    from pymobiledevice3.services.mobilebackup2 import Mobilebackup2Service

    async def go():
        ld = await _lockdown(udid)
        try:
            return await Mobilebackup2Service(ld).get_will_encrypt()
        finally:
            await ld.close()

    try:
        return asyncio.run(go())
    except Exception as e:
        raise map_error(e, "backup encryption check") from e


def estimate(udid: str) -> dict:
    """Used storage on the phone (backup time grows with it)."""
    async def go():
        ld = await _lockdown(udid)
        try:
            return await ld.get_value(domain="com.apple.disk_usage")
        finally:
            await ld.close()

    try:
        usage = asyncio.run(go()) or {}
    except Exception as e:
        log.info("disk usage unavailable: %s", e)
        usage = {}
    cap = usage.get("TotalDataCapacity") or 0
    avail = usage.get("TotalDataAvailable") or 0
    used = max(0, cap - avail)
    return {"used_bytes": used, "minutes": max(1, int(used / (25 * 1024 * 1024) / 60))}


class IosContactsBackup:
    def __init__(self, udid: str, temp_root: Path, password: str | None = None,
                 passcode_timeout: float = PASSCODE_TIMEOUT,
                 progress: Callable[[float], None] | None = None,
                 on_passcode_needed: Callable[[], None] | None = None,
                 cancel: threading.Event | None = None):
        self.udid = udid
        self.temp_root = Path(temp_root)
        self.password = password or ""
        self.passcode_timeout = passcode_timeout
        self.progress = progress or (lambda pct: None)
        self.on_passcode_needed = on_passcode_needed or (lambda: None)
        self.cancel = cancel or threading.Event()

    def run(self) -> IosContactsResult:
        free = free_bytes(self.temp_root)
        if free < TEMP_SPACE_NEEDED:
            raise NotEnoughSpace(TEMP_SPACE_NEEDED, free)
        work = self.temp_root / "_contacts-backup-temp"
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        started = time.monotonic()
        try:
            try:
                encrypted = asyncio.run(self._backup(work))
            except asyncio.CancelledError as e:
                raise ContactsCancelled("operator cancelled") from e
            contacts = self._extract(work, encrypted)
            return IosContactsResult(contacts, "iPhone local backup", encrypted, time.monotonic() - started)
        finally:
            shutil.rmtree(work, ignore_errors=True)
            log.info("deleted temporary iPhone backup %s (exists now: %s)", work, work.exists())

    async def _backup(self, work: Path) -> bool:
        from pymobiledevice3.services.mobilebackup2 import Mobilebackup2Service

        try:
            ld = await _lockdown(self.udid)
        except Exception as e:
            raise map_error(e, "connect for backup") from e
        try:
            mb = Mobilebackup2Service(ld)
            encrypted = await mb.get_will_encrypt()
            if encrypted and not self.password:
                raise EncryptedBackupNoPassword()
            state = {"progress": None}

            def on_progress(pct) -> None:
                state["progress"] = float(pct or 0)
                self.progress(state["progress"])

            self.on_passcode_needed()
            task = asyncio.create_task(mb.backup(full=True, backup_directory=work,
                                                 progress_callback=on_progress,
                                                 filter_callback=_filter(),
                                                 password=self.password))
            waited = 0.0
            while not task.done():
                await asyncio.sleep(0.5)
                waited += 0.5
                if self.cancel.is_set():
                    task.cancel()
                    raise asyncio.CancelledError("operator cancelled")
                if state["progress"] is None and waited > self.passcode_timeout:
                    task.cancel()
                    raise PasscodeTimeout()
            try:
                await task
            except (EncryptedBackupNoPassword, PasscodeTimeout):
                raise
            except Exception as e:
                err = map_error(e, "backup")
                if isinstance(err, (DeviceGone, NotAuthorized)):
                    raise err from e
                raise
            return encrypted
        finally:
            try:
                await ld.close()
            except Exception:
                pass

    def _extract(self, work: Path, encrypted: bool) -> list[Contact]:
        from pyiosbackup import Backup
        from pyiosbackup.exceptions import BackupPasswordIsRequired

        device_dir = work / self.udid
        if not device_dir.exists():
            candidates = [p for p in work.iterdir() if p.is_dir()]
            device_dir = candidates[0] if candidates else device_dir
        try:
            backup = Backup.from_path(device_dir, self.password if encrypted else "")
        except BackupPasswordIsRequired as e:
            raise EncryptedBackupNoPassword() from e
        except Exception as e:
            if encrypted:
                raise WrongBackupPassword(str(e)) from e
            raise
        out = work / "extracted"
        out.mkdir(exist_ok=True)
        for rel in AB_FILES:
            try:
                backup.extract_domain_and_path(DOMAIN, rel, path=out / rel.rsplit("/", 1)[-1])
            except Exception as e:
                if rel.endswith("AddressBook.sqlitedb"):
                    raise FileNotFoundError(f"AddressBook not found in backup: {e}") from e
                log.debug("optional %s not in backup: %s", rel, e)
        images = out / "AddressBookImages.sqlitedb"
        return read_addressbook(out / "AddressBook.sqlitedb", images if images.exists() else None)
