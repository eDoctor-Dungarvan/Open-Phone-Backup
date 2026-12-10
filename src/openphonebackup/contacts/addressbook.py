"""Read an iPhone AddressBook.sqlitedb (+ AddressBookImages.sqlitedb) from a local backup.

[VERIFY on current iOS: table names and ABMultiValue property numbers.] Everything is
defensive: missing tables/columns give less data, never an exception that stops the job.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .model import Contact, Item, PostalAddress
from .vcard_read import apple_label, norm_label

log = logging.getLogger(__name__)

APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)
NO_YEAR = 1604   # Apple stores birthdays without a year as 1604

# ABMultiValue.property numbers
PROP_PHONE, PROP_EMAIL, PROP_ADDRESS, PROP_DATE, PROP_IM, PROP_URL, PROP_RELATED, PROP_SOCIAL = (
    3, 4, 5, 12, 13, 22, 23, 46)

_ADDR_KEYS = {"street": "street", "city": "city", "state": "region", "zip": "postal_code",
              "country": "country", "sublocality": "extended", "subadministrativearea": None,
              "countrycode": None}


def _cols(db: sqlite3.Connection, table: str) -> set[str]:
    try:
        return {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
    except sqlite3.Error:
        return set()


def _tables(db: sqlite3.Connection) -> set[str]:
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def apple_date(value) -> str:
    """Seconds since 2001-01-01 -> "YYYY-MM-DD" (or "--MM-DD" without a year)."""
    try:
        dt = APPLE_EPOCH + timedelta(seconds=float(value))
    except (TypeError, ValueError, OverflowError):
        return ""
    if dt.year == NO_YEAR:
        return f"--{dt.month:02d}-{dt.day:02d}"
    return dt.strftime("%Y-%m-%d")


def read_addressbook(db_path: Path, images_path: Path | None = None) -> list[Contact]:
    db = sqlite3.connect(str(db_path))
    db.row_factory = sqlite3.Row
    try:
        return _read(db, images_path)
    finally:
        db.close()


def _read(db: sqlite3.Connection, images_path: Path | None) -> list[Contact]:
    tables = _tables(db)
    if "ABPerson" not in tables:
        raise ValueError("AddressBook.sqlitedb has no ABPerson table")
    pcols = _cols(db, "ABPerson")
    wanted = ["ROWID", "First", "Last", "Middle", "FirstPhonetic", "MiddlePhonetic", "LastPhonetic",
              "Organization", "Department", "Note", "Birthday", "JobTitle", "Nickname", "Prefix",
              "Suffix", "StoreID", "DisplayName"]
    sel = [c for c in wanted if c in pcols]
    people: dict[int, Contact] = {}
    for r in db.execute(f"SELECT {', '.join(sel)} FROM ABPerson"):
        g = lambda k: (r[k] if k in r.keys() and r[k] is not None else "")  # noqa: E731
        c = Contact(source_id=str(r["ROWID"]), first=str(g("First")), last=str(g("Last")),
                    middle=str(g("Middle")), phonetic_first=str(g("FirstPhonetic")),
                    phonetic_middle=str(g("MiddlePhonetic")), phonetic_last=str(g("LastPhonetic")),
                    company=str(g("Organization")), department=str(g("Department")),
                    notes=str(g("Note")), title=str(g("JobTitle")), nickname=str(g("Nickname")),
                    prefix=str(g("Prefix")), suffix=str(g("Suffix")), display_name=str(g("DisplayName")))
        if g("Birthday") != "":
            c.birthday = apple_date(g("Birthday"))
        people[r["ROWID"]] = c

    labels = {}
    if "ABMultiValueLabel" in tables:
        labels = {r[0]: r[1] for r in db.execute("SELECT ROWID, value FROM ABMultiValueLabel")}
    keys = {}
    if "ABMultiValueEntryKey" in tables:
        keys = {r[0]: str(r[1] or "") for r in db.execute("SELECT ROWID, value FROM ABMultiValueEntryKey")}
    entries: dict[int, dict[str, str]] = {}
    if "ABMultiValueEntry" in tables:
        for r in db.execute("SELECT parent_id, key, value FROM ABMultiValueEntry"):
            entries.setdefault(r[0], {})[keys.get(r[1], str(r[1])).lower()] = str(r[2] or "")

    if "ABMultiValue" in tables:
        for r in db.execute("SELECT UID, record_id, property, label, value FROM ABMultiValue"):
            c = people.get(r["record_id"])
            if c is None:
                continue
            label_text = labels.get(r["label"], "") if r["label"] is not None else ""
            value = "" if r["value"] is None else str(r["value"])
            prop = r["property"]
            try:
                if prop == PROP_PHONE and value:
                    c.phones.append(Item(value, norm_label(label_text) or "other"))
                elif prop == PROP_EMAIL and value:
                    c.emails.append(Item(value, norm_label(label_text) or "other"))
                elif prop == PROP_URL and value:
                    c.websites.append(Item(value, norm_label(label_text) or "other"))
                elif prop == PROP_RELATED and value:
                    c.related.append(Item(value, apple_label(label_text).lower() or "other"))
                elif prop == PROP_DATE and value:
                    label = apple_label(label_text).lower() or "other"
                    c.dates.append(Item(apple_date(value), label))
                elif prop == PROP_ADDRESS:
                    parts = entries.get(r["UID"], {})
                    addr = PostalAddress(label=norm_label(label_text) or "home")
                    for k, v in parts.items():
                        attr = _ADDR_KEYS.get(k)
                        if attr:
                            setattr(addr, attr, v)
                    c.addresses.append(addr)
                elif prop in (PROP_IM, PROP_SOCIAL):
                    parts = entries.get(r["UID"], {})
                    handle = parts.get("username") or parts.get("url") or value
                    service = parts.get("service") or apple_label(label_text) or "IM"
                    if handle:
                        c.ims.append(Item(handle, service))
            except Exception as e:
                log.warning("contact %s: odd multivalue %s: %s", c.source_id, prop, e)

    if "ABGroup" in tables and "ABGroupMembers" in tables:
        names = {r[0]: r[1] for r in db.execute("SELECT ROWID, Name FROM ABGroup")}
        for r in db.execute("SELECT group_id, member_id FROM ABGroupMembers"):
            c = people.get(r[1])
            if c and names.get(r[0]):
                c.groups.append(str(names[r[0]]))

    _accounts(db, tables, people, "StoreID" in pcols)
    if images_path and images_path.exists():
        _images(images_path, people)
    return list(people.values())


def _accounts(db, tables, people, has_store: bool) -> None:
    if not has_store or "ABStore" not in tables:
        for c in people.values():
            c.accounts = ["iPhone"]
        return
    scols = _cols(db, "ABStore")
    name_col = "Name" if "Name" in scols else None
    stores = {}
    for r in db.execute(f"SELECT ROWID{', ' + name_col if name_col else ''} FROM ABStore"):
        stores[r[0]] = (r[1] if name_col else None) or "iPhone"
    for r in db.execute("SELECT ROWID, StoreID FROM ABPerson"):
        c = people.get(r[0])
        if c:
            raw = str(stores.get(r[1], "iPhone"))
            c.accounts = ["iCloud" if "icloud" in raw.lower() or raw.lower() == "carddav" else raw]


def _images(path: Path, people: dict[int, Contact]) -> None:
    try:
        db = sqlite3.connect(str(path))
    except sqlite3.Error:
        return
    try:
        tables = _tables(db)
        for table in ("ABFullSizeImage", "ABThumbnailImage"):
            if table not in tables:
                continue
            for record_id, data in db.execute(f"SELECT record_id, data FROM {table}"):
                c = people.get(record_id)
                if c is None or c.photo is not None or not data:
                    continue
                data = bytes(data)
                start = max(data.find(b"\xff\xd8\xff"), 0) if data[:3] != b"\xff\xd8\xff" else 0
                blob = data[start:]
                if blob[:3] == b"\xff\xd8\xff" or blob[:4] == b"\x89PNG":
                    c.photo = blob
    except sqlite3.Error as e:
        log.warning("AddressBookImages unreadable: %s", e)
    finally:
        db.close()
