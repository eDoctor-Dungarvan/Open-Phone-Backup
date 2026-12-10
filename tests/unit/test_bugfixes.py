"""Regression tests for critical/major/minor fixes and international contacts encoding."""

from __future__ import annotations

from datetime import datetime, timezone

from openpyxl import load_workbook

from openphonebackup.backends.android_adb import parse_stat_line
from openphonebackup.backends.base import DeviceInfo, RemoteEntry, Storage
from openphonebackup.contacts.model import Contact, Item, PostalAddress
from openphonebackup.contacts.sources.vcf_pickup import find_newest_vcf
from openphonebackup.contacts.vcard_read import parse_vcards
from openphonebackup.contacts.writers.csv_google import write_google_csv
from openphonebackup.contacts.writers.csv_outlook import write_outlook_csv
from openphonebackup.contacts.writers.csv_simple import write_simple_csv
from openphonebackup.contacts.writers.vcard import contact_to_vcard21, contact_to_vcard30
from openphonebackup.contacts.writers.xlsx import write_xlsx
from openphonebackup.core.devices import PhoneState, _is_wpd_disk_volume
from openphonebackup.core.job import Job
from openphonebackup.core.report import write_report
from openphonebackup.core.rules import load_rules
from openphonebackup.core.store import VERIFIED
from openphonebackup.platform.usb_hints import is_likely_phone_usb


def test_wpd_disk_volumes_are_ignored():
    assert _is_wpd_disk_volume(r"\\?\swd#wpdbusenum#{2195a139-75b4-11f0-9917-806e6f6e6963}#0000000008100000#{6ac27878}")
    assert _is_wpd_disk_volume(r"\\?\STORAGE#Volume#_??_USBSTOR#Disk")
    assert _is_wpd_disk_volume(r"\\?\USBSTOR#Disk&Ven_SanDisk")
    assert not _is_wpd_disk_volume(r"\\?\usb#vid_04e8&pid_6860&mi_00#7&1234#{6ac27878}")
    assert not _is_wpd_disk_volume(r"\\?\usb#vid_05ac&pid_12a8#00008110#{6ac27878}")


def test_usb_hints_filters_non_phone_pc_hardware():
    # Built-in PC hardware from vendors that also make phones must NOT trigger Charging Only.
    assert not is_likely_phone_usb("Bluetooth", "MediaTek Bluetooth Adapter", 0)
    assert not is_likely_phone_usb("Net", "MediaTek Wi-Fi 6E MT7922", 0)
    assert not is_likely_phone_usb("HIDClass", "ASUS ROG Gaming Mouse", 0)
    assert not is_likely_phone_usb("Camera", "Lenovo Integrated Camera", 0)
    assert not is_likely_phone_usb("USB", "Generic USB Hub", 0)
    assert not is_likely_phone_usb("DiskDrive", "Samsung Portable SSD T7", 0)
    # Real phone interfaces / missing ADB drivers MUST still match.
    assert is_likely_phone_usb("AndroidUsbDeviceClass", "Android ADB Interface", 28)
    assert is_likely_phone_usb("USBDevice", "SAMSUNG Mobile USB Composite Device", 0)
    assert is_likely_phone_usb("", "Unknown Android Device", 28)
    assert is_likely_phone_usb("WPD", "Apple iPhone", 0)


def test_locked_iphone_ptp_not_usable_without_storages():
    locked = PhoneState(platform="ios", status="ios_locked", wpd_pnp="pnp1", wpd_storages=0)
    assert locked.usable_backends() == []
    unlocked = PhoneState(platform="ios", status="ready", wpd_pnp="pnp1", wpd_storages=1)
    assert unlocked.usable_backends() == ["ptp"]


def test_parse_stat_line_handles_negative_mtime():
    parsed = parse_stat_line(b"512/-1//storage/emulated/0/DCIM/Camera/old.jpg")
    assert parsed == (512, 0, "/storage/emulated/0/DCIM/Camera/old.jpg")


