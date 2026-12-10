"""Outlook (classic desktop) CSV.

Header is Outlook's own export layout. Outlook has fixed slots (Mobile, Home, Business,
Other phone...); values that don't fit go into Notes, never dropped.
[VERIFY in Phase 0: compare with a CSV exported from Outlook today (keep it in
tests/fixtures/outlook_export_sample.csv), check the UTF-8 BOM import, test-import.]
"""

from __future__ import annotations

import csv
from pathlib import Path

from ...core.naming import long_path
from ..model import (
    HOME, HOME_FAX, IPHONE, MAIN, MOBILE, OTHER, OTHER_FAX, PAGER, WORK, WORK_FAX, Contact,
)

HEADERS = [
    "Title", "First Name", "Middle Name", "Last Name", "Suffix", "Company", "Department",
    "Job Title", "Business Street", "Business Street 2", "Business Street 3", "Business City",
    "Business State", "Business Postal Code", "Business Country/Region", "Home Street",
    "Home Street 2", "Home Street 3", "Home City", "Home State", "Home Postal Code",
    "Home Country/Region", "Other Street", "Other Street 2", "Other Street 3", "Other City",
    "Other State", "Other Postal Code", "Other Country/Region", "Assistant's Phone",
    "Business Fax", "Business Phone", "Business Phone 2", "Callback", "Car Phone",
    "Company Main Phone", "Home Fax", "Home Phone", "Home Phone 2", "ISDN", "Mobile Phone",
    "Other Fax", "Other Phone", "Pager", "Primary Phone", "Radio Phone", "TTY/TDD Phone", "Telex",
    "Account", "Anniversary", "Assistant's Name", "Billing Information", "Birthday",
    "Business Address PO Box", "Categories", "Children", "Directory Server", "E-mail Address",
    "E-mail Type", "E-mail Display Name", "E-mail 2 Address", "E-mail 2 Type",
    "E-mail 2 Display Name", "E-mail 3 Address", "E-mail 3 Type", "E-mail 3 Display Name",
    "Gender", "Government ID Number", "Hobby", "Home Address PO Box", "Initials",
    "Internet Free Busy", "Keywords", "Language", "Location", "Manager's Name", "Mileage", "Notes",
    "Office Location", "Organizational ID Number", "Other Address PO Box", "Priority", "Private",
    "Profession", "Referred By", "Sensitivity", "Spouse", "User 1", "User 2", "User 3", "User 4",
    "Web Page",
]

# Phone label -> Outlook slots in order of preference
_PHONE_SLOTS = {
    MOBILE: ["Mobile Phone"], IPHONE: ["Mobile Phone"], HOME: ["Home Phone", "Home Phone 2"],
    WORK: ["Business Phone", "Business Phone 2"], MAIN: ["Primary Phone", "Company Main Phone"],
    HOME_FAX: ["Home Fax"], WORK_FAX: ["Business Fax"], OTHER_FAX: ["Other Fax"], PAGER: ["Pager"],
    OTHER: ["Other Phone"],
}
_FALLBACK_PHONE_SLOTS = ["Other Phone", "Mobile Phone", "Home Phone 2", "Business Phone 2", "Car Phone",
                         "Callback", "Radio Phone"]
_ADDR_PREFIX = {HOME: "Home", WORK: "Business", OTHER: "Other"}


def row_for(c: Contact) -> dict[str, str]:
    r = {"Title": c.prefix, "First Name": c.first, "Middle Name": c.middle, "Last Name": c.last,
         "Suffix": c.suffix, "Company": c.company, "Department": c.department, "Job Title": c.title,
         "Birthday": c.birthday, "Categories": ";".join(c.groups), "Sensitivity": "Normal",
         "Priority": "Normal", "Private": "False"}
    if not (c.first or c.last or c.middle) and not c.company:
        r["First Name"] = c.fn()    # Outlook needs some name
    extra: list[str] = []

    for p in c.phones:
        slots = _PHONE_SLOTS.get(p.label, []) + _FALLBACK_PHONE_SLOTS
        slot = next((s for s in slots if not r.get(s)), None)
        if slot:
            r[slot] = p.value
        else:
            extra.append(f"Phone ({p.label}): {p.value}")
    for i, e in enumerate(c.emails):
        if i < 3:
            key = "E-mail Address" if i == 0 else f"E-mail {i + 1} Address"
            r[key] = e.value
            r[key.replace("Address", "Type")] = "SMTP"
            r[key.replace("Address", "Display Name")] = f"{c.fn()} ({e.value})"
        else:
            extra.append(f"E-mail ({e.label}): {e.value}")
    used_prefixes: set[str] = set()
    for a in c.addresses:
        prefix = _ADDR_PREFIX.get(a.label, "Other")
        if prefix in used_prefixes:
            prefix = next((p for p in ("Other", "Home", "Business") if p not in used_prefixes), None)
        if prefix is None:
            extra.append(f"Address ({a.label}): {a.one_line()}")
            continue
        used_prefixes.add(prefix)
        street_lines = (a.street or a.formatted).split("\n")
        r[f"{prefix} Street"] = street_lines[0] if street_lines else ""
        if len(street_lines) > 1:
            r[f"{prefix} Street 2"] = street_lines[1]
        if len(street_lines) > 2:
            r[f"{prefix} Street 3"] = ", ".join(street_lines[2:])
        if a.extended:
            key = f"{prefix} Street 2" if not r.get(f"{prefix} Street 2") else f"{prefix} Street 3"
            r[key] = (r.get(key, "") + " " + a.extended).strip()
        r[f"{prefix} City"] = a.city
        r[f"{prefix} State"] = a.region
        r[f"{prefix} Postal Code"] = a.postal_code
        r[f"{prefix} Country/Region"] = a.country
        po_key = "Business Address PO Box" if prefix == "Business" else f"{prefix} Address PO Box"
        r[po_key] = a.pobox
    if c.websites:
        r["Web Page"] = c.websites[0].value
        extra += [f"Website: {w.value}" for w in c.websites[1:]]
    for d in c.dates:
        if d.label == "anniversary" and not r.get("Anniversary"):
            r["Anniversary"] = d.value
        else:
            extra.append(f"Date ({d.label}): {d.value}")
    for x in c.related:
        if x.label == "spouse" and not r.get("Spouse"):
            r["Spouse"] = x.value
        elif x.label == "manager" and not r.get("Manager's Name"):
            r["Manager's Name"] = x.value
        elif x.label == "assistant" and not r.get("Assistant's Name"):
            r["Assistant's Name"] = x.value
        else:
            extra.append(f"Related ({x.label}): {x.value}")
    extra += [f"{im.label or 'IM'}: {im.value}" for im in c.ims]
    if c.nickname:
        extra.insert(0, f"Nickname: {c.nickname}")
    notes = c.notes
    if extra:
        notes = (notes + "\n\n" if notes else "") + "\n".join(extra)
    r["Notes"] = notes
    return r


def write_outlook_csv(contacts: list[Contact], path: Path) -> None:
    with open(long_path(path), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=HEADERS, extrasaction="ignore")
        w.writeheader()
        for c in contacts:
            w.writerow(row_for(c))
