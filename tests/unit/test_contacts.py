"""Contacts: writers (golden files), parsers, cleaning (plan section 19)."""

from __future__ import annotations

import csv
import io
import json
import os
import sqlite3
from pathlib import Path

import pytest
from openpyxl import load_workbook

from conftest import jpeg_bytes
from openphonebackup.contacts.addressbook import apple_date, read_addressbook
from openphonebackup.contacts.export import finish
from openphonebackup.contacts.model import Contact, Item, PostalAddress, clean
from openphonebackup.contacts.sources.android_adb import DATA_COLUMNS, _apply_data_row, parse_content_query
from openphonebackup.contacts.vcard_read import parse_vcards
from openphonebackup.contacts.writers.csv_google import write_google_csv
from openphonebackup.contacts.writers.csv_outlook import write_outlook_csv
from openphonebackup.contacts.writers.csv_simple import write_simple_csv
from openphonebackup.contacts.writers.vcard import contact_to_vcard21, contact_to_vcard30, fold

GOLDEN = Path(__file__).resolve().parents[1] / "fixtures" / "contacts_golden"
UPDATE = os.environ.get("UPDATE_GOLDEN") == "1"
PHOTO = jpeg_bytes(size=(8, 8))


def sample_contacts() -> list[Contact]:
    return [
        Contact(source_id="1", first="Łukasz", last="Ó Briain", display_name="Łukasz Ó Briain",
                company="Ó Briain & Sons; Ltd, Dungarvan", title="Owner",
                phones=[Item("+353 87 123 4567", "mobile"), Item("058 41234", "home")],
                emails=[Item("lukasz@example.ie", "home")],
                addresses=[PostalAddress("home", street="1 Main St\nApt 2", city="Dungarvan",
                                         region="Co. Waterford", postal_code="X35 AB12", country="Ireland")],
                birthday="1980-05-31", notes="Line one\nLine two, with comma; and semicolon\\backslash",
                groups=["Family", "Shop, regulars"], accounts=["Google"], photo=PHOTO),
        Contact(source_id="2", first="Siobhán", last="Ní Mhurchú", nickname="Shiv",
                phones=[Item(f"087 000 00{i:02d}", label) for i, label in
                        enumerate(["mobile", "home", "work", "main", "home_fax", "work_fax",
                                   "pager", "other", "car", "work mobile"])],
                emails=[Item("a@x.ie", "work"), Item("b@x.ie", "home"), Item("c@x.ie", "other"),
                        Item("d@x.ie", "other")],
                dates=[Item("2010-06-12", "anniversary")], related=[Item("Seán", "spouse")],
                accounts=["SIM"]),
        Contact(source_id="3", phones=[Item("+48 600 700 800", "mobile")], accounts=["Phone"]),   # no name
        Contact(source_id="4", company="Waterford Pizza", phones=[Item("058 99999", "work")],
                websites=[Item("https://pizza.example", "work")], ims=[Item("pizza.wfd", "Skype")]),
    ]


def golden(name: str, data: str | bytes) -> None:
    path = GOLDEN / name
    raw = data.encode("utf-8") if isinstance(data, str) else data
    if UPDATE or not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        if not UPDATE:
            pytest.skip(f"golden file {name} created; review it and re-run")
    assert raw == path.read_bytes(), f"{name} differs from golden file (UPDATE_GOLDEN=1 to refresh)"


# --- writers --------------------------------------------------------------------------------

def test_vcard30_golden():
    golden("contacts.vcf", "".join(contact_to_vcard30(c) for c in sample_contacts()))


def test_vcard21_golden():
    golden("contacts_old-phones.vcf", "".join(contact_to_vcard21(c) for c in sample_contacts()))


@pytest.mark.parametrize("writer,name", [(write_google_csv, "contacts_google.csv"),
                                         (write_outlook_csv, "contacts_outlook.csv"),
                                         (write_simple_csv, "contacts_simple.csv")])
def test_csv_golden(tmp_path, writer, name):
    out = tmp_path / name
    writer(sample_contacts(), out)
    data = out.read_bytes()
    assert data.startswith(b"\xef\xbb\xbf")             # UTF-8 BOM for Excel
    golden(name, data)


def test_vcard_rules():
    text = contact_to_vcard30(sample_contacts()[0])
    assert "\r\n" in text and "\n" not in text.replace("\r\n", "")
    for line in text.split("\r\n"):
        assert len(line.encode("utf-8")) <= 75
    assert "FN:Łukasz Ó Briain" in text
    assert "ORG:Ó Briain & Sons\\; Ltd\\, Dungarvan" in text
    no_name = contact_to_vcard30(sample_contacts()[2])
    assert "FN:+48 600 700 800" in no_name and "\r\nN:;;;;\r\n" in no_name
    company_only = contact_to_vcard30(sample_contacts()[3])
    assert "FN:Waterford Pizza" in company_only


