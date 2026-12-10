"""DeviceWatcher: what is plugged in, and in what state (plan section 5).

poll() returns a snapshot of PhoneState objects merged from four sources:
  - adb device list (serial, state)
  - WPD devices (MTP Android, PTP iPhone); mass-storage volumes are ignored
  - usbmux (iPhones, through Apple Mobile Device Service)
  - WMI USB hints (charging-only mode, missing drivers)

Qt-free: the UI calls poll() every 2 s from a worker thread and diffs snapshots.
WPD/COM objects are created and released inside poll(), so the calling thread owns them.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field

from pathlib import Path

from .. import messages
from ..platform import apple_service, usb_hints

log = logging.getLogger(__name__)

# Status codes (UI picks the message from messages.*)
READY = "ready"
CHARGING_ONLY = "charging_only"
ANDROID_LOCKED = "android_locked"
ADB_UNAUTHORIZED = "adb_unauthorized"
ADB_OFFLINE = "adb_offline"
APPLE_SERVICE_MISSING = "apple_service_missing"
NOT_TRUSTED = "not_trusted"
IOS_LOCKED = "ios_locked"
CONNECTING = "connecting"

STATUS_MESSAGES = {
    READY: messages.READY,
    CHARGING_ONLY: messages.ANDROID_CHARGING_ONLY,
    ANDROID_LOCKED: messages.ANDROID_LOCKED,
    ADB_UNAUTHORIZED: messages.ADB_UNAUTHORIZED,
    ADB_OFFLINE: messages.ADB_OFFLINE,
    APPLE_SERVICE_MISSING: messages.APPLE_SERVICE_MISSING,
    NOT_TRUSTED: messages.IPHONE_NOT_TRUSTED,
    IOS_LOCKED: messages.IPHONE_LOCKED,
    CONNECTING: "Connecting to the phone...",
}


@dataclass
class PhoneState:
    platform: str                      # "android" | "ios"
    status: str
    title: str = ""
    adb_serial: str | None = None
    adb_state: str | None = None
    wpd_pnp: str | None = None
    wpd_serial: str = ""
    wpd_protocol: str = ""
    wpd_storages: int | None = None
    udid: str | None = None
    ios_status: str | None = None
    fake_path: str | None = None                     # test phone (OPENPHONEBACKUP_FAKE_PHONE)
    hints: list[str] = field(default_factory=list)   # extra operator notes

    @property
    def key(self) -> str:
        """Stable identity used to match a returning phone (resume)."""
        return (self.adb_serial or self.udid or self.wpd_serial or self.wpd_pnp or self.fake_uid
                or self.title)

    @property
    def fake_uid(self) -> str | None:
        return f"FAKE-{os.path.basename(os.path.normpath(self.fake_path))}" if self.fake_path else None

    @property
    def uid(self) -> str:
        return self.adb_serial or self.udid or self.wpd_serial or self.fake_uid or (self.wpd_pnp or "")

    @property
    def message(self) -> str:
        return STATUS_MESSAGES.get(self.status, "")

    @property
    def connections(self) -> list[str]:
        out = []
        if self.fake_path:
            out.append("TEST")
        if self.adb_serial:
            out.append("ADB" if self.adb_state == "device" else f"ADB ({self.adb_state})")
        if self.wpd_pnp:
            out.append("PTP" if self.platform == "ios" else "MTP")
        if self.udid:
            out.append("AFC")
        return out

    def usable_backends(self) -> list[str]:
        """Backends that can be opened now, best first."""
        out = []
        if self.fake_path:
            return ["fake"]
        if self.platform == "android":
            if self.adb_serial and self.adb_state == "device":
                out.append("adb")
            if self.wpd_pnp and (self.wpd_storages or 0) > 0:
                out.append("mtp")
        else:
            if self.udid and self.ios_status == "ready":
                out.append("afc")
            if self.wpd_pnp and (self.wpd_storages or 0) > 0:
                out.append("ptp")
        return out


def _norm(s: str | None) -> str:
    return (s or "").replace("-", "").strip().upper()


_IOS_REPAIR_INTERVAL = 20.0   # seconds between autopair retries so Trust dialog doesn't flicker


def _is_wpd_disk_volume(pnp_id: str) -> bool:
    """True for Windows storage/disk/volume WPD enumerators (hard drives, USB drives,
    Storage Spaces) as opposed to real USB MTP/PTP phones."""
    low = (pnp_id or "").lower()
    return (
        "wpdbusenum" in low
        or low.startswith("\\\\?\\swd#")
        or low.startswith("\\\\?\\storage#")
        or low.startswith("\\\\?\\usbstor#")
    )


class DeviceWatcher:
    def __init__(self, adb_server=None, use_adb: bool = True, use_wmi: bool = True):
        self.adb_server = adb_server
        self.use_adb = use_adb and adb_server is not None
        self.use_wmi = use_wmi
        self._wpd_props: dict[str, dict] = {}       # pnp id -> device properties
        self._ios_ready: set[str] = set()
        self._ios_last_pair: dict[str, float] = {}
        self.apple: apple_service.AppleStatus | None = None
        self.adb_error: str | None = None

    # --- sources ---------------------------------------------------------------------------

    def _adb(self) -> list[tuple[str, str]]:
        if not self.use_adb:
            return []
        try:
            self.adb_error = None
            return self.adb_server.devices()
        except Exception as e:
            self.adb_error = str(e)
            log.info("adb unavailable: %s", e)
            return []

    def _wpd(self) -> list[dict]:
        try:
            from ..backends.wpd.client import WpdDevice, WpdManager
        except Exception as e:  # comtypes/WPD missing (non-Windows test machines)
            log.debug("WPD unavailable: %s", e)
            return []
        out = []
        try:
            mgr = WpdManager()
            summaries = mgr.summaries()
        except Exception as e:
            log.debug("WPD enumeration failed: %s", e)
            return []
        live = {s.pnp_id for s in summaries}
        for pnp in list(self._wpd_props):
            if pnp not in live:
                del self._wpd_props[pnp]
        for s in summaries:
            if _is_wpd_disk_volume(s.pnp_id):
                continue     # Windows volumes, card readers, USB sticks, Storage Spaces
            props = self._wpd_props.get(s.pnp_id)
            try:
                dev = WpdDevice(s.pnp_id)
                try:
                    if props is None:
                        props = dev.device_properties()
                        self._wpd_props[s.pnp_id] = props
                    if props.get("protocol", "").upper().startswith("MSC"):
                        continue     # USB sticks, card readers, storage spaces
                    storages = len(dev.storages())
                finally:
                    dev.close()
            except Exception as e:
                log.debug("WPD device %s not readable now: %s", s.friendly_name, e)
                if props is None:
                    # Only treat an unreadable WPD device as a phone if it is on the USB bus
                    if not s.pnp_id.lower().startswith("\\\\?\\usb#"):
                        continue
                    props = {"manufacturer": s.manufacturer, "model": s.friendly_name, "protocol": "", "serial": ""}
                storages = 0
            if props.get("protocol", "").upper().startswith("MSC"):
                continue
            out.append({"pnp": s.pnp_id, "storages": storages, **props,
                        "friendly": s.friendly_name, "wpd_manufacturer": s.manufacturer})
        return out

    def _usbmux(self) -> list[tuple[str, str]]:
        self.apple = apple_service.status()
        if not self.apple.ok:
            return []
        try:
            from ..backends.ios_afc import list_udids, probe
        except Exception as e:
            log.debug("pymobiledevice3 unavailable: %s", e)
            return []
        try:
            devices = [(u, t) for u, t in list_udids() if t == "USB"]
        except Exception as e:
            log.debug("usbmux list failed: %s", e)
            return []
        now = time.monotonic()
        live = {u for u, _ in devices}
        for gone in set(self._ios_last_pair) - live:
            self._ios_last_pair.pop(gone, None)
        out = []
        for udid, _ in devices:
            if udid in self._ios_ready:
                out.append((udid, "ready"))
                continue
            last_pair = self._ios_last_pair.get(udid, 0.0)
            do_pair = (now - last_pair) >= _IOS_REPAIR_INTERVAL
            if do_pair:
                self._ios_last_pair[udid] = now
            st = probe(udid, autopair=do_pair)
            if st == "ready":
                self._ios_ready.add(udid)
            out.append((udid, st))
        self._ios_ready &= live
        return out

    # --- merge ----------------------------------------------------------------------------

    def poll(self, skip_wpd: bool = False) -> list[PhoneState]:
        adb = self._adb()
        wpd = [] if skip_wpd else self._wpd()
        ios = self._usbmux()
        phones: list[PhoneState] = []

        android_wpd = [w for w in wpd if not _is_apple(w)]
        apple_wpd = [w for w in wpd if _is_apple(w)]

        # Android: adb serial == WPD serial [VERIFY]; otherwise merge when there's exactly one of each.
        unmatched = list(android_wpd)
        for serial, state in adb:
            w = next((w for w in unmatched if _norm(w.get("serial")) == _norm(serial)), None)
            if w is None and len(adb) == 1 and len(unmatched) == 1:
                w = unmatched[0]
            if w is not None:
                unmatched.remove(w)
            phones.append(self._android(serial, state, w))
        for w in unmatched:
            phones.append(self._android(None, None, w))

        # iPhone: usbmux UDID vs WPD (PTP) serial.
        unmatched = list(apple_wpd)
        for udid, st in ios:
            w = next((w for w in unmatched if _norm(w.get("serial")) == _norm(udid)), None)
            if w is None and len(ios) == 1 and len(unmatched) == 1:
                w = unmatched[0]
            if w is not None:
                unmatched.remove(w)
            phones.append(self._iphone(udid, st, w))
        for w in unmatched:
            phones.append(self._iphone(None, None, w))

        if not phones and self.use_wmi:
            phones.extend(self._from_hints())
        else:
            self._add_driver_hints(phones)
        fake = fake_phone_state()
        if fake is not None:
            phones.append(fake)
        return phones

    def _android(self, serial: str | None, state: str | None, w: dict | None) -> PhoneState:
        ps = PhoneState(platform="android", status=CONNECTING, adb_serial=serial, adb_state=state)
        if w:
            ps.wpd_pnp = w["pnp"]
            ps.wpd_serial = w.get("serial") or ""
            ps.wpd_protocol = w.get("protocol") or ""
            ps.wpd_storages = w.get("storages")
            ps.title = " ".join(x for x in (w.get("manufacturer"), w.get("model")) if x) or w.get("friendly", "")
        if not ps.title:
            ps.title = f"Android phone {serial}" if serial else "Android phone"
        if state == "device":
            ps.status = READY
        elif state == "unauthorized":
            ps.status = ADB_UNAUTHORIZED
        elif state in ("offline", "connecting", "authorizing"):
            ps.status = ADB_OFFLINE if state == "offline" else CONNECTING
        elif w is not None:
            ps.status = READY if (ps.wpd_storages or 0) > 0 else ANDROID_LOCKED
        if ps.status != READY and ps.usable_backends():
            # e.g. unauthorized ADB but File transfer works: still usable, show the prompt.
            ps.hints.append(messages.OFFER_MTP_CONTINUE)
        return ps

    def _iphone(self, udid: str | None, st: str | None, w: dict | None) -> PhoneState:
        ps = PhoneState(platform="ios", status=CONNECTING, udid=udid, ios_status=st)
        if w:
            ps.wpd_pnp = w["pnp"]
            ps.wpd_serial = w.get("serial") or ""
            ps.wpd_protocol = w.get("protocol") or ""
            ps.wpd_storages = w.get("storages")
            ps.title = w.get("friendly") or "iPhone"
        ps.title = ps.title or "iPhone"
        if self.apple is not None and not self.apple.ok:
            ps.status = APPLE_SERVICE_MISSING
        elif st == "ready":
            ps.status = READY
        elif st == "not_trusted":
            ps.status = NOT_TRUSTED
        elif st == "locked":
            ps.status = IOS_LOCKED
        elif w is not None and (ps.wpd_storages or 0) > 0:
            ps.status = READY            # PTP fallback only
        elif w is not None:
            ps.status = IOS_LOCKED
        return ps

    def _from_hints(self) -> list[PhoneState]:
        hints = usb_hints.phone_usb_devices()
        if not hints:
            return []
        apple = [h for h in hints if h.is_apple]
        android = [h for h in hints if not h.is_apple]
        out = []
        if apple:
            status = APPLE_SERVICE_MISSING if (self.apple is None or not self.apple.ok) else NOT_TRUSTED
            out.append(PhoneState(platform="ios", status=status, title="iPhone"))
        if android:
            ps = PhoneState(platform="android", status=CHARGING_ONLY, title=f"{android[0].vendor} phone")
            if any(h.is_adb_interface and h.error_code for h in android):
                ps.hints.append(messages.ADB_DRIVER_MISSING)
            out.append(ps)
        return out

    def _add_driver_hints(self, phones: list[PhoneState]) -> None:
        if not self.use_wmi or not any(p.platform == "android" and not p.adb_serial for p in phones):
            return
        hints = usb_hints.phone_usb_devices()
        if any(h.is_adb_interface and h.error_code for h in hints):
            for p in phones:
                if p.platform == "android" and not p.adb_serial:
                    p.hints.append(messages.ADB_DRIVER_MISSING)


def _is_apple(w: dict) -> bool:
    maker = (w.get("manufacturer") or w.get("wpd_manufacturer") or "").lower()
    return maker.startswith("apple")


FAKE_ENV = "OPENPHONEBACKUP_FAKE_PHONE"          # folder used as a test phone (training, UI tests)
FAKE_IOS_ENV = "OPENPHONEBACKUP_FAKE_IOS"


def fake_phone_state() -> PhoneState | None:
    folder = os.environ.get(FAKE_ENV) or os.environ.get("MEDIAPULL_FAKE_PHONE")
    if not folder or not os.path.isdir(folder) or os.path.exists(folder + ".unplugged"):
        return None
    ios = (os.environ.get(FAKE_IOS_ENV) or os.environ.get("MEDIAPULL_FAKE_IOS")) == "1"
    return PhoneState(platform="ios" if ios else "android", status=READY,
                      title="Test iPhone (folder)" if ios else "Test phone (folder)", fake_path=folder)


def open_backend(phone: PhoneState, kind: str, adb_server=None):
    """Open a backend for this phone. Call in the worker thread that will use it."""
    if kind == "fake":
        from ..backends.base import BackendCaps
        from ..backends.fake import FakePhone

        ios = phone.platform == "ios"
        caps = BackendCaps(can_delete=False, can_remote_hash=not ios, accurate_mtime=True,
                           sees_raw_filesystem=not ios)
        if not os.path.isdir(phone.fake_path) or os.path.exists(phone.fake_path + ".unplugged"):
            from ..backends.base import DeviceGone
            raise DeviceGone("test phone unplugged")
        fp = FakePhone(storages={"afc" if ios else "internal": Path(phone.fake_path)},
                       platform=phone.platform, uid=phone.fake_uid, model="Test phone",
                       manufacturer="OpenPhoneBackup", caps=caps,
                       bytes_per_second=int(os.environ.get("OPENPHONEBACKUP_FAKE_SPEED", "0")) or None,
                       unplug_marker=Path(phone.fake_path + ".unplugged"))
        return fp.open()
    if kind == "adb":
        from ..backends.android_adb import AndroidAdbBackend

        return AndroidAdbBackend(adb_server.client(), phone.adb_serial)
    if kind == "mtp":
        from ..backends.android_mtp import AndroidMtpBackend

        return AndroidMtpBackend(phone.wpd_pnp, uid_hint=phone.adb_serial or phone.wpd_serial or None)
    if kind == "afc":
        from ..backends.ios_afc import IosAfcBackend

        return IosAfcBackend(phone.udid)
    if kind == "ptp":
        from ..backends.ios_ptp import IosPtpBackend

        return IosPtpBackend(phone.wpd_pnp, uid_hint=phone.udid or phone.wpd_serial or None)
    raise ValueError(f"unknown backend {kind}")
