"""adb server handling (plan section 6.1 Setup).

If an adb server already runs on port 5037 (another shop tool), reuse it and never kill
it. Start the bundled adb only when none is running. On exit, stop the server only if
we started it (so the app folder isn't locked).
"""

from __future__ import annotations

import logging
import os
import socket
import subprocess
import threading

import adbutils

from ..resources import adb_exe

log = logging.getLogger(__name__)

HOST = "127.0.0.1"
PORT = 5037
_CREATE_NO_WINDOW = 0x08000000


class AdbUnavailable(RuntimeError):
    """adb can't be started or talked to. `conflict` = another adb version interferes."""

    def __init__(self, message: str, conflict: bool = False):
        super().__init__(message)
        self.conflict = conflict


class AdbServer:
    def __init__(self, exe: str | None = None, socket_timeout: float = 20.0):
        self._explicit_exe = exe
        self.exe = str(exe or adb_exe())
        # If adbutils ever starts a server itself, make it use our adb path and stay USB-only
        # (ADB_MDNS=0 disables wireless LAN discovery on UDP 5353, avoiding Windows Firewall popups).
        os.environ["ADBUTILS_ADB_PATH"] = self.exe
        os.environ.setdefault("ADB_MDNS", "0")
        os.environ.setdefault("ADB_MDNS_AUTO_CONNECT", "")
        self.socket_timeout = socket_timeout
        self.started_by_us = False
        self._lock = threading.Lock()
        self._client: adbutils.AdbClient | None = None

    def refresh_exe(self) -> str:
        """Re-resolve adb.exe (e.g. right after the user downloads platform-tools)."""
        if not self._explicit_exe:
            self.exe = str(adb_exe())
            os.environ["ADBUTILS_ADB_PATH"] = self.exe
        return self.exe

    def is_installed(self) -> bool:
        return os.path.exists(self.refresh_exe())

    @staticmethod
    def _recv_exact(sock: socket.socket, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise OSError("closed")
            buf += chunk
        return bytes(buf)

    def _probe(self) -> int | None:
        """Server version if an adb server answers on 5037. Raw socket on purpose:
        adbutils would silently start its own adb when nothing is listening."""
        try:
            with socket.create_connection((HOST, PORT), timeout=2) as s:
                s.settimeout(3)
                s.sendall(b"000chost:version")
                if self._recv_exact(s, 4) != b"OKAY":
                    return None
                length = int(self._recv_exact(s, 4), 16)
                return int(self._recv_exact(s, length), 16)
        except (OSError, ValueError):
            return None

    def client(self) -> adbutils.AdbClient:
        """A client connected to a running server (starting our adb if needed)."""
        with self._lock:
            self.refresh_exe()
            if self._client is not None and self._probe() is not None:
                return self._client
            version = self._probe()
            if version is None:
                self._start()
                version = self._probe()
                if version is None:
                    raise AdbUnavailable("adb server did not start")
            else:
                log.info("reusing running adb server (version %s)", version)
            self._client = adbutils.AdbClient(host=HOST, port=PORT, socket_timeout=self.socket_timeout)
            return self._client

    def _start(self) -> None:
        self.refresh_exe()
        if not os.path.exists(self.exe):
            raise AdbUnavailable(f"adb not installed yet: {self.exe}")
        log.info("starting adb server: %s", self.exe)
        flags = _CREATE_NO_WINDOW if os.name == "nt" else 0
        env = os.environ.copy()
        env["ADB_MDNS"] = "0"
        env["ADB_MDNS_AUTO_CONNECT"] = ""
        try:
            out = subprocess.run([self.exe, "start-server"], capture_output=True, timeout=30,
                                 creationflags=flags, env=env)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise AdbUnavailable(f"adb start-server failed: {e}") from e
        text = (out.stdout + out.stderr).decode("utf-8", "replace")
        if out.returncode != 0:
            conflict = "doesn't match" in text or "version" in text.lower()
            raise AdbUnavailable(f"adb start-server failed: {text.strip()}", conflict=conflict)
        self.started_by_us = True

    def devices(self) -> list[tuple[str, str]]:
        """[(serial, state)], state in device / unauthorized / offline / ..."""
        try:
            return [(d.serial, d.state) for d in self.client().list()]
        except AdbUnavailable:
            raise
        except Exception as e:
            log.debug("adb list failed: %s", e)
            self._client = None
            return []

    def shutdown(self) -> None:
        if not self.started_by_us:
            return
        flags = _CREATE_NO_WINDOW if os.name == "nt" else 0
        try:
            if os.path.exists(self.exe):
                subprocess.run([self.exe, "kill-server"], capture_output=True, timeout=10, creationflags=flags)
            log.info("stopped the adb server we started")
        except (OSError, subprocess.TimeoutExpired) as e:
            log.warning("adb kill-server failed: %s", e)
        self.started_by_us = False

    def version_text(self) -> str:
        self.refresh_exe()
        if not os.path.exists(self.exe):
            return ""
        flags = _CREATE_NO_WINDOW if os.name == "nt" else 0
        out = subprocess.run([self.exe, "version"], capture_output=True, timeout=10, creationflags=flags)
        return out.stdout.decode("utf-8", "replace").splitlines()[0] if out.stdout else ""
