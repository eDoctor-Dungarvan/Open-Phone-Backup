"""Android over ADB (plan section 6.1). Fast, raw file access, checksums on the phone.

Talks to the adb server through adbutils for transports, but runs the sync protocol
(LIST/RECV/STAT) itself so that every socket has a timeout (stall detection), paths with
non-UTF-8 bytes work (surrogateescape) and nothing is buffered whole in memory.

UNVERIFIED on real phones until docs/phase0-findings.md says otherwise.
"""

from __future__ import annotations

import logging
import re
import socket
import struct
import threading
from datetime import datetime, timezone
from typing import BinaryIO, Iterator

import adbutils
from adbutils.errors import AdbError, AdbTimeout

from .. import messages
from .base import (
    STALL_SECONDS, BackendCaps, DeleteResult, DeviceGone, DeviceInfo, DeviceLocked,
    EntryReadError, EntryVanished, NotAuthorized, ProgressFn, PruneFn, ReadStalled,
    RemoteEntry, Storage, check_cancel,
)

log = logging.getLogger(__name__)

INTERNAL_ROOT = "/storage/emulated/0"
_SD_NAME = re.compile(r"^[0-9A-F]{4}-[0-9A-F]{4}$", re.IGNORECASE)
_S_IFMT = 0o170000
_S_IFDIR = 0o040000
_S_IFREG = 0o100000


def shell_quote(s: str) -> str:
    """Single-quote for the Android shell: ' becomes '\\''."""
    return "'" + s.replace("'", "'\\''") + "'"


def enc(s: str) -> bytes:
    return s.encode("utf-8", "surrogateescape")


def dec(b: bytes) -> str:
    return b.decode("utf-8", "surrogateescape")


def parse_stat_line(line: bytes) -> tuple[int, int, str] | None:
    """b"123/1700000000//storage/emulated/0/DCIM/x.jpg" -> (123, 1700000000, path)."""
    parts = line.split(b"/", 2)
    if len(parts) != 3 or not parts[0].isdigit() or not parts[2]:
        return None
    mt = parts[1]
    if not (mt.isdigit() or (mt.startswith(b"-") and len(mt) > 1 and mt[1:].isdigit())):
        return None
    return int(parts[0]), max(0, int(mt)), dec(parts[2])