def test_vcard30_round_trip():
    text = "".join(contact_to_vcard30(c) for c in sample_contacts())
    back, errors = parse_vcards(text)
    assert not errors and len(back) == 4
    a = back[0]
    assert (a.first, a.last) == ("Łukasz", "Ó Briain")
    assert a.notes == "Line one\nLine two, with comma; and semicolon\\backslash"
    assert a.company == "Ó Briain & Sons; Ltd, Dungarvan"
    assert a.groups == ["Family", "Shop, regulars"]
    assert a.photo == PHOTO
    assert a.addresses[0].street == "1 Main St\nApt 2"
    assert [p.label for p in a.phones] == ["mobile", "home"]
    b = back[1]
    assert len(b.phones) == 10
    assert b.related[0].value == "Seán" and b.related[0].label == "spouse"
    assert b.dates[0].label == "anniversary"
    assert [p.label for p in b.phones][:7] == ["mobile", "home", "work", "main", "home_fax", "work_fax", "pager"]
    assert b.phones[8].label == "car"            # custom label kept via X-ABLabel


def test_vcard21_round_trip_keeps_irish_and_polish_names():
    text = "".join(contact_to_vcard21(c) for c in sample_contacts())
    assert "PHOTO" not in text
    assert "CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE" in text
    back, errors = parse_vcards(text)
    assert not errors
    assert back[0].fn() == "Łukasz Ó Briain"
    assert back[1].last == "Ní Mhurchú"
    assert back[0].notes == "Line one\nLine two, with comma; and semicolon\\backslash"
    assert back[0].company == "Ó Briain & Sons; Ltd, Dungarvan"
    assert back[0].addresses[0].street == "1 Main St\nApt 2"


def test_android_style_v21_with_commas_and_soft_breaks():
    card = ("BEGIN:VCARD\r\nVERSION:2.1\r\n"
            "N:Murphy;John;;;\r\nFN:John Murphy\r\n"
            "NOTE;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:Call after 6, not before. Wife: M=C3=A1ire, kids: 2, a=\r\n"
            "nd a dog, Rex\r\n"
            "ADR;HOME:;;12 High St, Unit 3;Dungarvan;;;\r\n"
            "X-ANDROID-CUSTOM:vnd.android.cursor.item/relation;Máire;14;;;;;;;;;;;;;\r\n"
            "END:VCARD\r\n")
    (c,), errors = parse_vcards(card)
    assert not errors
    assert c.notes == "Call after 6, not before. Wife: Máire, kids: 2, and a dog, Rex"
    assert c.addresses[0].street == "12 High St, Unit 3"
    assert c.related[0].value == "Máire" and c.related[0].label == "spouse"


def test_outlook_overflow_goes_to_notes(tmp_path):
    out = tmp_path / "o.csv"
    write_outlook_csv(sample_contacts(), out)
    rows = list(csv.DictReader(io.StringIO(out.read_text(encoding="utf-8-sig"))))
    shiv = rows[1]
    assert shiv["Mobile Phone"] == "087 000 0000"
    assert shiv["E-mail 3 Address"] == "c@x.ie"
    assert "d@x.ie" in shiv["Notes"]                      # 4th email doesn't fit: kept in notes
    all_numbers = [f"087 000 00{i:02d}" for i in range(10)]
    row_text = " ".join(shiv.values())
    assert all(n in row_text for n in all_numbers)       # 10 phones, none dropped
    assert shiv["Spouse"] == "Seán"
    assert rows[2]["First Name"] == "+48 600 700 800"     # nameless: Outlook still gets a name


def test_fold_never_splits_characters():
    line = "NOTE:" + "ż" * 100
    folded = fold(line)
    for part in folded.split("\r\n"):
        assert len(part.encode("utf-8")) <= 75
    assert folded.replace("\r\n ", "") == line


def test_all_formats_written(tmp_path):
    summary = finish(sample_contacts(), tmp_path / "Contacts", "test", "Phone book - Test")
    assert summary["ok"] and summary["count"] == 4
    names = {p.name for p in (tmp_path / "Contacts").iterdir()}
    assert names >= {"contacts.vcf", "contacts_old-phones.vcf", "vcf-individual", "contacts_google.csv",
                     "contacts_outlook.csv", "contacts_simple.csv", "contacts.xlsx", "contacts.pdf",
                     "contacts.json", "README.txt"}
    assert not summary["notes"], summary["notes"]
    assert len(list((tmp_path / "Contacts" / "vcf-individual").iterdir())) == 4
    assert (tmp_path / "Contacts" / "contacts.pdf").read_bytes()[:5] == b"%PDF-"
    wb = load_workbook(tmp_path / "Contacts" / "contacts.xlsx")
    ws = wb.active
    assert ws["A1"].value == "Name" and ws.max_row == 5
    data = json.loads((tmp_path / "Contacts" / "contacts.json").read_text(encoding="utf-8"))
    assert data["contacts"][0]["accounts"]


