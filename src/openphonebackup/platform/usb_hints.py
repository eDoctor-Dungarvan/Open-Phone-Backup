"""USB hints from WMI Win32_PnPEntity (plan section 5).

A phone vendor's USB device with no MTP/ADB/usbmux presence usually means "Charging only"
mode or a missing driver. An "ADB Interface" with a driver error means the vendor ADB
driver is missing (File transfer still works).
"""

from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass

log = logging.getLogger(__name__)

PHONE_VENDORS = {
    "04E8": "Samsung", "18D1": "Google", "2717": "Xiaomi", "12D1": "Huawei", "339B": "Honor",
    "2A70": "OnePlus", "22B8": "Motorola", "1004": "LG", "0FCE": "Sony", "0BB4": "HTC",
    "22D9": "OPPO/Realme", "2D95": "vivo", "2E04": "Nokia (HMD)", "19D2": "ZTE", "17EF": "Lenovo",
    "0B05": "ASUS", "2B4C": "Nothing", "2AE5": "Fairphone", "1EBF": "Coolpad", "05C6": "Qualcomm",
    "0E8D": "MediaTek", "1782": "Spreadtrum", "05AC": "Apple",
}
_VIDPID = re.compile(r"VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", re.IGNORECASE)


@dataclass(frozen=True)
class UsbHint:
    vendor_id: str
    vendor: str
    product_id: str
    name: str
    pnp_class: str
    error_code: int          # ConfigManagerErrorCode, 0 = OK, 28 = no driver
    device_id: str

    @property
    def is_adb_interface(self) -> bool:
        n = self.name.lower()
        return "adb" in n or self.pnp_class.lower() == "androidusbdeviceclass"

    @property
    def is_apple(self) -> bool:
        return self.vendor_id == "05AC"


_cache: tuple[float, list[UsbHint]] = (0.0, [])


def phone_usb_devices(max_age: float = 4.0) -> list[UsbHint]:
    global _cache
    if time.monotonic() - _cache[0] < max_age:
        return _cache[1]
    hints = _query()
    _cache = (time.monotonic(), hints)
    return hints


_IGNORED_PNP_CLASSES = {
    "hidclass", "keyboard", "mouse", "bluetooth", "camera", "image", "media", "net", "diskdrive",
    "biometric", "audioendpoint", "monitor", "printqueue", "printer", "smartcard", "sensor",
    "xboxcomposite", "system", "softwaredevice", "volume", "cdrom", "hdc", "scsiadapter",
}
_IGNORED_NAME_KEYWORDS = (
    "root hub", "usb hub", "generic usb hub", "keyboard", "mouse", "touchpad", "bluetooth",
    "wi-fi", "wifi", "wlan", "wireless", "ethernet", "webcam", "integrated camera", "ir camera",
    "headset", "headphone", "microphone", "speaker", "audio", "fingerprint", "biometric",
    "card reader", "mass storage", "ssd", "flash drive", "monitor", "aura", "rgb", "controller",
)


def is_likely_phone_usb(pnp_class: str, name: str, error_code: int) -> bool:
    """Filter out built-in laptop/PC USB devices (keyboards, Wi-Fi/BT, hubs, webcams) from
    vendors that make both phones and PC hardware (ASUS, Lenovo, Samsung, MediaTek, Apple...)."""
    cls = (pnp_class or "").strip().lower()
    low = (name or "").strip().lower()
    if "adb" in low or cls == "androidusbdeviceclass":
        return True
    if cls in _IGNORED_PNP_CLASSES:
        return False
    if any(k in low for k in _IGNORED_NAME_KEYWORDS):
        return False
    # Unknown/missing driver device (error 28) or generic/WPD/USBDevice/Mobile interface: keep
    if error_code == 28 or cls in ("", "wpd", "usbdevice", "mobiledevices", "portabledevices", "ports", "modem"):
        return True
    if cls == "usb":
        # Generic USB Composite Device only counts if it looks like a phone/Apple/Android device
        return any(k in low for k in ("phone", "android", "apple", "iphone", "ipad", "mtp", "ptp", "samsung", "pixel", "xiaomi", "oneplus", "huawei", "honor", "motorola", "oppo", "vivo", "nothing"))
    return False


def _query() -> list[UsbHint]:
    if os.name != "nt":
        return []
    com_initialized = False
    try:
        import pythoncom
        import win32com.client

        try:
            hr = pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)
            # S_OK (0) or S_FALSE (1) means we must balance with CoUninitialize
            com_initialized = hr in (None, 0, 1)
        except pythoncom.com_error:
            # Already initialized in a different apartment (e.g. STA); proceed without uninit
            com_initialized = False
    except Exception as e:
        log.debug("WMI unavailable: %s", e)
        return []
    try:
        wmi = win32com.client.GetObject("winmgmts:\\\\.\\root\\cimv2")
        rows = wmi.ExecQuery(
            "SELECT DeviceID, Name, PNPClass, ConfigManagerErrorCode FROM Win32_PnPEntity "
            "WHERE DeviceID LIKE 'USB\\\\VID_%'")
        out = []
        for r in rows:
            m = _VIDPID.search(r.DeviceID or "")
            if not m:
                continue
            vid, pid = m.group(1).upper(), m.group(2).upper()
            if vid not in PHONE_VENDORS:
                continue
            name = r.Name or ""
            pnp_class = r.PNPClass or ""
            err_code = int(r.ConfigManagerErrorCode or 0)
            if not is_likely_phone_usb(pnp_class, name, err_code):
                continue
            out.append(UsbHint(vid, PHONE_VENDORS[vid], pid, name, pnp_class, err_code, r.DeviceID))
        return out
    except Exception as e:
        log.debug("WMI query failed: %s", e)
        return []
    finally:
        if com_initialized:
            try:
                import pythoncom

                pythoncom.CoUninitialize()
            except Exception:
                pass