def test_job_reopen_keeps_store_alive_and_inaccurate_mtime_keeps_verified(tmp_path):
    rules = load_rules()
    info = DeviceInfo("UID1", "android", "Samsung", "S24", "Android 14", "S24", 80)
    job = Job.create(tmp_path, info, "adb", rules)
    row = {
        "storage": "internal", "remote_path": "DCIM/Camera/IMG_1.jpg", "remote_dir": "DCIM/Camera",
        "size": 1000, "remote_mtime": 1700000000.0, "handle": "/storage/emulated/0/DCIM/Camera/IMG_1.jpg",
        "hidden_flag": 0, "media_type": "image", "ext": "jpg", "sniffed_ext": None,
        "category": "camera", "cat_group": "camera", "priority": 1, "category_dir": "Camera",
        "excluded_reason": None, "selected": 1, "group_id": None, "role": None, "ios_tag": None,
        "original_name": "IMG_1.jpg", "scan_gen": 1,
    }
    job.store.upsert_files([row], accurate_mtime=True)
    fid = job.store.scalar("SELECT id FROM file")
    job.store.update_file(fid, status=VERIFIED, dest_relpath="Camera/IMG_1.jpg")
    job.store.commit()

    # Simulate resuming over MTP where mtime differs by 1 hour: verified status MUST stay intact.
    mtp_row = dict(row, remote_mtime=1700003600.0, scan_gen=2)
    job.store.upsert_files([mtp_row], accurate_mtime=False)
    assert job.store.file(fid)["status"] == VERIFIED

    # Simulate drive disconnect & reconnect: reopen() keeps same Job object usable.
    job.reopen()
    assert job.store.file(fid)["status"] == VERIFIED
    job.close()


def test_international_contacts_csv_xlsx_vcard_and_xml_safety(tmp_path):
    """Popular international scripts (Polish, Irish, German, French, Spanish, Portuguese, Czech,
    Ukrainian) + illegal XML control characters survive export cleanly."""
    contacts = [
        Contact(first="Łukasz", last="Żółć", company="Müller Straße GmbH",
                phones=[Item("+48 600 111 222", "mobile")], emails=[Item("lukasz@example.pl", "home")],
                notes="Bad\x00ctrl\x0bchar\x1fkept clean"),
        Contact(first="François", last="Élodie-Peña", company="Café José & João",
                phones=[Item("+33 6 12 34 56 78", "mobile")],
                addresses=[PostalAddress("home", street="Rue de l'Église 4", city="Montréal", country="Canada")]),
        Contact(first="Олександр", last="Dvořák", company="Прага",
                phones=[Item("+420 777 888 999", "work")], emails=[Item("dvorak@example.cz", "work")]),
    ]
    for writer, fname, has_company in (
        (write_google_csv, "g.csv", True),
        (write_outlook_csv, "o.csv", True),
        (write_simple_csv, "s.csv", False),
    ):
        p = tmp_path / fname
        writer(contacts, p)
        raw = p.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM
        text = raw.decode("utf-8-sig")
        expected_names = ("Łukasz", "Żółć", "François", "Peña", "Олександр", "Dvořák")
        expected_companies = ("Müller", "João", "Прага") if has_company else ()
        for expected in expected_names + expected_companies:
            assert expected in text

    xlsx_path = tmp_path / "contacts.xlsx"
    write_xlsx(contacts, xlsx_path)
    wb = load_workbook(xlsx_path)
    ws = wb.active
    values = [cell.value for row in ws.iter_rows(min_row=2) for cell in row if cell.value]
    joined = " ".join(str(v) for v in values)
    for expected in ("Łukasz", "Müller Straße GmbH", "François", "Олександр", "Badctrlcharkept clean"):
        assert expected in joined

    for vtext in ("".join(contact_to_vcard30(c) for c in contacts),
                  "".join(contact_to_vcard21(c) for c in contacts)):
        parsed, errors = parse_vcards(vtext)
        assert not errors and len(parsed) == 3
        assert parsed[0].first == "Łukasz" and parsed[2].first == "Олександр"


def test_vcf_pickup_prefers_dated_over_undated():
    class _MiniBackend:
        def storages(self):
            return [Storage("internal", "Internal", None, None)]

        def walk(self, st, prune):
            yield RemoteEntry("internal", "Download/old_nodate.vcf", 100, None, "h1")
            yield RemoteEntry("internal", "Download/new_dated.vcf", 100,
                              datetime(2026, 10, 31, tzinfo=timezone.utc), "h2")

    picked = find_newest_vcf(_MiniBackend())
    assert picked is not None and picked.path == "Download/new_dated.vcf"


def test_report_custom_and_generic_shop_name(tmp_path):
    rules = load_rules()
    info = DeviceInfo("UID2", "ios", "Apple", "iPhone 15", "iOS 18", "My iPhone", 90)
    job = Job.create(tmp_path, info, "afc", rules)
    r_generic = tmp_path / "generic.html"
    write_report(job.store, job.folder, r_generic, shop_name="")
    h1 = r_generic.read_text(encoding="utf-8")
    assert "<h1>Phone backup report</h1>" in h1
    assert "e-Doctor" in h1 and "www.e-doctor.ie" in h1

    r_shop = tmp_path / "shop.html"
    write_report(job.store, job.folder, r_shop, shop_name="Rapid Phone Fix")
    h2 = r_shop.read_text(encoding="utf-8")
    assert "<h1>Rapid Phone Fix phone backup report</h1>" in h2
    job.close()