# --- cleaning ---------------------------------------------------------------------------------

def test_clean_rules():
    people = sample_contacts()
    dup = Contact(first="Łukasz", last="Ó Briain", display_name="Łukasz  Ó Briain ",
                  phones=[Item("+353 87 123 4567"), Item("058 41234")], emails=[Item("lukasz@example.ie")])
    empty = Contact(source_id="9", notes="")
    app = Contact(source_id="8", first="Message +353...", phones=[Item("+353 1")])
    similar = Contact(first="Łukasz", last="Ó Briain", phones=[Item("+353 87 999 9999")])   # different: kept
    res = clean(people + [dup, empty, app, similar], app_only_ids={"8"})
    assert res.duplicates == 1 and res.empty == 1 and res.app_made == 1
    assert len(res.contacts) == 5


def test_tidy_removes_repeated_numbers_from_linked_accounts():
    c = Contact(first="A", phones=[Item("087 1", "mobile"), Item(" 087 1 ", "mobile"), Item("0871", "other")])
    c.tidy()
    assert len(c.phones) == 1


# --- Android content query parser --------------------------------------------------------------

def test_content_query_parser_handles_commas_and_newlines():
    out = ("Row: 0 contact_id=1, raw_contact_id=1, account_type=com.google, mimetype=vnd.android.cursor.item/name, "
           "data1=O'Brien, Mary, data2=Mary, data3=O'Brien, data4=NULL\n"
           "Row: 1 contact_id=1, raw_contact_id=1, account_type=com.google, mimetype=vnd.android.cursor.item/note, "
           "data1=first line\nsecond line, with comma\nRow-like but not a row, data2=NULL, data3=NULL, data4=\n"
           "Row: 2 contact_id=2, raw_contact_id=5, account_type=NULL, mimetype=vnd.android.cursor.item/phone_v2, "
           "data1=+353 87 1, data2=2, data3=NULL, data4=NULL\n")
    cols = ["contact_id", "raw_contact_id", "account_type", "mimetype", "data1", "data2", "data3", "data4"]
    rows = parse_content_query(out, cols)
    assert len(rows) == 3
    assert rows[0]["data1"] == "O'Brien, Mary" and rows[0]["data4"] is None
    assert rows[1]["data1"] == "first line\nsecond line, with comma\nRow-like but not a row"
    assert rows[1]["data4"] == ""
    assert rows[2]["account_type"] is None and rows[2]["data2"] == "2"


def test_method_b_row_mapping():
    c = Contact()
    base = {k: None for k in DATA_COLUMNS}

    def row(mime, **d):
        r = dict(base, mimetype=f"vnd.android.cursor.item/{mime}")
        r.update({f"data{k[1:]}": v for k, v in d.items()})
        return r

    for r in [row("name", d1="Mary O'Brien", d2="Mary", d3="O'Brien"),
              row("phone_v2", d1="+353 87 1", d2="2"), row("phone_v2", d1="051 2", d2="0", d3="Granny"),
              row("email_v2", d1="m@x.ie", d2="1"),
              row("postal-address_v2", d1="1 Main St\nDungarvan", d2="1", d4="1 Main St", d7="Dungarvan"),
              row("organization", d1="e-Doctor", d4="Tech"), row("contact_event", d1="1980-01-02", d2="3"),
              row("relation", d1="John", d2="14"), row("group_membership", d1="7"),
              row("vnd.com.whatsapp.profile", d1="+353 87 1")]:
        _apply_data_row(c, r, {"7": "Family"})
    assert (c.first, c.last, c.display_name) == ("Mary", "O'Brien", "Mary O'Brien")
    assert [(p.value, p.label) for p in c.phones] == [("+353 87 1", "mobile"), ("051 2", "Granny")]
    assert c.addresses[0].city == "Dungarvan" and c.company == "e-Doctor" and c.title == "Tech"
    assert c.birthday == "1980-01-02" and c.related[0].label == "spouse" and c.groups == ["Family"]


# --- iPhone AddressBook -------------------------------------------------------------------------

