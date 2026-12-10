import csv
import io
import os
from datetime import datetime, timezone

import pillow_heif
from PIL import Image

from helpers import new_job, run_to_end
from openphonebackup.core.convert import Converter, convert_one, jpg_relpath
from openphonebackup.core.report import write_all
from openphonebackup.platform.win_filetime import set_times


def make_heic(path, size=(64, 32), orientation=None):
    pillow_heif.register_heif_opener()
    img = Image.new("RGB", size, (255, 0, 0))
    for x in range(size[0] // 4):            # blue band on the left edge
        for y in range(size[1]):
            img.putpixel((x, y), (0, 0, 255))
    exif = Image.Exif()
    exif.get_ifd(0x8769)[0x9003] = "2025:01:02 03:04:05"
    if orientation:
        exif[0x0112] = orientation
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "HEIF", exif=exif.tobytes())


def test_jpg_relpath():
    assert jpg_relpath("Camera/IMG_1.HEIC") == "JPG copies/Camera/IMG_1.jpg"
    assert jpg_relpath("WhatsApp/Images/Sent/x.heif") == "JPG copies/WhatsApp/Images/Sent/x.jpg"


def test_orientation_applied_exactly_once(tmp_path):
    src = tmp_path / "IMG_1.HEIC"
    make_heic(src, orientation=6)                  # "rotate 90 CW" (portrait shot)
    when = datetime(2025, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    set_times(src, when)
    dst = tmp_path / "out" / "IMG_1.jpg"
    size = convert_one(str(src), str(dst))
    assert size == (32, 64)                        # pixels rotated once
    with Image.open(dst) as jpg:
        assert jpg.size == (32, 64)
        assert jpg.getexif().get(0x0112, 1) == 1   # viewers must not rotate again
        assert jpg.getexif().get_ifd(0x8769).get(0x9003) == "2025:01:02 03:04:05"
        r, g, b = jpg.convert("RGB").getpixel((16, 2))
        assert b > 200 and r < 60                  # left band is now at the top
    assert datetime.fromtimestamp(dst.stat().st_mtime, tz=timezone.utc) == when


def test_landscape_untouched(tmp_path):
    src = tmp_path / "IMG_2.HEIC"
    make_heic(src)
    dst = tmp_path / "IMG_2.jpg"
    assert convert_one(str(src), str(dst)) == (64, 32)


def test_converter_pool_and_report(tmp_path, rules):
    from openphonebackup.backends.base import BackendCaps
    from openphonebackup.backends.fake import FakePhone

    root = tmp_path / "iphone"
    make_heic(root / "DCIM/100APPLE/IMG_0001.HEIC", orientation=6)
    (root / "DCIM/100APPLE/IMG_0002.HEIC").write_bytes(b"\x00\x00\x00\x18ftypheic" + os.urandom(20_000))  # corrupt
    caps = BackendCaps(can_delete=False, can_remote_hash=False, accurate_mtime=True, sees_raw_filesystem=False)
    phone = FakePhone(storages={"afc": root}, platform="ios", caps=caps, manufacturer="Apple", model="iPhone 15")
    job = new_job(phone, tmp_path / "out", rules)
    run_to_end(job, phone)
    conv = Converter(job.store, job.folder, rules.types["heic"], workers=1)
    assert conv.submit_missing() == 2
    conv.wait()
    conv.shutdown()
    statuses = dict(job.store.query("SELECT f.original_name, c.status FROM conversion c JOIN file f ON f.id = c.file_id"))
    assert statuses == {"IMG_0001.HEIC": "done", "IMG_0002.HEIC": "failed"}
    assert (job.folder / "JPG copies/Camera/IMG_0001.jpg").exists()
    # The corrupt original is still backed up
    assert (job.folder / "Camera/IMG_0002.HEIC").exists()

    job.mark_complete()
    report = write_all(job.store, job.folder, contacts={"ok": False, "reason": "Not asked for."})
    html = report.read_text(encoding="utf-8")
    assert "e-Doctor" in html and "iPhone 15" in html and "JPG copies could not be made" in html
    info = job.folder / "_backup-info"
    manifest = list(csv.DictReader(io.StringIO((info / "manifest.csv").read_text(encoding="utf-8-sig"))))
    assert len(manifest) == job.store.scalar("SELECT COUNT(*) FROM file")
    errors = (info / "errors.csv").read_text(encoding="utf-8-sig")
    assert "jpg_copy_failed" in errors
