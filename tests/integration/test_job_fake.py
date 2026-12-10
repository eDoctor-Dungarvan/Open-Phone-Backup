"""End-to-end jobs against the FakeBackend with failure injection (plan section 19)."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import time
from datetime import datetime
from pathlib import Path

import pytest

from conftest import jpeg_bytes, mp4_bytes, write
from helpers import assert_all_done, manifest, new_job, run_to_end
from openphonebackup.backends.base import BackendCaps
from openphonebackup.backends.fake import FakePhone
from openphonebackup.core import transfer as transfer_mod
from openphonebackup.core.job import Job, JobOptions
from openphonebackup.core.transfer import (
    PAUSE_DEVICE_GONE, PAUSE_DISK_FULL, PAUSE_DRIVE_REMOVED, PAUSE_STALLED, Control, JobPaused,
)


def test_full_job(android_phone, tmp_path, rules):
    job = new_job(android_phone, tmp_path / "out", rules)
    assert run_to_end(job, android_phone) == []
    assert_all_done(job)
    by_path = {r["remote_path"]: r for r in job.store.query("SELECT * FROM file")}
    cam = by_path["DCIM/Camera/IMG_20230601_100000.jpg"]
    dup = by_path["Android/media/com.whatsapp/WhatsApp/Media/WhatsApp Images/IMG-20230601-WA0007.jpg"]
    assert cam["status"] == "verified" and cam["dest_relpath"] == "Camera/IMG_20230601_100000.jpg"
    assert dup["status"] == "skipped_duplicate" and dup["duplicate_of"] == cam["id"]
    assert by_path["Download/photo_no_ext"]["dest_relpath"] == "Downloads/photo_no_ext.jpg"
    # SD card content lands in the same category folder
    assert by_path["DCIM/Camera/IMG_20220101_120000.jpg"]["storage"] == "sd:1234-ABCD"
    assert by_path["DCIM/Camera/IMG_20220101_120000.jpg"]["dest_relpath"] == "Camera/IMG_20220101_120000.jpg"
    # Excluded and not-media files are never copied
    assert by_path["DCIM/Camera/.trashed-1700000000-IMG_1.jpg"]["status"] == "excluded"
    assert by_path["Music/song.mp3"]["status"] == "excluded"          # audio off by default
    assert "Android/obb/com.game/main.obb" not in by_path            # pruned
    assert not (job.folder / "Other" / "Android").exists()            # empty folders not created
    # Original bytes are untouched
    src = android_phone.storages["internal"] / "DCIM/Camera/IMG_20230601_100000.jpg"
    assert (job.folder / "Camera/IMG_20230601_100000.jpg").read_bytes() == src.read_bytes()
    # Staging is clean
    assert list((job.folder / "_backup-info/incoming").iterdir()) == []


def test_file_dates_set_from_filename(android_phone, tmp_path, rules):
    job = new_job(android_phone, tmp_path / "out", rules)
    run_to_end(job, android_phone)
    p = job.folder / "Camera/20240102_090807.jpg"
    assert datetime.fromtimestamp(p.stat().st_mtime) == datetime(2024, 1, 2, 9, 8, 7)
    if os.name == "nt":
        assert datetime.fromtimestamp(p.stat().st_birthtime) == datetime(2024, 1, 2, 9, 8, 7)


@pytest.mark.parametrize("fraction", [0.10, 0.50, 0.99])
def test_disconnect_mid_large_file_then_resume(tmp_path, rules, fraction):
    phone_dir = tmp_path / "phone"
    big = jpeg_bytes(pad_to=3_000_000)
    write(phone_dir, "DCIM/Camera/IMG_20240101_101010.jpg", big)
    write(phone_dir, "DCIM/Camera/IMG_20240101_101011.jpg", jpeg_bytes(color=(1, 1, 1), pad_to=50_000))
    phone = FakePhone(storages={"internal": phone_dir})
    clean = new_job(phone, tmp_path / "clean", rules)
    run_to_end(clean, phone)

    phone2 = FakePhone(storages={"internal": phone_dir}, disconnect_after_bytes=int(len(big) * fraction))
    job = new_job(phone2, tmp_path / "out", rules)
    pauses = run_to_end(job, phone2)
    assert [p.reason for p in pauses] == [PAUSE_DEVICE_GONE]
    assert_all_done(job)
    assert [m[2:] for m in manifest(job)] == [m[2:] for m in manifest(clean)]


def test_three_forced_disconnects(android_phone, tmp_path, rules):
    """Acceptance: resume after 3 forced disconnects finishes with every file verified."""
    job = new_job(android_phone, tmp_path / "out", rules)
    cuts = iter([150_000, 250_000, 120_000])

    def replug_with_next_cut(_p):
        android_phone.replug()
        android_phone.disconnect_after_bytes = next(cuts, None)
        android_phone.bytes_read = 0

    android_phone.disconnect_after_bytes = 100_000
    pauses = run_to_end(job, android_phone, on_pause=replug_with_next_cut)
    assert len(pauses) >= 3
    assert_all_done(job)
    statuses = {r[0] for r in job.store.query("SELECT DISTINCT status FROM file WHERE status != 'excluded'")}
    assert statuses <= {"verified", "skipped_duplicate"}


def test_stall_is_retried(android_phone, tmp_path, rules):
    android_phone.stall_paths = {"internal:DCIM/Camera/VID_20240103_101010.mp4"}
    job = new_job(android_phone, tmp_path / "out", rules)
    pauses = run_to_end(job, android_phone, stall_seconds=0.3)
    assert pauses == []
    assert_all_done(job)
    row = job.store.query_one("SELECT status FROM file WHERE remote_path LIKE '%VID_20240103%'")
    assert row["status"] == "verified"


def test_permanent_stall_pauses_job(tmp_path, rules):
    phone_dir = tmp_path / "phone"
    write(phone_dir, "DCIM/Camera/IMG_20240101_101010.jpg", jpeg_bytes(pad_to=50_000))
    phone = FakePhone(storages={"internal": phone_dir}, stall_once=False,
                      stall_paths={"internal:DCIM/Camera/IMG_20240101_101010.jpg"})
    job = new_job(phone, tmp_path / "out", rules)
    with pytest.raises(JobPaused) as exc:
        job.transfer(phone.open(), Control(), stall_seconds=0.2, reconnect=phone.open)
    assert exc.value.reason == PAUSE_STALLED
    assert job.store.query_one("SELECT status FROM file")["status"] == "pending"


def test_vanished_and_read_errors(android_phone, tmp_path, rules, monkeypatch):
    monkeypatch.setattr(transfer_mod.TransferOptions, "retry_backoff", (0.01, 0.01, 0.01))
    android_phone.vanish_paths = {"internal:Pictures/Instagram/insta1.jpg"}
    android_phone.read_errors = {
        "internal:DCIM/Camera/20240102_090807.jpg": 2,        # recovers on 3rd try
        "internal:Documents/scan.jpg": -1,                     # never readable
    }
    job = new_job(android_phone, tmp_path / "out", rules)
    run_to_end(job, android_phone)
    st = {r["remote_path"]: r for r in job.store.query("SELECT remote_path, status, error FROM file")}
    assert st["Pictures/Instagram/insta1.jpg"]["status"] == "vanished"
    assert st["DCIM/Camera/20240102_090807.jpg"]["status"] == "verified"
    assert st["Documents/scan.jpg"]["status"] == "failed"
    assert "could not read" in st["Documents/scan.jpg"]["error"]
    assert_all_done(job)


def test_disk_full_pauses_then_continues(android_phone, tmp_path, rules, monkeypatch):
    job = new_job(android_phone, tmp_path / "out", rules)
    monkeypatch.setattr(transfer_mod, "free_bytes", lambda p: 100 * 1024 * 1024)
    with pytest.raises(JobPaused) as exc:
        job.transfer(android_phone.open(), Control())
    assert exc.value.reason == PAUSE_DISK_FULL
    monkeypatch.setattr(transfer_mod, "free_bytes", lambda p: 500 * 1024 ** 3)
    run_to_end(job, android_phone)
    assert_all_done(job)


def test_target_drive_removed(android_phone, tmp_path, rules, monkeypatch):
    job = new_job(android_phone, tmp_path / "out", rules)
    real_open = transfer_mod.open_staging
    calls = {"n": 0}

    def flaky_open(path):
        calls["n"] += 1
        if calls["n"] == 3:   # drive unplugged while the 3rd file starts
            raise OSError(None, "The device is not ready", None, 21)
        return real_open(path)

    monkeypatch.setattr(transfer_mod, "open_staging", flaky_open)
    with pytest.raises(JobPaused) as exc:
        job.transfer(android_phone.open(), Control())
    assert exc.value.reason == PAUSE_DRIVE_REMOVED
    assert job.meta["status"] == "paused"
    run_to_end(job, android_phone)
    assert_all_done(job)


def test_operator_pause_and_cancel_keep_job_resumable(android_phone, tmp_path, rules):
    android_phone.bytes_per_second = 2_000_000
    job = new_job(android_phone, tmp_path / "out", rules)
    ctl = Control()

    class PauseAfterFirst(transfer_mod.TransferEvents):
        def file_copied(self, fid, dest_path):
            ctl.pause.set()

    with pytest.raises(JobPaused):
        job.transfer(android_phone.open(), ctl, PauseAfterFirst())
    assert job.store.count_by_status().get("pending", 0) > 0
    android_phone.bytes_per_second = None
    run_to_end(job, android_phone)
    assert_all_done(job)


def test_strict_verification_uses_phone_hash(android_phone, tmp_path, rules):
    job = new_job(android_phone, tmp_path / "out", rules, JobOptions(verify="strict"))
    run_to_end(job, android_phone)
    assert_all_done(job)
    rows = job.store.query("SELECT verify_level, remote_hash, sha256 FROM file WHERE status = 'verified'")
    assert rows and all(r["verify_level"] == "strict" for r in rows)
    assert all(r["remote_hash"] == f"sha256:{r['sha256']}" for r in rows)


def test_adb_prehash_skips_duplicate_transfer(android_phone, tmp_path, rules):
    job = new_job(android_phone, tmp_path / "out", rules)
    run_to_end(job, android_phone)
    dup_key = "internal:Android/media/com.whatsapp/WhatsApp/Media/WhatsApp Images/IMG-20230601-WA0007.jpg"
    assert dup_key not in android_phone.reads          # never transferred
    assert android_phone.hash_calls >= 2


def test_rename_and_month_layout(android_phone, tmp_path, rules):
    job = new_job(android_phone, tmp_path / "out", rules, JobOptions(rename_to_date=True, layout="month"))
    run_to_end(job, android_phone)
    row = job.store.query_one("SELECT dest_relpath FROM file WHERE remote_path = 'DCIM/Camera/20240102_090807.jpg'")
    assert row["dest_relpath"] == "Camera/2024-01/2024-01-02_09-08-07_20240102_090807.jpg"


def test_incremental_rescan_copies_only_new(android_phone, tmp_path, rules):
    job = new_job(android_phone, tmp_path / "out", rules)
    run_to_end(job, android_phone)
    before = job.store.count_by_status()
    write(android_phone.storages["internal"], "DCIM/Camera/IMG_20261031_120000.jpg",
          jpeg_bytes(color=(99, 1, 1), pad_to=40_000))
    be = android_phone.open()
    job.scan(be)
    job.start(job.options())
    android_phone.reads.clear()
    run_to_end(job, android_phone)
    assert android_phone.reads == ["internal:DCIM/Camera/IMG_20261031_120000.jpg"]
    assert job.store.count_by_status()["verified"] == before["verified"] + 1


def test_fat32_skips_huge_files(android_phone, tmp_path, rules, monkeypatch):
    monkeypatch.setattr("openphonebackup.core.job.is_fat32", lambda p: True)
    monkeypatch.setattr(transfer_mod, "FAT32_MAX_FILE", 250_000)
    job = new_job(android_phone, tmp_path / "out", rules)
    run_to_end(job, android_phone)
    row = job.store.query_one("SELECT status, error FROM file WHERE remote_path = 'DCIM/Camera/IMG_20230601_100000.jpg'")
    assert (row["status"], row["error"]) == ("failed", "fat32")


# --- iPhone ---------------------------------------------------------------------------------


@pytest.fixture
def iphone(tmp_path) -> FakePhone:
    import pillow_heif
    from PIL import Image

    root = tmp_path / "iphone"
    heic = root / "DCIM/100APPLE/IMG_0001.HEIC"
    heic.parent.mkdir(parents=True)
    exif = Image.Exif()
    exif.get_ifd(0x8769)[0x9003] = "2025:07:08 09:10:11"
    pillow_heif.register_heif_opener()
    Image.new("RGB", (64, 48), (10, 200, 10)).save(heic, "HEIF", exif=exif.tobytes())
    write(root, "DCIM/100APPLE/IMG_0001.MOV", b"\x00\x00\x00\x14ftypqt  \x00\x00\x00\x00" + os.urandom(40_000))
    write(root, "DCIM/100APPLE/IMG_O0001.AAE", b"<?xml version='1.0'?><plist/>")
    write(root, "DCIM/100APPLE/IMG_0002.PNG", jpeg_bytes(color=(5, 5, 5), pad_to=20_000))
    # Counter restarted after IMG_9999: same name in another folder, different content
    write(root, "DCIM/101APPLE/IMG_0001.JPG", jpeg_bytes(color=(6, 6, 6), pad_to=20_000))
    write(root, "DCIM/101APPLE/IMG_0001.HEIC", jpeg_bytes(color=(7, 7, 7), pad_to=20_000))
    write(root, "PhotoData/Mutations/DCIM/100APPLE/IMG_0001/Adjustments/FullSizeRender.heic",
          jpeg_bytes(color=(8, 8, 8), pad_to=20_000))
    write(root, "PhotoData/Mutations/DCIM/100APPLE/IMG_0001/Adjustments/PenultimateFullSizeRender.jpg",
          jpeg_bytes(color=(9, 9, 9), pad_to=20_000))
    caps = BackendCaps(can_delete=False, can_remote_hash=False, accurate_mtime=True, sees_raw_filesystem=False)
    return FakePhone(storages={"afc": root}, platform="ios", uid="00008110-000A1B2C3D4E5F60",
                     model="iPhone 15", manufacturer="Apple", caps=caps)


def test_iphone_live_photo_group(iphone, tmp_path, rules):
    from openphonebackup.platform.exiftool import ExifTool
    from openphonebackup.resources import exiftool_exe

    job = new_job(iphone, tmp_path / "out", rules, JobOptions(rename_to_date=True))
    with ExifTool(exiftool_exe()) as et:
        run_to_end(job, iphone, exiftool=et)
    assert_all_done(job)
    rows = {r["remote_path"]: r for r in job.store.query("SELECT * FROM file")}
    lead = rows["DCIM/100APPLE/IMG_0001.HEIC"]
    assert lead["role"] == "leader" and lead["date_source"] == "exif"
    prefix = "Camera/2025-07-08_09-10-11_"
    assert lead["dest_relpath"] == prefix + "IMG_0001.HEIC"
    assert rows["DCIM/100APPLE/IMG_0001.MOV"]["dest_relpath"] == prefix + "IMG_0001.MOV"
    assert rows["DCIM/100APPLE/IMG_O0001.AAE"]["dest_relpath"] == prefix + "IMG_O0001.AAE"
    render = rows["PhotoData/Mutations/DCIM/100APPLE/IMG_0001/Adjustments/FullSizeRender.heic"]
    assert render["role"] == "render"
    assert render["dest_relpath"] == prefix + "IMG_0001_edited.heic"
    assert "PhotoData/Mutations/DCIM/100APPLE/IMG_0001/Adjustments/PenultimateFullSizeRender.jpg" not in rows
    for r in rows.values():
        if r["remote_dir"].startswith("DCIM/100APPLE/") or r["remote_path"].startswith("DCIM/100APPLE/IMG_0001"):
            pass
    members = [r for r in rows.values() if r["group_id"] == lead["id"]]
    assert len(members) == 4   # leader + MOV + AAE + render


def test_iphone_name_clash_after_flatten(iphone, tmp_path, rules):
    job = new_job(iphone, tmp_path / "out", rules)
    run_to_end(job, iphone)
    dests = sorted(r[0] for r in job.store.query("SELECT dest_relpath FROM file WHERE status = 'verified'"))
    assert "Camera/IMG_0001.HEIC" in dests and "Camera/IMG_0001 (2).HEIC" in dests
    assert "Camera/IMG_0001.JPG" in dests


# --- kill the process mid-job ----------------------------------------------------------------

WORKER = textwrap.dedent("""
    import sys
    from pathlib import Path
    sys.path[:0] = [{src!r}, {tests!r}]
    from openphonebackup.backends.fake import FakePhone
    from openphonebackup.core.job import Job
    from openphonebackup.core.rules import load_rules
    from openphonebackup.core.transfer import Control
    phone = FakePhone(storages={{"internal": Path({phone!r})}}, bytes_per_second=1_500_000)
    job = Job.open(Path({job!r}), load_rules())
    print("started", flush=True)
    job.transfer(phone.open(), Control())