def make_addressbook(path: Path) -> None:
    from datetime import datetime, timezone
    no_year = (datetime(1604, 3, 15, tzinfo=timezone.utc) - datetime(2001, 1, 1, tzinfo=timezone.utc)).total_seconds()
    db = sqlite3.connect(path)
    db.executescript("""
    CREATE TABLE ABPerson (ROWID INTEGER PRIMARY KEY, First TEXT, Last TEXT, Middle TEXT, Organization TEXT,
        Department TEXT, Note TEXT, Birthday TEXT, JobTitle TEXT, Nickname TEXT, Prefix TEXT, Suffix TEXT,
        FirstPhonetic TEXT, MiddlePhonetic TEXT, LastPhonetic TEXT, StoreID INTEGER);
    CREATE TABLE ABMultiValue (UID INTEGER PRIMARY KEY, record_id INTEGER, property INTEGER, identifier INTEGER,
        label INTEGER, value TEXT);
    CREATE TABLE ABMultiValueLabel (ROWID INTEGER PRIMARY KEY, value TEXT);
    CREATE TABLE ABMultiValueEntry (parent_id INTEGER, key INTEGER, value TEXT);
    CREATE TABLE ABMultiValueEntryKey (ROWID INTEGER PRIMARY KEY, value TEXT);
    CREATE TABLE ABGroup (ROWID INTEGER PRIMARY KEY, Name TEXT);
    CREATE TABLE ABGroupMembers (UID INTEGER PRIMARY KEY, group_id INTEGER, member_type INTEGER, member_id INTEGER);
    CREATE TABLE ABStore (ROWID INTEGER PRIMARY KEY, Name TEXT, Type INTEGER);
    INSERT INTO ABStore VALUES (1, 'iCloud', 1), (2, 'Card', 0);
    INSERT INTO ABPerson (ROWID, First, Last, Organization, Note, Birthday, StoreID) VALUES
        (1, 'Aoife', 'Ní Bhriain', 'e-Doctor', 'Note, with; punctuation', '-631152000', 1),
        (2, 'Paweł', 'Kowalski', NULL, NULL, '{no_year}', 2);
    INSERT INTO ABMultiValueLabel VALUES (1, '_$!<Mobile>!$_'), (2, '_$!<Home>!$_'), (3, 'Shop line');
    INSERT INTO ABMultiValue VALUES (1, 1, 3, 0, 1, '+353 87 111 2222'), (2, 1, 3, 1, 3, '058 12345'),
        (3, 1, 4, 0, 2, 'aoife@example.ie'), (4, 1, 5, 0, 2, NULL), (5, 2, 3, 0, 1, '+48 600 100 200'),
        (6, 1, 22, 0, NULL, 'https://e-doctor.example');
    INSERT INTO ABMultiValueEntryKey VALUES (1, 'Street'), (2, 'City'), (3, 'ZIP'), (4, 'Country');
    INSERT INTO ABMultiValueEntry VALUES (4, 1, '1 Quay St'), (4, 2, 'Dungarvan'), (4, 3, 'X35'), (4, 4, 'Ireland');
    INSERT INTO ABGroup VALUES (1, 'Work');
    INSERT INTO ABGroupMembers VALUES (1, 1, 0, 1);
    """.replace("{no_year}", str(no_year)))
    db.commit()
    db.close()


def test_addressbook_reader(tmp_path):
    path = tmp_path / "AddressBook.sqlitedb"
    make_addressbook(path)
    img = tmp_path / "AddressBookImages.sqlitedb"
    db = sqlite3.connect(img)
    db.execute("CREATE TABLE ABFullSizeImage (ROWID INTEGER PRIMARY KEY, record_id INTEGER, crop_x, data BLOB)")
    db.execute("INSERT INTO ABFullSizeImage (record_id, data) VALUES (1, ?)", (PHOTO,))
    db.commit()
    db.close()
    people = {c.first: c for c in read_addressbook(path, img)}
    a = people["Aoife"]
    assert a.last == "Ní Bhriain" and a.company == "e-Doctor"
    assert a.birthday == "1981-01-01"
    assert [(p.value, p.label) for p in a.phones] == [("+353 87 111 2222", "mobile"), ("058 12345", "Shop line")]
    assert a.emails[0].label == "home"
    assert (a.addresses[0].street, a.addresses[0].city, a.addresses[0].country) == ("1 Quay St", "Dungarvan", "Ireland")
    assert a.groups == ["Work"] and a.accounts == ["iCloud"] and a.photo == PHOTO
    assert a.websites[0].value == "https://e-doctor.example"
    p = people["Paweł"]
    assert p.birthday == "--03-15"             # stored without a year (1604)
    assert p.accounts == ["Card"]


def test_apple_dates():
    assert apple_date(0) == "2001-01-01"
    assert apple_date("not a number") == ""
