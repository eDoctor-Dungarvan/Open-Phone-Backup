from datetime import datetime, timedelta, timezone

import pytest

from openphonebackup.core.dates import (
    SOURCE_EXIF, SOURCE_FILENAME, SOURCE_MTIME, best_date, from_filename, from_metadata,
    parse_exif_datetime, sane,
)


def local(*args):
    return datetime(*args).astimezone()


# Every row of plan table 11.3
FILENAME_CASES = [
    ("IMG_20261031_194500.jpg", local(2026, 10, 31, 19, 45, 0)),
    ("VID_20261031_194500.mp4", local(2026, 10, 31, 19, 45, 0)),
    ("PANO_20261031_194500.jpg", local(2026, 10, 31, 19, 45, 0)),
    ("MVIMG_20261031_194500.jpg", local(2026, 10, 31, 19, 45, 0)),
    ("BURST_20261031_194500.jpg", local(2026, 10, 31, 19, 45, 0)),
    ("PXL_20261031_194500123.jpg", local(2026, 10, 31, 19, 45, 0, 123000)),
    ("PXL_20261031_194500123.MP.jpg", local(2026, 10, 31, 19, 45, 0, 123000)),
    ("20261031_194500.jpg", local(2026, 10, 31, 19, 45, 0)),
    ("Screenshot_20261031-194500.png", local(2026, 10, 31, 19, 45, 0)),
    ("Screenshot_20261031_194500_WhatsApp.jpg", local(2026, 10, 31, 19, 45, 0)),
    ("Screenshot_2026-10-31-19-45-00-123_com.app.jpg", local(2026, 10, 31, 19, 45, 0)),
    ("IMG-20261031-WA0001.jpg", local(2026, 10, 31, 12, 0, 0)),
    ("VID-20261031-WA0001.mp4", local(2026, 10, 31, 12, 0, 0)),
    ("AUD-20261031-WA0001.opus", local(2026, 10, 31, 12, 0, 0)),
    ("PTT-20261031-WA0001.opus", local(2026, 10, 31, 12, 0, 0)),
    ("STK-20261031-WA0001.webp", local(2026, 10, 31, 12, 0, 0)),
    ("photo_2026-10-31_19-45-00.jpg", local(2026, 10, 31, 19, 45, 0)),
    ("signal-2026-10-31-194500.jpg", local(2026, 10, 31, 19, 45, 0)),
    ("Screen_Recording_20261031_194500.mp4", local(2026, 10, 31, 19, 45, 0)),
    ("RPReplay_Final1793475900.MP4", datetime.fromtimestamp(1793475900, tz=timezone.utc)),
]

NOW = datetime(2026, 11, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize("name,expected", FILENAME_CASES)
def test_filename_dates(rules, name, expected):
    got = from_filename(name, rules.filename_dates, now=NOW)
    assert got == expected


@pytest.mark.parametrize("name", [
    "IMG_1234.HEIC", "DSC_0001.JPG", "photo.jpg", "IMG_20261399_194500.jpg",  # month 13
    "IMG_19800101_120000.jpg",       # before 1995: rejected
    "IMG_20991231_120000.jpg",       # future: rejected
    "Screenshot_abc.png", "20261031.jpg", "RPReplay_Final12.MP4", "",
])
def test_filename_junk(rules, name):
    assert from_filename(name, rules.filename_dates, now=NOW) is None


def test_parse_exif_datetime():
    assert parse_exif_datetime("2026:10:31 19:45:00") == local(2026, 10, 31, 19, 45)
    tz2 = timezone(timedelta(hours=2))
    assert parse_exif_datetime("2026:10:31 19:45:00+02:00") == datetime(2026, 10, 31, 19, 45, tzinfo=tz2)
    assert parse_exif_datetime("2026:10:31 19:45:00", "123", "+02:00") == \
        datetime(2026, 10, 31, 19, 45, 0, 123000, tzinfo=tz2)
    assert parse_exif_datetime("2026:10:31 19:45:00Z") == datetime(2026, 10, 31, 19, 45, tzinfo=timezone.utc)
    assert parse_exif_datetime("2026:10:31 19:45:00.5-05:00").microsecond == 500000
    for junk in ("0000:00:00 00:00:00", "", "    :  :     :  :  ", None, 12345, "2026:02:30 10:00:00"):
        assert parse_exif_datetime(junk) is None


def test_sanity_window():
    assert not sane(datetime(1970, 1, 1, tzinfo=timezone.utc), NOW)
    assert not sane(datetime(1994, 12, 31, tzinfo=timezone.utc), NOW)
    assert sane(datetime(1995, 1, 1, tzinfo=timezone.utc), NOW)
    assert sane(NOW + timedelta(hours=23), NOW)
    assert not sane(NOW + timedelta(days=2), NOW)
    assert not sane(datetime(2080, 1, 1, tzinfo=timezone.utc), NOW)


def test_metadata_priority_photo():
    meta = {"EXIF:DateTimeOriginal": "2024:05:06 07:08:09", "EXIF:OffsetTimeOriginal": "+01:00",
            "EXIF:CreateDate": "2020:01:01 00:00:00",
            "QuickTime:CreateDate": "2019:01:01 00:00:00"}
    dt = from_metadata(meta, "image", NOW)
    assert dt == datetime(2024, 5, 6, 7, 8, 9, tzinfo=timezone(timedelta(hours=1)))


def test_metadata_priority_video():
    meta = {"QuickTime:CreationDate": "2024:05:06 07:08:09+01:00",
            "QuickTime:CreateDate": "2024:05:06 06:08:09+00:00"}
    assert from_metadata(meta, "video", NOW) == datetime(2024, 5, 6, 6, 8, 9, tzinfo=timezone.utc)
    # Phone clock wrong (1970): fall through to the next tag
    meta = {"QuickTime:CreationDate": "1970:01:01 00:00:00+00:00",
            "QuickTime:CreateDate": "2023:03:03 03:03:03+00:00"}
    assert from_metadata(meta, "video", NOW).year == 2023


def test_best_date_source_priority(rules):
    mtime = datetime(2025, 1, 1, tzinfo=timezone.utc)
    exif = {"EXIF:DateTimeOriginal": "2024:05:06 07:08:09"}
    assert best_date(exif, "IMG_20230101_000000.jpg", "image", mtime, rules.filename_dates, NOW).source == SOURCE_EXIF
    assert best_date({}, "IMG_20230101_000000.jpg", "image", mtime, rules.filename_dates, NOW).source == SOURCE_FILENAME
    assert best_date(None, "IMG_1234.jpg", "image", mtime, rules.filename_dates, NOW).source == SOURCE_MTIME
    bad = datetime(2080, 1, 1, tzinfo=timezone.utc)
    assert best_date({"EXIF:DateTimeOriginal": "1970:01:01 00:00:00"}, "IMG_1.jpg", "image", bad,
                     rules.filename_dates, NOW) is None
