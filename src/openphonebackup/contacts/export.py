"""Run a contacts source, clean the result and write every format (plan 12A.4).

Returns a summary dict used by the report and the Done page:
  {"ok": True, "count", "method", "accounts": {name: n}, "duplicates", "skipped",
   "formats": [...], "folder", "notes": [...]}
  {"ok": False, "reason": "..."}
"""

from __future__ import annotations

import logging
from collections import Counter
from pathlib import Path
from typing import Callable

from .. import messages
from .model import CleanResult, Contact, clean
from .writers.csv_google import write_google_csv
from .writers.csv_outlook import write_outlook_csv
from .writers.csv_simple import write_simple_csv
from .writers.json import write_json
from .writers.pdf import write_pdf
from .writers.readme import write_readme
from .writers.vcard import write_individual, write_vcard21, write_vcard30
from .writers.xlsx import write_xlsx

log = logging.getLogger(__name__)

CONTACTS_DIR = "Contacts"


def write_all_formats(res: CleanResult, folder: Path, title: str, source: str) -> tuple[list[str], list[str]]:
    """Write every format. One failing writer never stops the others."""
    folder.mkdir(parents=True, exist_ok=True)
    contacts = res.contacts
    jobs: list[tuple[str, Callable[[], object]]] = [
        ("contacts.vcf", lambda: write_vcard30(contacts, folder / "contacts.vcf")),
        ("contacts_old-phones.vcf", lambda: write_vcard21(contacts, folder / "contacts_old-phones.vcf")),
        ("vcf-individual/", lambda: write_individual(contacts, folder / "vcf-individual")),
        ("contacts_google.csv", lambda: write_google_csv(contacts, folder / "contacts_google.csv")),
        ("contacts_outlook.csv", lambda: write_outlook_csv(contacts, folder / "contacts_outlook.csv")),
        ("contacts_simple.csv", lambda: write_simple_csv(contacts, folder / "contacts_simple.csv")),
        ("contacts.xlsx", lambda: write_xlsx(contacts, folder / "contacts.xlsx")),
        ("contacts.pdf", lambda: write_pdf(contacts, folder / "contacts.pdf", title)),
        ("contacts.json", lambda: write_json(contacts, folder / "contacts.json", {"source": source})),
        ("README.txt", lambda: write_readme(folder / "README.txt", len(contacts), source)),
    ]
    written, failed = [], []
    for name, fn in jobs:
        try:
            fn()
            written.append(name)
        except Exception as e:
            log.exception("contacts writer %s failed", name)
            failed.append(f"{name}: {e}")
    return written, failed


def finish(raw: list[Contact], folder: Path, method: str, title: str,
           app_only: set[str] | None = None, notes: list[str] | None = None) -> dict:
    res = clean(raw, app_only)
    written, failed = write_all_formats(res, folder, title, method)
    accounts = Counter(a for c in res.contacts for a in (c.accounts or ["Phone"]))
    summary = {
        "ok": True, "count": len(res.contacts), "method": method, "accounts": dict(accounts),
        "duplicates": res.duplicates, "skipped": res.skipped, "empty": res.empty,
        "app_made": res.app_made, "formats": written, "folder": str(folder),
        "notes": (notes or []) + [f"writer failed: {f}" for f in failed],
    }
    log.info("contacts: %s", {k: v for k, v in summary.items() if k != "notes"})
    return summary


def failed(reason: str) -> dict:
    return {"ok": False, "reason": messages.plain(reason)}


# --- per source ------------------------------------------------------------------------------

def export_android_adb(backend, job_folder: Path, title: str) -> dict:
    from .sources.android_adb import AndroidContactsReader

    try:
        res = AndroidContactsReader(backend).read()
    except Exception as e:
        log.warning("Android contacts over ADB failed: %s", e)
        return export_vcf_pickup(backend, job_folder, title, note=f"ADB contacts unavailable: {e}")
    return finish(res.contacts, Path(job_folder) / CONTACTS_DIR, res.method, title, res.app_only_ids, res.notes)


def export_vcf_pickup(backend, job_folder: Path, title: str, note: str | None = None) -> dict:
    from .sources.vcf_pickup import pickup

    folder = Path(job_folder) / CONTACTS_DIR
    contacts, entry, errors = pickup(backend, folder)
    if contacts is None:
        out = failed(messages.CONTACTS_NOT_FOUND + " " + messages.CONTACTS_PICKUP)
        if note:
            out["notes"] = [note]
        return out
    notes = [note] if note else []
    if errors:
        notes.append(f"{len(errors)} vCard(s) in the file could not be read")
    return finish(contacts, folder, f"Contacts file from the phone ({entry.path})", title, None, notes)


def export_ios(udid: str, job_folder: Path, title: str, password: str | None = None,
               progress=None, on_passcode_needed=None, cancel=None) -> dict:
    from ..backends.base import DeviceGone
    from .sources.ios_backup import (
        ContactsCancelled, EncryptedBackupNoPassword, IosContactsBackup, NotEnoughSpace,
        PasscodeTimeout, WrongBackupPassword,
    )
    from ..core.diskspace import human

    try:
        res = IosContactsBackup(udid, Path(job_folder) / "_backup-info", password,
                                progress=progress, on_passcode_needed=on_passcode_needed,
                                cancel=cancel).run()
    except ContactsCancelled:
        raise
    except EncryptedBackupNoPassword:
        return failed(messages.CONTACTS_ENCRYPTED_NO_PASSWORD)
    except WrongBackupPassword:
        return failed("The backup password was not accepted. " + messages.CONTACTS_ENCRYPTED_NO_PASSWORD)
    except PasscodeTimeout:
        return failed(messages.CONTACTS_PASSCODE_TIMEOUT)
    except NotEnoughSpace as e:
        return failed(messages.CONTACTS_NO_SPACE.format(need=human(e.need)))
    except DeviceGone:
        raise
    except Exception as e:
        log.exception("iPhone contacts failed")
        return failed(f"iPhone contacts could not be read ({type(e).__name__}).")
    method = res.method + (" (encrypted)" if res.encrypted else "")
    return finish(res.contacts, Path(job_folder) / CONTACTS_DIR, method, title)
