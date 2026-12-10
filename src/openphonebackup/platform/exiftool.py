"""Bundled ExifTool in -stay_open batch mode (plan section 11.2).

One process per job, requests serialised by a lock. Read-only: we never pass any
option that writes to files.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
from pathlib import Path

log = logging.getLogger(__name__)

DATE_TAGS = [
    "-EXIF:DateTimeOriginal", "-EXIF:SubSecTimeOriginal", "-EXIF:OffsetTimeOriginal",
    "-EXIF:CreateDate", "-EXIF:OffsetTime",
    "-XMP:DateTimeOriginal", "-XMP:CreateDate", "-XMP:DateCreated",
    "-QuickTime:CreationDate", "-QuickTime:CreateDate", "-QuickTime:MediaCreateDate",
    "-File:FileType",
]

_CREATE_NO_WINDOW = 0x08000000


class ExifToolError(RuntimeError):
    pass


class ExifTool:
    def __init__(self, exe: Path | str, timeout: float = 60.0):
        self.exe = Path(exe)
        self.timeout = timeout
        self._proc: subprocess.Popen[bytes] | None = None
        self._lock = threading.Lock()
        self._counter = 0
        self._stderr: list[str] = []

    # --- lifecycle --------------------------------------------------------------------

    def start(self) -> None:
        if self._proc and self._proc.poll() is None:
            return
        if not self.exe.exists():
            raise ExifToolError(f"ExifTool not found at {self.exe}")
        args = [
            str(self.exe), "-stay_open", "True", "-@", "-",
            "-common_args", "-charset", "filename=utf8", "-json", "-G0",
            "-api", "QuickTimeUTC=1", "-api", "WindowsLongPath=1", "-fast2", "-m", "-q",
        ]
        flags = _CREATE_NO_WINDOW if os.name == "nt" else 0
        self._proc = subprocess.Popen(
            args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=flags,
        )
        threading.Thread(target=self._drain_stderr, args=(self._proc,), daemon=True).start()

    def _drain_stderr(self, proc: subprocess.Popen[bytes]) -> None:
        assert proc.stderr is not None
        for raw in iter(proc.stderr.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip()
            if line:
                self._stderr.append(line)
                del self._stderr[:-50]
                log.debug("exiftool: %s", line)

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if not proc:
            return
        try:
            if proc.poll() is None and proc.stdin:
                proc.stdin.write(b"-stay_open\nFalse\n")
                proc.stdin.flush()
                proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()

    def __enter__(self) -> "ExifTool":
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # --- requests ---------------------------------------------------------------------

    def execute(self, args: list[str]) -> bytes:
        with self._lock:
            self.start()
            proc = self._proc
            assert proc and proc.stdin and proc.stdout
            self._counter += 1
            marker = f"{{ready{self._counter}}}".encode()
            payload = "\n".join(args + [f"-execute{self._counter}"]) + "\n"
            try:
                proc.stdin.write(payload.encode("utf-8"))
                proc.stdin.flush()
            except OSError as e:
                self._proc = None
                raise ExifToolError(f"ExifTool stopped: {e}") from e
            out = bytearray()
            timer = threading.Timer(self.timeout, proc.kill)
            timer.start()
            try:
                while True:
                    line = proc.stdout.readline()
                    if not line:
                        self._proc = None
                        raise ExifToolError("ExifTool exited: " + " | ".join(self._stderr[-3:]))
                    if line.rstrip(b"\r\n") == marker:
                        break
                    out += line
            finally:
                timer.cancel()
            return bytes(out)

    def read_dates(self, paths: list[Path]) -> list[dict]:
        """One dict per path (same order); empty dict when nothing could be read."""
        if not paths:
            return []
        raw = self.execute(DATE_TAGS + [str(p) for p in paths])
        by_path: dict[str, dict] = {}
        if raw.strip():
            try:
                for item in json.loads(raw.decode("utf-8", "replace")):
                    by_path[_norm(item.get("SourceFile", ""))] = item
            except json.JSONDecodeError as e:
                log.warning("ExifTool returned unreadable output: %s", e)
        return [by_path.get(_norm(str(p)), {}) for p in paths]

    def version(self) -> str:
        return self.execute(["-ver"]).decode().strip()


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))
