"""Locations of bundled files (vendor binaries, rules, icons) and user-downloaded tools."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from . import APP_NAME


def app_root() -> Path:
    """Folder that contains vendor/, rules/ and resources/.

    Frozen (PyInstaller onedir): the bundle folder. Dev: the repo root.
    """
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[2]


def vendor_dir() -> Path:
    return app_root() / "vendor"


def resources_dir() -> Path:
    return app_root() / "resources"


def local_app_data() -> Path:
    """%LOCALAPPDATA%\\OpenPhoneBackup (global job index, settings, logs, downloaded tools)."""
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    path = Path(base) / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def tools_dir() -> Path:
    """Writable folder for user-downloaded tools like Google platform-tools (ADB)."""
    path = local_app_data() / "tools"
    path.mkdir(parents=True, exist_ok=True)
    return path


def adb_exe() -> Path:
    """Locate adb.exe: downloaded tools folder first, then bundled vendor/ if present."""
    downloaded = tools_dir() / "platform-tools" / "adb.exe"
    if downloaded.exists():
        return downloaded
    bundled = vendor_dir() / "platform-tools" / "adb.exe"
    if bundled.exists():
        return bundled
    return downloaded


def exiftool_exe() -> Path:
    """Locate exiftool.exe: bundled vendor/ first, then downloaded tools folder."""
    bundled = vendor_dir() / "exiftool" / "exiftool.exe"
    if bundled.exists():
        return bundled
    downloaded = tools_dir() / "exiftool" / "exiftool.exe"
    if downloaded.exists():
        return downloaded
    return bundled


def default_rules_file() -> Path:
    return app_root() / "rules" / "default_rules.toml"


def icon_file() -> Path:
    ico = resources_dir() / "icon.ico"
    return ico if ico.exists() else resources_dir() / "icon.png"


def qr_file() -> Path:
    return resources_dir() / "qr.png"