""")


def test_kill_mid_job_then_resume(tmp_path, rules):
    phone_dir = tmp_path / "phone"
    for i in range(12):
        write(phone_dir, f"DCIM/Camera/IMG_20240101_1010{i:02d}.jpg", jpeg_bytes(color=(i, 0, 0), pad_to=400_000))
    write(phone_dir, "DCIM/Camera/VID_20240101_101099.mp4", mp4_bytes(1_000_000))
    phone = FakePhone(storages={"internal": phone_dir})

    clean = new_job(phone, tmp_path / "clean", rules)
    run_to_end(clean, phone)

    job = new_job(phone, tmp_path / "out", rules)
    folder = job.folder
    job.close()
    src = str(Path(__file__).resolve().parents[2] / "src")
    script = WORKER.format(src=src, tests=str(Path(__file__).resolve().parents[1]),
                           phone=str(phone_dir), job=str(folder))
    proc = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdout.readline().strip() == b"started"
    time.sleep(1.5)
    proc.kill()
    proc.wait()

    job = Job.open(folder, rules)
    done_before = job.store.count_by_status()
    assert done_before.get("pending", 0) + done_before.get("copying", 0) > 0, done_before
    run_to_end(job, phone)
    assert_all_done(job)
    assert [m[2:] for m in manifest(job)] == [m[2:] for m in manifest(clean)]
