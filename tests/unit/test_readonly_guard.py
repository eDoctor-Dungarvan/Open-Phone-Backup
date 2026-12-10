"""Safety rule: nothing on an iPhone is ever written, renamed or deleted (plan 4.3, 12A.3).

Static checks over the iPhone code paths. They are deliberately blunt: any match fails the
test, and a legitimate need for one of these words must be argued in code review.
"""

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "openphonebackup"

IOS_MEDIA_FILES = [SRC / "backends" / "ios_afc.py", SRC / "backends" / "ios_ptp.py"]

# AFC / lockdown operations that change something on the phone.
FORBIDDEN_AFC = [
    r"\.rm\(", r"\.rm_single\(", r"\._remove\(", r"\._rm_tree\(", r"\.push\(", r"\._push_internal\(",
    r"\.set_file_contents\(", r"\.rename\(", r"\.makedirs\(", r"\.link\(", r"\.truncate\(",
    r"\.ftruncate\(", r"\.set_file_time\(", r"\.fwrite\(", r"\.pwrite\(", r"\.lock\(",
    r"\.set_value\(", r"\.remove_value\(", r"\.unpair\(", r"\.enter_recovery\(",
    r"\.set_uses24hClock\(", r"\.delete_objects\(", r"GENERIC_WRITE", r"write\s*=\s*True",
]
FOPEN_WRITE = re.compile(r"fopen\([^)]*[\"'](w|a|r\+|w\+|a\+)[\"']")

# The iPhone contacts backup code may only START a backup.
IOS_BACKUP_FILES = [SRC / "contacts" / "sources" / "ios_backup.py"]
FORBIDDEN_BACKUP = [r"\.restore\(", r"\.erase_device\(", r"\.change_password\(", r"\.set_cloud_backup\(",
                    r"\bWillEncrypt\b.*set", r"\.set_value\(", r"\.remove_value\("]


def _code(path: Path) -> str:
    """Source without comments and docstrings (so explanations can mention the words)."""
    text = path.read_text(encoding="utf-8")
    text = re.sub(r'"""[\s\S]*?"""', "", text)
    return "\n".join(line.split("#", 1)[0] for line in text.splitlines())


def test_ios_media_backends_are_read_only():
    for path in IOS_MEDIA_FILES:
        code = _code(path)
        for pat in FORBIDDEN_AFC:
            assert not re.search(pat, code), f"{path.name}: forbidden call {pat}"
        assert not FOPEN_WRITE.search(code), f"{path.name}: fopen in a write mode"


def test_afc_access_only_through_read_only_wrapper():
    code = _code(SRC / "backends" / "ios_afc.py")
    # The raw AfcService is created once and handed to the wrapper; nothing else touches it.
    assert code.count("AfcService(") == 1
    wrapper = code.split("class _ReadOnlyAfc", 1)[1].split("\ndef ", 1)[0].split("\nclass ", 1)[0]
    methods = set(re.findall(r"async def (\w+)\(", wrapper))
    assert methods <= {"__init__", "listdir", "stat", "device_info", "open_for_reading", "read",
                       "release", "disconnect"}, methods


def test_wpd_backend_opens_devices_read_only():
    code = _code(SRC / "backends" / "wpd" / "backend.py")
    assert "write=False" in code
    assert "delete_objects" not in code


def test_ios_backup_code_only_starts_backups():
    for path in IOS_BACKUP_FILES:
        if not path.exists():
            continue
        code = _code(path)
        for pat in FORBIDDEN_BACKUP:
            assert not re.search(pat, code), f"{path.name}: forbidden call {pat}"


def test_no_ios_write_calls_anywhere_in_app():
    """Belt and braces: no module outside the spike may call the destructive backup APIs."""
    for path in SRC.rglob("*.py"):
        if "spike" in path.parts:
            continue
        code = _code(path)
        for pat in (r"\.erase_device\(", r"\.change_password\(", r"Mobilebackup2Service\([^)]*\)\.restore"):
            assert not re.search(pat, code), f"{path}: {pat}"
