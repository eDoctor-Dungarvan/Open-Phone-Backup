"""User settings in %LOCALAPPDATA%\\OpenPhoneBackup\\settings.ini.

Portable paths (rules_path, exiftool_path) are stored as empty string "" when using the
bundled defaults, so moving or upgrading the portable app folder never breaks startup.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings

from ..resources import default_rules_file, exiftool_exe, local_app_data


class Settings:
    def __init__(self) -> None:
        self.q = QSettings(str(local_app_data() / "settings.ini"), QSettings.Format.IniFormat)

    def _get(self, key: str, default):
        value = self.q.value(key, default)
        if isinstance(default, bool):
            return value in (True, "true", "1", 1)
        if isinstance(default, int):
            try:
                return int(value)
            except (TypeError, ValueError):
                return default
        return value if value is not None else default

    def _set(self, key: str, value) -> None:
        self.q.setValue(key, value)
        self.q.sync()

    output_root = property(lambda s: s._get("output_root", str(Path.home() / "Phone backups")),
                           lambda s, v: s._set("output_root", v))
    # Empty string = always resolve bundled default at runtime (portable-safe).
    rules_path = property(lambda s: s._get("rules_path", ""), lambda s, v: s._set("rules_path", v.strip()))
    small_image_kb = property(lambda s: s._get("small_image_kb", 10), lambda s, v: s._set("small_image_kb", int(v)))
    adb_enabled = property(lambda s: s._get("adb_enabled", True), lambda s, v: s._set("adb_enabled", bool(v)))
    exiftool_path = property(lambda s: s._get("exiftool_path", ""), lambda s, v: s._set("exiftool_path", v.strip()))
    log_level = property(lambda s: s._get("log_level", "INFO"), lambda s, v: s._set("log_level", v))
    first_run_done = property(lambda s: s._get("first_run_done", False), lambda s, v: s._set("first_run_done", bool(v)))
    workshop_mode = property(lambda s: s._get("workshop_mode", False), lambda s, v: s._set("workshop_mode", bool(v)))
    shop_name = property(lambda s: s._get("shop_name", ""), lambda s, v: s._set("shop_name", v.strip()))

    def effective_rules_path(self) -> str:
        p = self.rules_path
        if p and Path(p).exists():
            return p
        return str(default_rules_file())

    def effective_exiftool_path(self) -> str:
        p = self.exiftool_path
        if p and Path(p).exists():
            return p
        return str(exiftool_exe())
