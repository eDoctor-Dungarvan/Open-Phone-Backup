import sqlite3

from conftest import jpeg_bytes, write
from helpers import new_job, run_to_end
from openphonebackup.backends.base import BackendCaps
from openphonebackup.backends.fake import FakePhone
from openphonebackup.core.ios_library import read_library


def make_photos_db(path, rows, extra_cloud_only=0, table="ZASSET"):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute(f"CREATE TABLE {table} (Z_PK INTEGER PRIMARY KEY, ZDIRECTORY TEXT, ZFILENAME TEXT, "
               "ZTRASHEDSTATE INTEGER, ZHIDDEN INTEGER)")
    db.executemany(f"INSERT INTO {table} (ZDIRECTORY, ZFILENAME, ZTRASHEDSTATE, ZHIDDEN) VALUES (?, ?, ?, ?)", rows)
    for i in range(extra_cloud_only):
        db.execute(f"INSERT INTO {table} (ZDIRECTORY, ZFILENAME, ZTRASHEDSTATE, ZHIDDEN) VALUES (?, ?, 0, 0)",
                   (f"DCIM/1{i:02d}APPLE", f"CLOUD_{i}.HEIC"))
    db.commit()
    db.close()


def test_read_library(tmp_path):
    db = tmp_path / "Photos.sqlite"
    make_photos_db(db, [("DCIM/100APPLE", "IMG_0001.HEIC", 0, 0), ("DCIM/100APPLE", "IMG_0002.PNG", 1, 0),
                        ("DCIM/100APPLE", "IMG_0003.JPG", 0, 1)])
    info = read_library(db)
    assert info["asset_count"] == 2
    assert info["tags"][("DCIM/100APPLE", "IMG_0001.HEIC")] == "normal"
    assert info["tags"][("DCIM/100APPLE", "IMG_0002.PNG")] == "recently_deleted"
    assert info["tags"][("DCIM/100APPLE", "IMG_0003.JPG")] == "hidden"


def test_read_library_old_and_broken_schemas(tmp_path):
    db = tmp_path / "old.sqlite"
    make_photos_db(db, [("DCIM/100APPLE", "IMG_0001.JPG", 0, 0)], table="ZGENERICASSET")
    assert read_library(db)["table"] == "ZGENERICASSET"
    weird = tmp_path / "weird.sqlite"
    con = sqlite3.connect(weird)
    con.execute("CREATE TABLE ZSOMETHING (x)")
    con.commit()
    con.close()
    assert read_library(weird) is None
    junk = tmp_path / "junk.sqlite"
    junk.write_bytes(b"not a database at all" * 100)
    assert read_library(junk) is None


def test_scan_tags_files_and_warns_about_icloud(tmp_path, rules):
    root = tmp_path / "iphone"
    write(root, "DCIM/100APPLE/IMG_0001.HEIC", jpeg_bytes(pad_to=20_000))
    write(root, "DCIM/100APPLE/IMG_0001.MOV", b"\x00\x00\x00\x14ftypqt  " + b"\x00" * 20_000)
    write(root, "DCIM/100APPLE/IMG_0002.PNG", jpeg_bytes(color=(1, 1, 1), pad_to=20_000))
    write(root, "DCIM/100APPLE/IMG_0004.JPG", jpeg_bytes(color=(2, 2, 2), pad_to=20_000))   # orphan
    make_photos_db(root / "PhotoData/Photos.sqlite",
                   [("DCIM/100APPLE", "IMG_0001.HEIC", 0, 0), ("DCIM/100APPLE", "IMG_0002.PNG", 1, 0)],
                   extra_cloud_only=40)
    caps = BackendCaps(can_delete=False, can_remote_hash=False, accurate_mtime=True, sees_raw_filesystem=False)
    phone = FakePhone(storages={"afc": root}, platform="ios", caps=caps, manufacturer="Apple", model="iPhone")
    job = new_job(phone, tmp_path / "out", rules)
    run_to_end(job, phone)
    rows = {r["remote_path"]: r for r in job.store.query("SELECT * FROM file")}
    assert rows["DCIM/100APPLE/IMG_0001.HEIC"]["ios_tag"] == "normal"
    assert rows["DCIM/100APPLE/IMG_0001.MOV"]["ios_tag"] == "normal"          # follows its photo
    assert rows["DCIM/100APPLE/IMG_0002.PNG"]["dest_relpath"] == "_Not in Photos library/IMG_0002.PNG"
    assert rows["DCIM/100APPLE/IMG_0004.JPG"]["ios_tag"] == "not_in_library"
    assert rows["DCIM/100APPLE/IMG_0001.HEIC"]["dest_relpath"] == "Camera/IMG_0001.HEIC"
    notices = {n["kind"]: n["message"] for n in job.store.notices()}
    assert "About 40 photos are only in iCloud" in notices["icloud"]
