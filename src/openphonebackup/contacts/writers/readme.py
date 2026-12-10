"""README.txt for the Contacts folder: which file to use for what."""

from __future__ import annotations

from pathlib import Path

from ...core.naming import long_path

TEXT = """\
CONTACTS EXPORT - WHICH FILE TO USE
===================================

{count} contacts were exported from the phone ({source}).

contacts.vcf
    The main file. Use it for: a new Android phone, an iPhone (email it to the
    phone, AirDrop it, or import it at icloud.com > Contacts), Google Contacts
    (contacts.google.com > Import), a Mac, Thunderbird.

contacts_old-phones.vcf
    For old phones and car kits that don't understand the main file. No photos.

vcf-individual\\
    One file per contact. Use these for Outlook on a PC (Outlook only imports
    the first contact from a file with many contacts), or to send one contact.

contacts_google.csv
    Spreadsheet in Google Contacts import format.

contacts_outlook.csv
    Spreadsheet in Outlook import format (File > Open & Export > Import/Export >
    Import from another program or file > Comma Separated Values).
    Phone numbers that don't fit Outlook's fields are kept in the Notes.

contacts_simple.csv
    Just name, phone numbers and emails. Opens in anything.

contacts.xlsx
    Easy to read in Excel. One row per contact.

contacts.pdf
    Printable phone book, A to Z.

contacts.json
    Everything, for software and re-import.

PRIVACY: these files contain other people's personal details. Delete this
folder after the customer has their contacts back.
"""


def write_readme(path: Path, count: int, source: str) -> None:
    with open(long_path(path), "w", encoding="utf-8") as f:
        f.write(TEXT.format(count=count, source=source))
