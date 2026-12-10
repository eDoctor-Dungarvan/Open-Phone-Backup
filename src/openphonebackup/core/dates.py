"""Best "date taken" for a file (plan section 11.2).

Priority: embedded metadata (ExifTool) > date in the file name > phone modified time.
All results are timezone-aware. Times without an offset are the shop PC's local time.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .rules import FilenameDateRule

EARLIEST = datetime(1995, 1, 1, tzinfo=timezone.utc)

SOURCE_EXIF = "exif"
SOURCE_FILENAME = "filename"
SOURCE_MTIME = "phone_mtime"

_PHOTO_KEYS = ["EXIF:DateTimeOriginal", "EXIF:CreateDate", "XMP:DateTimeOriginal",
               "XMP:CreateDate", "XMP:DateCreated"]
_VIDEO_KEYS = ["QuickTime:CreationDate", "QuickTime:CreateDate", "QuickTime:MediaCreateDate"]

_DT = re.compile(
    r"^(\d{4})[:\-](\d{2})[:\-](\d{2})[ T](\d{2}):(\d{2}):(\d{2})"
    r"(?:\.(\d+))?\s*(Z|[+-]\d{2}:?\d{2})?"
)
_OFFSET = re.compile(r"^([+-])(\d{2}):?(\d{2})$")


@dataclass(frozen=True)
class TakenDate:
    when: datetime   # aware
    source: str      # exif | filename | phone_mtime


def local(naive: datetime) -> datetime:
    """Attach the shop PC's local time zone (DST-correct for that date)."""
    try:
        return naive.astimezone()
    except (OSError, OverflowError, ValueError):  # Windows can't localise pre-1970 dates
        return naive.replace(tzinfo=timezone.utc)


def parse_offset(text: str | None) -> timezone | None:
    if not text:
        return None
    text = text.strip()
    if text == "Z":
        return timezone.utc
    m = _OFFSET.match(text)
    if not m:
        return None
    sign = -1 if m.group(1) == "-" else 1
    minutes = int(m.group(2)) * 60 + int(m.group(3))
    if minutes > 14 * 60:
        return None
    return timezone(sign * timedelta(minutes=minutes))


def parse_exif_datetime(value: object, subsec: object = None, offset: object = None) -> datetime | None:
    """Parse "2026:10:31 19:45:00[.123][+01:00]". None for blanks, zeros and junk."""
    if not isinstance(value, str):
        return None
    m = _DT.match(value.strip())
    if not m:
        return None
    y, mo, d, h, mi, s = (int(m.group(i)) for i in range(1, 7))
    frac = m.group(7) or (str(subsec).strip() if subsec not in (None, "") else "")
    micro = 0
    if frac and frac.isdigit():
        micro = int((frac + "000000")[:6])
    try:
        naive = datetime(y, mo, d, h, mi, s, micro)
    except ValueError:
        return None
    tz = parse_offset(m.group(8)) or parse_offset(offset if isinstance(offset, str) else None)
    return naive.replace(tzinfo=tz) if tz else local(naive)


def sane(dt: datetime | None, now: datetime | None = None) -> bool:
    if dt is None:
        return False
    now = now or datetime.now(timezone.utc)
    return EARLIEST <= dt <= now + timedelta(days=1)


def from_metadata(meta: dict, media_type: str, now: datetime | None = None) -> datetime | None:
    keys = _VIDEO_KEYS + _PHOTO_KEYS if media_type == "video" else _PHOTO_KEYS + _VIDEO_KEYS
    for key in keys:
        if key not in meta:
            continue
        subsec = offset = None
        if key == "EXIF:DateTimeOriginal":
            subsec = meta.get("EXIF:SubSecTimeOriginal")
            offset = meta.get("EXIF:OffsetTimeOriginal")
        elif key == "EXIF:CreateDate":
            offset = meta.get("EXIF:OffsetTime")
        dt = parse_exif_datetime(meta[key], subsec, offset)
        if sane(dt, now):
            return dt
    return None


def from_filename(name: str, rules: list[FilenameDateRule], now: datetime | None = None) -> datetime | None:
    for rule in rules:
        m = rule.regex.search(name)
        if not m:
            continue
        g = m.groupdict()
        try:
            if g.get("unix"):
                dt = datetime.fromtimestamp(int(g["unix"]), tz=timezone.utc)
            else:
                has_time = g.get("h") is not None
                naive = datetime(
                    int(g["Y"]), int(g["M"]), int(g["D"]),
                    int(g["h"]) if has_time else 12,
                    int(g["m"]) if has_time else 0,
                    int(g["s"]) if has_time else 0,
                    int(g["ms"]) * 1000 if g.get("ms") else 0,
                )
                dt = local(naive)
        except (ValueError, OverflowError, OSError):
            continue
        if sane(dt, now):
            return dt
    return None


def best_date(meta: dict | None, name: str, media_type: str, phone_mtime: datetime | None,
              rules: list[FilenameDateRule], now: datetime | None = None) -> TakenDate | None:
    if meta:
        dt = from_metadata(meta, media_type, now)
        if dt:
            return TakenDate(dt, SOURCE_EXIF)
    dt = from_filename(name, rules, now)
    if dt:
        return TakenDate(dt, SOURCE_FILENAME)
    if sane(phone_mtime, now):
        assert phone_mtime is not None
        return TakenDate(phone_mtime, SOURCE_MTIME)
    return None
