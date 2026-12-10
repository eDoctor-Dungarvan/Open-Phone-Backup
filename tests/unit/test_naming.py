from datetime import datetime, timezone

import pytest

from openphonebackup.core.naming import (
    LAYOUT_MONTH, LAYOUT_SOURCE, build_dir, build_name, fit_path, long_path, numbered,
    sanitize_component, sanitize_relpath, unique_relpath,
)


@pytest.mark.parametrize("raw,clean", [
    ("normal.jpg", "normal.jpg"),
    ('a<b>c:d"e/f\\g|h?i*j.jpg', "a_b_c_d_e_f_g_h_i_j.jpg"),
    ("ctrl\x01\x1fchars.jpg", "ctrl__chars.jpg"),
    ("trailing dots...", "trailing dots"),
    ("trailing space ", "trailing space"),
    ("...", "_"),
    ("", "_"),
    ("CON", "_CON"),
    ("con.jpg", "_con.jpg"),
    ("PRN.txt", "_PRN.txt"),
    ("AUX", "_AUX"),
    ("NUL.mp4", "_NUL.mp4"),
    ("COM1.jpg", "_COM1.jpg"),
    ("LPT9", "_LPT9"),
    ("COM10.jpg", "COM10.jpg"),
    ("CONSOLE.jpg", "CONSOLE.jpg"),
    ("emoji 😀 photo.jpg", "emoji 😀 photo.jpg"),
    ("Łukasz Ó Briain.jpg", "Łukasz Ó Briain.jpg"),
    ("bad\udcffname.jpg", "bad_name.jpg"),      # non-UTF-8 byte from the phone
    ("12:30:45.jpg", "12_30_45.jpg"),
])
def test_sanitize(raw, clean):
    assert sanitize_component(raw) == clean


def test_sanitize_relpath():
    assert sanitize_relpath("Other/CON/a:b.jpg") == "Other/_CON/a_b.jpg"
    assert sanitize_relpath("Camera//x.jpg") == "Camera/x.jpg"


def test_build_name_and_dir():
    taken = datetime(2026, 10, 31, 19, 45, 0, tzinfo=timezone.utc)
    assert build_name("IMG_1234.HEIC") == "IMG_1234.HEIC"
    assert build_name("IMG_1234.HEIC", rename_date=taken) == "2026-10-31_19-45-00_IMG_1234.HEIC"
    assert build_name("photo_no_ext", sniffed_ext="jpg") == "photo_no_ext.jpg"
    assert build_name("FullSizeRender.jpg", edited=True, edited_base="IMG_1234.HEIC") == "IMG_1234_edited.jpg"
    assert build_name("FullSizeRender.mov", edited=True, edited_base="IMG_1234.HEIC",
                      rename_date=taken) == "2026-10-31_19-45-00_IMG_1234_edited.mov"
    assert build_dir("WhatsApp/Images", LAYOUT_MONTH, taken) == "WhatsApp/Images/2026-10"
    assert build_dir("WhatsApp/Images", LAYOUT_SOURCE, taken) == "WhatsApp/Images"
    assert build_dir("Camera", LAYOUT_MONTH, None) == "Camera"


def test_numbered_and_unique():
    assert numbered("IMG.jpg", 2) == "IMG (2).jpg"
    assert numbered("noext", 3) == "noext (3)"
    taken = {"camera/img.jpg", "camera/img (2).jpg"}
    # Case-insensitive, like Windows: IMG.jpg and img.jpg collide
    assert unique_relpath("Camera/IMG.jpg", lambda p: p.lower() in taken) == "Camera/IMG (3).jpg"
    assert unique_relpath("Camera/new.jpg", lambda p: p.lower() in taken) == "Camera/new.jpg"


def test_fit_path_shortens_deep_folders_then_name():
    root = "D:\\Backups\\2026-10-31_Ticket-1_Customer_Samsung-SM-S921B"
    deep = "Other/" + "/".join(["a_very_long_folder_name_" + "x" * 30] * 6) + "/" + "photo_" + "y" * 60 + ".jpg"
    fitted = fit_path(root, deep)
    assert len(root) + 1 + len(fitted) <= 250
    assert fitted.startswith("Other/")
    assert fitted.endswith(".jpg")
    short = "Camera/IMG_1.jpg"
    assert fit_path(root, short) == short


def test_long_path_prefix():
    import os
    p = long_path("C:\\x\\y.jpg")
    if os.name == "nt":
        assert p.startswith("\\\\?\\C:\\")
        assert long_path("\\\\server\\share\\a.jpg") == "\\\\?\\UNC\\server\\share\\a.jpg"
        assert long_path(p) == p
