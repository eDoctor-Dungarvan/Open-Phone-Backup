from datetime import datetime, timedelta, timezone

import pytest

from openphonebackup.backends.android_adb import dec, enc, parse_stat_line, shell_quote
from openphonebackup.backends.wpd.client import decode_date


@pytest.mark.parametrize("line,expected", [
    (b"123/1700000000//storage/emulated/0/DCIM/Camera/IMG_1.jpg",
     (123, 1700000000, "/storage/emulated/0/DCIM/Camera/IMG_1.jpg")),
    (b"0/1600000000//storage/emulated/0/a b/c, d; e.jpg", (0, 1600000000, "/storage/emulated/0/a b/c, d; e.jpg")),
    (b"5/1//storage/emulated/0/100%/x.jpg", (5, 1, "/storage/emulated/0/100%/x.jpg")),
    (b"42/1700000000//storage/emulated/0/\xff\xfe.jpg", (42, 1700000000, "/storage/emulated/0/\udcff\udcfe.jpg")),
])
def test_parse_stat_line(line, expected):
    assert parse_stat_line(line) == expected


@pytest.mark.parametrize("line", [b"", b"find: /storage/x: Permission denied", b"abc/123//x", b"12/xyz//x",
                                  b"12/34", b"__MP_RC=0"])
def test_parse_stat_line_rejects_junk(line):
    assert parse_stat_line(line) is None


def test_non_utf8_names_round_trip():
    raw = b"/storage/emulated/0/\xe9t\xe9.jpg"     # Latin-1 bytes from an old phone
    assert enc(dec(raw)) == raw


def test_shell_quote():
    assert shell_quote("plain") == "'plain'"
    assert shell_quote("it's") == "'it'\\''s'"
    assert shell_quote("$(rm -rf /)") == "'$(rm -rf /)'"


def test_wpd_dates():
    offset = datetime.now().astimezone().utcoffset() or timedelta(0)
    # 2026-01-02 03:04:05 as an OLE date (days since 1899-12-30), local wall time
    ole = (datetime(2026, 1, 2, 3, 4, 5) - datetime(1899, 12, 30)).total_seconds() / 86400
    assert decode_date(("oadate", ole)) == datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc) - offset
    ft = int((datetime(2026, 1, 2, tzinfo=timezone.utc) - datetime(1601, 1, 1, tzinfo=timezone.utc)).total_seconds() * 10_000_000)
    assert decode_date(("filetime", ft)) == datetime(2026, 1, 2, tzinfo=timezone.utc)
    assert decode_date("2026/01/02:03:04:05") is not None
    assert decode_date(("oadate", 0)) is None
    assert decode_date(None) is None
    assert decode_date("garbage") is None
