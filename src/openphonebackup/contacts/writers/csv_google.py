"""Google Contacts CSV.

Header layout follows the current Google Contacts export ("Google CSV").
[VERIFY in Phase 0: export a CSV from Google Contacts today, keep it in
tests/fixtures/google_export_sample.csv, and test-import our file into a test account.]
"""

from __future__ import annotations

import csv
from pathlib import Path

from ...core.naming import long_path
from ..model import (
    HOME, HOME_FAX, IPHONE, MAIN, MOBILE, OTHER, OTHER_FAX, PAGER, WORK, WORK_FAX, Contact,
)

BASE_HEADERS = [
    "First Name", "Middle Name", "Last Name", "Phonetic First Name", "Phonetic Middle Name",
    "Phonetic Last Name", "Name Prefix", "Name Suffix", "Nickname", "File As",
    "Organization Name", "Organization Title", "Organization Department", "Birthday", "Notes",
    "Photo", "Labels",
]

_PHONE_LABELS = {MOBILE: "Mobile", HOME: "Home", WORK: "Work", MAIN: "Main", HOME_FAX: "Home Fax",
                 WORK_FAX: "Work Fax", OTHER_FAX: "Other Fax", PAGER: "Pager", IPHONE: "iPhone",
                 OTHER: "Other"}
_STD = {HOME: "Home", WORK: "Work", OTHER: "Other", MOBILE: "Mobile"}


def _label(label: str, table: dict[str, str]) -> str:
    return table.get(label, label or "Other")


def headers_for(contacts: list[Contact]) -> list[str]:
    n_email = max((len(c.emails) for c in contacts), default=0) or 1
    n_phone = max((len(c.phones) for c in contacts), default=0) or 1
    n_addr = max((len(c.addresses) for c in contacts), default=0) or 1
    n_rel = max((len(c.related) for c in contacts), default=0)
    n_web = max((len(c.websites) for c in contacts), default=0)
    n_event = max((len(c.dates) for c in contacts), default=0)
    n_im = max((len(c.ims) for c in contacts), default=0)
    h = list(BASE_HEADERS)
    for i in range(1, n_email + 1):
        h += [f"E-mail {i} - Label", f"E-mail {i} - Value"]
    for i in range(1, n_phone + 1):
        h += [f"Phone {i} - Label", f"Phone {i} - Value"]
    for i in range(1, n_addr + 1):
        h += [f"Address {i} - Label", f"Address {i} - Formatted", f"Address {i} - Street",
              f"Address {i} - City", f"Address {i} - PO Box", f"Address {i} - Region",
              f"Address {i} - Postal Code", f"Address {i} - Country", f"Address {i} - Extended Address"]
    for i in range(1, n_rel + 1):
        h += [f"Relation {i} - Label", f"Relation {i} - Value"]
    for i in range(1, n_web + 1):
        h += [f"Website {i} - Label", f"Website {i} - Value"]
    for i in range(1, n_event + 1):
        h += [f"Event {i} - Label", f"Event {i} - Value"]
    for i in range(1, n_im + 1):
        h += [f"IM {i} - Label", f"IM {i} - Service", f"IM {i} - Value"]
    return h


def row_for(c: Contact) -> dict[str, str]:
    r = {
        "First Name": c.first, "Middle Name": c.middle, "Last Name": c.last,
        "Phonetic First Name": c.phonetic_first, "Phonetic Middle Name": c.phonetic_middle,
        "Phonetic Last Name": c.phonetic_last, "Name Prefix": c.prefix, "Name Suffix": c.suffix,
        "Nickname": c.nickname, "File As": "" if c.has_name() and (c.first or c.last) else c.fn(),
        "Organization Name": c.company, "Organization Title": c.title,
        "Organization Department": c.department, "Birthday": c.birthday, "Notes": c.notes,
        "Photo": "", "Labels": " ::: ".join(["* myContacts", *c.groups]),
    }
    for i, e in enumerate(c.emails, 1):
        r[f"E-mail {i} - Label"] = _label(e.label, _STD)
        r[f"E-mail {i} - Value"] = e.value
    for i, p in enumerate(c.phones, 1):
        r[f"Phone {i} - Label"] = _label(p.label, _PHONE_LABELS)
        r[f"Phone {i} - Value"] = p.value
    for i, a in enumerate(c.addresses, 1):
        r.update({
            f"Address {i} - Label": _label(a.label, _STD),
            f"Address {i} - Formatted": a.formatted or a.one_line(),
            f"Address {i} - Street": a.street, f"Address {i} - City": a.city,
            f"Address {i} - PO Box": a.pobox, f"Address {i} - Region": a.region,
            f"Address {i} - Postal Code": a.postal_code, f"Address {i} - Country": a.country,
            f"Address {i} - Extended Address": a.extended,
        })
    for i, x in enumerate(c.related, 1):
        r[f"Relation {i} - Label"] = x.label.title() if x.label else "Other"
        r[f"Relation {i} - Value"] = x.value
    for i, w in enumerate(c.websites, 1):
        r[f"Website {i} - Label"] = _label(w.label, _STD)
        r[f"Website {i} - Value"] = w.value
    for i, d in enumerate(c.dates, 1):
        r[f"Event {i} - Label"] = d.label.title() if d.label else "Other"
        r[f"Event {i} - Value"] = d.value
    for i, im in enumerate(c.ims, 1):
        r[f"IM {i} - Label"] = "Other"
        r[f"IM {i} - Service"] = im.label
        r[f"IM {i} - Value"] = im.value
    return r


def write_google_csv(contacts: list[Contact], path: Path) -> None:
    headers = headers_for(contacts)
    with open(long_path(path), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=headers, extrasaction="ignore")
        w.writeheader()
        for c in contacts:
            w.writerow(row_for(c))