class AndroidAdbBackend:
    kind = "adb"

    def __init__(self, client: adbutils.AdbClient, serial: str, timeout: float = STALL_SECONDS):
        self.client = client
        self.serial = serial
        self.timeout = timeout
        self.device = client.device(serial)
        self._hash_tools: dict[str, bool] | None = None
        self._lock = threading.Lock()
        self.caps = BackendCaps(can_delete=False, can_remote_hash=True, accurate_mtime=True,
                                sees_raw_filesystem=True)
        self._check_state()

    # --- connection state --------------------------------------------------------------

    def state(self) -> str | None:
        try:
            for d in self.client.list():
                if d.serial == self.serial:
                    return d.state
        except Exception:
            return None
        return None

    def _check_state(self) -> None:
        st = self.state()
        if st is None:
            raise DeviceGone(f"adb device {self.serial} not present")
        if st == "unauthorized":
            raise NotAuthorized(messages.ADB_UNAUTHORIZED)
        if st != "device":
            raise DeviceGone(f"adb device state {st}")

    def _map_error(self, e: Exception, what: str) -> Exception:
        """Turn a transport failure into DeviceGone / NotAuthorized / ReadStalled."""
        st = self.state()
        if st is None or st == "offline":
            return DeviceGone(f"{what}: device gone ({e})")
        if st == "unauthorized":
            return NotAuthorized(messages.ADB_UNAUTHORIZED, detail=str(e))
        if isinstance(e, (socket.timeout, AdbTimeout, TimeoutError)):
            return ReadStalled(f"{what}: timeout")
        return DeviceGone(f"{what}: {e}")

    # --- low level --------------------------------------------------------------------

    def _transport(self, timeout: float | None = None):
        try:
            c = self.device.open_transport(timeout=timeout or self.timeout)
        except Exception as e:
            raise self._map_error(e, "open transport") from e
        c.conn.settimeout(timeout or self.timeout)
        return c

    def _send_service(self, c, service: bytes, cmd: str | bytes) -> None:
        payload = service + (cmd if isinstance(cmd, bytes) else enc(cmd))
        if len(payload) > 0xFFFF:
            raise EntryReadError(f"adb command too long ({len(payload)} bytes)")
        c.conn.sendall(b"%04x" % len(payload) + payload)
        c.check_okay()

    def _shell(self, cmd: str | bytes, timeout: float | None = None) -> bytes:
        """Run a shell command, return raw stdout+stderr bytes."""
        c = self._transport(timeout)
        try:
            self._send_service(c, b"shell:", cmd)
            chunks = []
            while True:
                block = c.conn.recv(65536)
                if not block:
                    break
                chunks.append(block)
            return b"".join(chunks)
        except AdbError as e:
            raise self._map_error(e, "shell") from e
        except OSError as e:
            raise self._map_error(e, "shell") from e
        finally:
            c.close()

    def _exec(self, cmd: str | bytes, timeout: float | None = None) -> bytes:
        """Run a command via ADB exec: (binary-clean, no PTY \\n -> \\r\\n mangling).
        Falls back to shell: only if an ancient adbd rejects exec:."""
        c = self._transport(timeout)
        try:
            self._send_service(c, b"exec:", cmd)
            chunks = []
            while True:
                block = c.conn.recv(65536)
                if not block:
                    break
                chunks.append(block)
            return b"".join(chunks)
        except AdbError as e:
            msg = str(e).lower()
            if "unknown" in msg or "closed" in msg or "exec" in msg:
                log.debug("adb exec: unsupported (%s), falling back to shell:", e)
                return self._shell(cmd, timeout)
            raise self._map_error(e, "exec") from e
        except OSError as e:
            raise self._map_error(e, "exec") from e
        finally:
            c.close()

    def _shell_lines(self, cmd: str | bytes, timeout: float | None = None) -> Iterator[bytes]:
        """Stream a shell command's output line by line (for big find output)."""
        c = self._transport(timeout)
        try:
            self._send_service(c, b"shell:", cmd)
            rest = b""
            while True:
                block = c.conn.recv(1 << 16)
                if not block:
                    break
                rest += block
                *lines, rest = rest.split(b"\n")
                yield from lines
            if rest:
                yield rest
        except (AdbError, OSError) as e:
            raise self._map_error(e, "shell stream") from e
        finally:
            c.close()

    def _sync(self, timeout: float | None = None):
        c = self._transport(timeout)
        try:
            c.conn.sendall(b"0005sync:")
            c.check_okay()
        except (AdbError, OSError) as e:
            c.close()
            raise self._map_error(e, "sync") from e
        return c

    @staticmethod
    def _recv_exact(sock: socket.socket, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionResetError("adb connection closed")
            buf += chunk
        return bytes(buf)

    def shell(self, cmd: str | bytes, timeout: float | None = None) -> bytes:
        """Run a read-only shell command (contacts readers, Phase 0 spike)."""
        return self._shell(cmd, timeout)

    def exec_raw(self, cmd: str | bytes, timeout: float | None = None) -> bytes:
        """Run a read-only command returning exact binary bytes without PTY CRLF conversion."""
        return self._exec(cmd, timeout)

    def getprop(self, name: str) -> str:
        return dec(self._shell(f"getprop {name}")).strip()

    # --- info -------------------------------------------------------------------------

    def info(self) -> DeviceInfo:
        props = {}
        for line in dec(self._shell("getprop")).splitlines():
            m = re.match(r"^\[(.+?)\]: \[(.*)\]$", line.strip())
            if m:
                props[m.group(1)] = m.group(2)
        model = props.get("ro.product.model", "")
        market = (props.get("ro.product.marketname") or props.get("ro.product.vendor.marketname")
                  or props.get("ro.config.marketing_name") or "")
        name = market or model
        maker = props.get("ro.product.manufacturer") or "Android"
        maker = maker.title() if maker.islower() else maker
        try:
            dn = dec(self._shell("settings get global device_name")).strip()
            if dn and dn != "null":
                name = dn
        except Exception:
            pass
        return DeviceInfo(
            uid=self.serial, platform="android",
            manufacturer=maker, model=model or market,
            os_version="Android " + props.get("ro.build.version.release", "?"),
            name=name, battery_pct=self.battery(),
        )

    def battery(self) -> int | None:
        try:
            out = dec(self._shell("dumpsys battery"))
        except Exception:
            return None
        m = re.search(r"^\s*level:\s*(\d+)", out, re.MULTILINE)
        return int(m.group(1)) if m else None

    # --- storages ------------------------------------------------------------------------

    def storages(self) -> list[Storage]:
        out = dec(self._shell("ls /storage 2>/dev/null"))
        names = out.split()
        result = []
        test = dec(self._shell(f"ls -d {INTERNAL_ROOT}/DCIM {INTERNAL_ROOT} 2>&1"))
        if "Permission denied" in test and "No such" not in test:
            raise DeviceLocked("internal storage not readable (locked?)")
        if "emulated" in names or INTERNAL_ROOT in test:
            total, free = self._df(INTERNAL_ROOT)
            result.append(Storage("internal", "Internal storage", total, free, handle=INTERNAL_ROOT))
        for n in names:
            if _SD_NAME.match(n):
                root = f"/storage/{n}"
                total, free = self._df(root)
                result.append(Storage(f"sd:{n}", "SD card", total, free, handle=root))
        return result

    def _df(self, path: str) -> tuple[int | None, int | None]:
        try:
            out = dec(self._shell(f"df -k {shell_quote(path)} 2>/dev/null")).splitlines()
        except Exception:
            return None, None
        for line in out[1:]:
            cols = line.split()
            # Filesystem 1K-blocks Used Available Use% Mounted on
            if len(cols) >= 4 and cols[1].isdigit() and cols[3].isdigit():
                return int(cols[1]) * 1024, int(cols[3]) * 1024
        return None, None

    # --- walk ---------------------------------------------------------------------------

    def walk(self, storage: Storage, prune: PruneFn) -> Iterator[RemoteEntry]:
        root = storage.handle
        pruned_cache: dict[str, bool] = {}

        def is_pruned(rel_dir: str) -> bool:
            if not rel_dir:
                return False
            hit = pruned_cache.get(rel_dir)
            if hit is None:
                parent = rel_dir.rsplit("/", 1)[0] if "/" in rel_dir else ""
                hit = is_pruned(parent) or prune(rel_dir)
                pruned_cache[rel_dir] = hit
            return hit

        good = bad = 0
        yielded: set[str] = set()
        # Trailing "/" makes find descend into a symlinked root; "*/Android/obb" matches
        # however find joins the paths.
        cmd = (f"find {shell_quote(root + '/')} -path '*/Android/obb' -prune "
               f"-o -type f -exec stat -c '%s/%Y/%n' {{}} + 2>/dev/null; echo __MP_RC=$?")
        rc = None
        for line in self._shell_lines(cmd, timeout=max(self.timeout, 120)):
            line = line.rstrip(b"\r")
            if line.startswith(b"__MP_RC="):
                rc = line[8:].strip()
                continue
            parsed = parse_stat_line(line)
            if parsed is None:
                bad += 1
                log.info("adb find: unparsed line %r", line[:200])
                continue
            size, mtime, path = parsed
            path = path.replace("//", "/")
            if not path.startswith(root + "/"):
                bad += 1
                continue
            rel = path[len(root) + 1:]
            parent = rel.rsplit("/", 1)[0] if "/" in rel else ""
            if is_pruned(parent):
                continue
            good += 1
            yielded.add(rel)
            yield self._entry(storage.id, rel, path, size, mtime)
        log.info("adb find on %s: %d entries, %d unparsed, rc=%s", root, good, bad, rc)
        # Only fall back when find produced nothing (and failed or saw errors) or failed heavily,
        # never because of a single odd filename out of tens of thousands.
        need_fallback = (good == 0 and (bad > 0 or rc not in (None, b"0"))) or (bad > max(20, good // 5))
        if need_fallback:
            log.warning("falling back to sync LIST walk on %s", root)
            for entry in self._walk_list(storage, root, "", is_pruned):
                if entry.path not in yielded:
                    yield entry

    def _walk_list(self, storage: Storage, root: str, rel_dir: str, is_pruned) -> Iterator[RemoteEntry]:
        stack = [rel_dir]
        while stack:
            rel = stack.pop()
            absdir = f"{root}/{rel}" if rel else root
            for mode, size, mtime, name in self._list(absdir):
                if name in (".", ".."):
                    continue
                child = f"{rel}/{name}" if rel else name
                kind = mode & _S_IFMT
                if kind == _S_IFDIR:
                    if child.lower() != "android/obb" and not is_pruned(child):
                        stack.append(child)
                elif kind == _S_IFREG:
                    yield self._entry(storage.id, child, f"{root}/{child}", size, mtime)

    def _entry(self, sid: str, rel: str, abspath: str, size: int, mtime: int) -> RemoteEntry:
        name = rel.rsplit("/", 1)[-1]
        if any(0xDC80 <= ord(ch) <= 0xDCFF for ch in rel):
            log.info("non-UTF-8 file name on phone: %r", rel)
        return RemoteEntry(sid, rel, size,
                           datetime.fromtimestamp(mtime, tz=timezone.utc) if mtime else None,
                           handle=abspath, hidden_flag=name.startswith("."))

    def _list(self, path: str) -> Iterator[tuple[int, int, int, str]]:
        """List a directory via sync v2 LIS2 (64-bit sizes for 4GB+ videos), falling back to LIST."""
        c = self._sync()
        try:
            p = enc(path)
            # Try LIS2 first (64-bit size & mtime); older adbd closes or returns FAIL.
            c.conn.sendall(b"LIS2" + struct.pack("<I", len(p)) + p)
            hdr = self._recv_exact(c.conn, 4)
            if hdr in (b"DNT2", b"DONE"):
                while True:
                    if hdr == b"DONE":
                        self._recv_exact(c.conn, 68)
                        return
                    if hdr != b"DNT2":
                        raise EntryReadError(f"LIS2 {path}: unexpected {hdr!r}")
                    # struct sync_dent_v2: error(I), dev(Q), ino(Q), mode(I), nlink(I), uid(I), gid(I),
                    #                      size(Q), atime(q), mtime(q), ctime(q), namelen(I) = 68 bytes
                    fields = struct.unpack("<IQQIIIIQqqqI", self._recv_exact(c.conn, 68))
                    mode, size, mtime, namelen = fields[3], fields[7], fields[9], fields[11]
                    name = dec(self._recv_exact(c.conn, namelen))
                    yield mode, size, max(0, mtime), name
                    hdr = self._recv_exact(c.conn, 4)
        except (OSError, EntryReadError):
            pass
        finally:
            c.close()

        # Legacy 32-bit LIST fallback
        c = self._sync()
        try:
            p = enc(path)
            c.conn.sendall(b"LIST" + struct.pack("<I", len(p)) + p)
            while True:
                hdr = self._recv_exact(c.conn, 4)
                if hdr == b"DONE":
                    self._recv_exact(c.conn, 16)
                    return
                if hdr != b"DENT":
                    raise EntryReadError(f"LIST {path}: unexpected {hdr!r}")
                mode, size, mtime, namelen = struct.unpack("<IIII", self._recv_exact(c.conn, 16))
                name = dec(self._recv_exact(c.conn, namelen))
                yield mode, size, mtime, name
        except OSError as e:
            raise self._map_error(e, "LIST") from e
        finally:
            c.close()

    # --- read --------------------------------------------------------------------------

    def read(self, entry: RemoteEntry, sink: BinaryIO, progress: ProgressFn,
             cancel: threading.Event) -> int:
        path = entry.handle or entry.path
        c = self._sync()
        total = 0
        try:
            p = enc(path)
            c.conn.sendall(b"RECV" + struct.pack("<I", len(p)) + p)
            while True:
                check_cancel(cancel)
                hdr = self._recv_exact(c.conn, 8)
                tag, n = hdr[:4], struct.unpack("<I", hdr[4:])[0]
                if tag == b"DATA":
                    data = self._recv_exact(c.conn, n)
                    sink.write(data)
                    total += n
                    progress(n)
                elif tag == b"DONE":
                    return total
                elif tag == b"FAIL":
                    msg = dec(self._recv_exact(c.conn, n))
                    if "No such file" in msg or "not found" in msg.lower():
                        raise EntryVanished(msg)
                    raise EntryReadError(msg)
                else:
                    raise EntryReadError(f"RECV {path}: unexpected {tag!r}")
        except OSError as e:
            raise self._map_error(e, "RECV") from e
        finally:
            c.close()

    def read_head(self, entry: RemoteEntry, n: int) -> bytes:
        path = entry.handle or entry.path
        return self._exec(b"head -c %d " % n + enc(shell_quote(path)) + b" 2>/dev/null")[:n]

    # --- hashes / stat -------------------------------------------------------------------

    def _tools(self) -> dict[str, bool]:
        if self._hash_tools is None:
            out = dec(self._shell("for t in sha256sum md5sum; do command -v $t >/dev/null 2>&1 "
                                  "&& echo $t; done"))
            found = set(out.split())
            self._hash_tools = {"sha256": "sha256sum" in found, "md5": "md5sum" in found}
            log.info("hash tools on phone: %s", self._hash_tools)
        return self._hash_tools

    def remote_hash(self, entry: RemoteEntry, algo: str) -> str | None:
        if not self._tools().get(algo):
            return None
        path = entry.handle or entry.path
        out = self._shell(enc(f"{algo}sum ") + enc(shell_quote(path)) + b" 2>/dev/null",
                          timeout=max(self.timeout, 300))
        token = out.split(b" ", 1)[0].strip()
        if re.fullmatch(rb"[0-9a-fA-F]{32,64}", token):
            return token.decode().lower()
        return None

    def stat(self, entry: RemoteEntry) -> RemoteEntry | None:
        path = entry.handle or entry.path
        out = self._shell(b"stat -c '%s/%Y' " + enc(shell_quote(path)) + b" 2>/dev/null").strip()
        m = re.fullmatch(rb"(\d+)/(\d+)", out)
        if not m:
            return None
        return entry.with_(size=int(m.group(1)),
                           mtime=datetime.fromtimestamp(int(m.group(2)), tz=timezone.utc))

    # --- extras -------------------------------------------------------------------------

    def other_users(self) -> list[str]:
        """Secure Folder, Private Space, Dual Messenger... (other Android users)."""
        try:
            out = dec(self._shell("pm list users"))
        except Exception:
            return []
        users = []
        for m in re.finditer(r"UserInfo\{(\d+):([^:}]*)", out):
            if m.group(1) != "0":
                users.append(m.group(2) or f"user {m.group(1)}")
        return users

    def scan_notices(self) -> list[tuple[str, str]]:
        users = self.other_users()
        if users:
            return [("other_users", messages.SECURE_FOLDER + f" (Found: {', '.join(users)})")]
        return []

    def delete(self, entries: list[RemoteEntry]) -> list[DeleteResult]:
        raise NotImplementedError("Phone cleanup is not enabled until Phase 0 verification")

    def close(self) -> None:
        pass
