"""Is Apple's iPhone driver stack available? (plan sections 5 and 6.3)

iTunes installs the "Apple Mobile Device Service" Windows service. The Microsoft Store
"Apple Devices" app may run it differently [VERIFY in Phase 0], so the real test is
whether usbmuxd answers on 127.0.0.1:27015.
"""

from __future__ import annotations

import logging
import os
import socket
import subprocess
from dataclasses import dataclass

log = logging.getLogger(__name__)

USBMUXD_PORT = 27015
SERVICE_HINTS = ("Apple Mobile Device", "AppleMobileDevice")
_CREATE_NO_WINDOW = 0x08000000


@dataclass(frozen=True)
class AppleStatus:
    usbmuxd: bool              # port 27015 answers
    service_name: str | None   # Windows service found (name), if any
    service_running: bool

    @property
    def ok(self) -> bool:
        return self.usbmuxd


def usbmuxd_reachable(timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", USBMUXD_PORT), timeout=timeout):
            return True
    except OSError:
        return False


def find_service() -> tuple[str | None, bool]:
    if os.name != "nt":
        return None, False
    try:
        import win32service

        scm = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_ENUMERATE_SERVICE)
        try:
            for name, display, status in win32service.EnumServicesStatus(scm):
                if any(h.lower() in (name + " " + display).lower() for h in SERVICE_HINTS):
                    return name, status[1] == win32service.SERVICE_RUNNING
        finally:
            win32service.CloseServiceHandle(scm)
    except Exception as e:
        log.debug("service enumeration via pywin32 failed: %s", e)
        try:
            out = subprocess.run(["sc", "query", "state=", "all"], capture_output=True, timeout=10,
                                 creationflags=_CREATE_NO_WINDOW).stdout.decode("mbcs", "replace")
            for block in out.split("\r\n\r\n"):
                if any(h.lower() in block.lower() for h in SERVICE_HINTS):
                    name = block.split("SERVICE_NAME:", 1)[-1].split("\n", 1)[0].strip()
                    return name, "RUNNING" in block
        except (OSError, subprocess.TimeoutExpired):
            pass
    return None, False


def status() -> AppleStatus:
    name, running = find_service()
    return AppleStatus(usbmuxd=usbmuxd_reachable(), service_name=name, service_running=running)
