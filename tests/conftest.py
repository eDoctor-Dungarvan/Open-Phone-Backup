from __future__ import annotations

import io
import os
from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image

from openphonebackup.backends.fake import FakePhone
from openphonebackup.core.rules import load_rules

WA = "Android/media/com.whatsapp/WhatsApp/Media"


def jpeg_bytes(size=(64, 48), color=(200, 30, 30), exif_date: str | None = None,
               pad_to: int | None = None) -> bytes:
    img = Image.new("RGB", size, color)
    exif = Image.Exif()
    if exif_date:
        exif[0x0132] = exif_date               # DateTime (IFD0)
        exif.get_ifd(0x8769)[0x9003] = exif_date  # DateTimeOriginal
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif.tobytes(), quality=90)
    data = buf.getvalue()
    if pad_to and len(data) < pad_to:
        # Valid JPEG followed by padding (viewers ignore bytes after EOI).
        data += os.urandom(pad_to - len(data))
    return data


def png_bytes(size=(40, 40), color=(0, 120, 255)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def mp4_bytes(n: int = 50_000) -> bytes:
    return b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + os.urandom(n)


def write(root: Path, rel: str, data: bytes, mtime: datetime | None = None) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    if mtime:
        ts = mtime.timestamp()
        os.utime(p, (ts, ts))
    return p


@pytest.fixture
def rules():
    return load_rules()


@pytest.fixture
def android_phone(tmp_path) -> FakePhone:
    """A small but realistic Android phone."""
    internal = tmp_path / "phone" / "internal"
    sd = tmp_path / "phone" / "sd"
    big = jpeg_bytes(exif_date="2023:06:01 10:00:00", pad_to=300_000)
    write(internal, "DCIM/Camera/IMG_20230601_100000.jpg", big)
    write(internal, "DCIM/Camera/20240102_090807.jpg", jpeg_bytes(color=(1, 2, 3), pad_to=40_000))
    write(internal, "DCIM/Camera/VID_20240103_101010.mp4", mp4_bytes(200_000))
    write(internal, "DCIM/Camera/.trashed-1700000000-IMG_1.jpg", jpeg_bytes(color=(9, 9, 9), pad_to=20_000))
    write(internal, "DCIM/Camera/.pending-1700000000-IMG_2.jpg", jpeg_bytes(color=(8, 8, 8), pad_to=20_000))
    write(internal, "DCIM/.thumbnails/123.jpg", jpeg_bytes(color=(7, 7, 7), pad_to=20_000))
    write(internal, "DCIM/Screenshots/Screenshot_20241031-194500.png", png_bytes() + os.urandom(15_000))
    write(internal, f"{WA}/WhatsApp Images/IMG-20241031-WA0001.jpg", jpeg_bytes(color=(10, 10, 10), pad_to=30_000))
    # Same content as the camera photo: a duplicate, Camera wins (higher priority).
    write(internal, f"{WA}/WhatsApp Images/IMG-20230601-WA0007.jpg", big)
    write(internal, f"{WA}/WhatsApp Images/Sent/IMG-20241030-WA0002.jpg", jpeg_bytes(color=(11, 11, 11), pad_to=30_000))
    write(internal, f"{WA}/WhatsApp Images/Sent/.nomedia", b"")
    write(internal, f"{WA}/WhatsApp Video/VID-20241031-WA0003.mp4", mp4_bytes(80_000))
    write(internal, f"{WA}/.Statuses/abc.jpg", jpeg_bytes(color=(12, 12, 12), pad_to=30_000))
    write(internal, f"{WA}/WhatsApp Stickers/s1.webp", b"RIFF\x00\x00\x00\x00WEBPVP8 " + os.urandom(20_000))
    write(internal, "Pictures/Instagram/insta1.jpg", jpeg_bytes(color=(13, 13, 13), pad_to=30_000))
    write(internal, "Pictures/icons/icon.png", png_bytes((8, 8)))           # small image
    write(internal, "Pictures/AppCache/.nomedia", b"")
    write(internal, "Pictures/AppCache/sticker.png", png_bytes() + os.urandom(20_000))
    write(internal, "Download/photo_no_ext", jpeg_bytes(color=(14, 14, 14), pad_to=30_000))  # sniffed
    write(internal, "Download/manual.pdf", b"%PDF-1.4 " + os.urandom(1000))  # not media
    write(internal, "Android/data/com.game/files/pic.jpg", jpeg_bytes(color=(15, 15, 15), pad_to=30_000))
    write(internal, "Android/obb/com.game/main.obb", os.urandom(1000))
    write(internal, "Music/song.mp3", b"ID3" + os.urandom(30_000))
    write(internal, "Ringtones/ring.mp3", b"ID3" + os.urandom(10_000))
    write(internal, "Documents/scan.jpg", jpeg_bytes(color=(16, 16, 16), pad_to=30_000))
    write(internal, "DCIM/Camera/empty.jpg", b"")
    write(sd, "DCIM/Camera/IMG_20220101_120000.jpg", jpeg_bytes(color=(17, 17, 17), pad_to=60_000))
    return FakePhone(storages={"internal": internal, "sd:1234-ABCD": sd}, uid="FAKEANDROID1",
                     model="Galaxy Test", manufacturer="Samsung")
