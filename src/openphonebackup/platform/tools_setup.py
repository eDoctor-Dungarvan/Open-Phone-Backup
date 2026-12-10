"""First-run setup helpers: 1-click official ADB download and driver installers.

Google's prebuilt platform-tools binaries (adb.exe) are downloaded directly from Google's
official server into %LOCALAPPDATA%\\OpenPhoneBackup\\tools\\platform-tools rather than
redistributed inside the repository. Apple's iPhone driver is installed through the
Microsoft Store ("Apple Devices").
"""

from __future__ import annotations

import logging
import os
import shutil
import ssl
import tempfile
import threading
import urllib.request
import webbrowser
import zipfile
from pathlib import Path
from typing import Callable

from ..resources import tools_dir

log = logging.getLogger(__name__)

PLATFORM_TOOLS_URL = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"
APPLE_DEVICES_STORE_URI = "ms-windows-store://pdp/?ProductId=9NP83LWLPZ9K"
APPLE_DEVICES_WEB_URL = "https://apps.microsoft.com/detail/9np83lwlpz9k"
ITUNES_WIN64_URL = "https://www.apple.com/itunes/download/win64"
ITUNES_PAGE_URL = "https://www.apple.com/itunes/"
SAMSUNG_DRIVER_URL = "https://developer.samsung.com/android-usb-driver"
GOOGLE_DRIVER_URL = "https://developer.android.com/studio/run/win-usb"

_ADB_ALLOWLIST = {"adb.exe", "adbwinapi.dll", "adbwinusbapi.dll", "notice.txt", "source.properties"}


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def download_adb(
    progress: Callable[[int, int], None] | None = None,
    cancel: threading.Event | None = None,
) -> Path:
    """Download Google's official Android Platform Tools zip and extract adb.exe + DLLs
    into %LOCALAPPDATA%\\OpenPhoneBackup\\tools\\platform-tools\\."""
    dest_dir = tools_dir() / "platform-tools"
    dest_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="opb-adb-", dir=str(tools_dir())))
    zip_path = tmp_dir / "platform-tools.zip"
    try:
        req = urllib.request.Request(
            PLATFORM_TOOLS_URL,
            headers={"User-Agent": "OpenPhoneBackup/0.1.0"},
        )
        with urllib.request.urlopen(req, timeout=60, context=_ssl_context()) as resp:
            total = int(resp.headers.get("Content-Length") or 0)
            got = 0
            with open(zip_path, "wb") as out:
                while True:
                    if cancel is not None and cancel.is_set():
                        raise RuntimeError("Download cancelled.")
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    out.write(chunk)
                    got += len(chunk)
                    if progress is not None:
                        progress(got, total)
        extracted = 0
        with zipfile.ZipFile(zip_path, "r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                name = Path(info.filename).name
                if name.lower() not in _ADB_ALLOWLIST:
                    continue
                target = dest_dir / name
                tmp_target = dest_dir / (name + ".new")
                with zf.open(info, "r") as src, open(tmp_target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                os.replace(tmp_target, target)
                extracted += 1
        adb_path = dest_dir / "adb.exe"
        if extracted == 0 or not adb_path.exists():
            raise RuntimeError("Downloaded archive did not contain adb.exe.")
        log.info("installed official Google platform-tools into %s", dest_dir)
        return adb_path
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def open_apple_devices_store() -> None:
    """Open Apple Devices directly in the Microsoft Store (falls back to browser)."""
    if os.name == "nt":
        try:
            os.startfile(APPLE_DEVICES_STORE_URI)
            return
        except OSError:
            pass
    webbrowser.open(APPLE_DEVICES_WEB_URL)


def open_url(url: str) -> None:
    webbrowser.open(url)
