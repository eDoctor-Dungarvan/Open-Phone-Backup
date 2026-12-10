"""iPhone over PTP through WPD: fallback when AFC fails. READ-ONLY (plan section 6.4).

Camera Roll only. Needs the iPhone setting "Transfer to Mac or PC > Keep Originals",
otherwise the phone converts on the fly and Windows reports "A device attached to the
system is not functioning". No edited renders; file-system dates may be wrong.

This module must never contain a write, rename or delete call
(tests/unit/test_readonly_guard.py). The device is opened with GENERIC_READ only.
"""

from __future__ import annotations

from .. import messages
from .base import BackendCaps, DeleteResult, EntryReadError, RemoteEntry
from .wpd.backend import WpdBackend


class IosPtpBackend(WpdBackend):
    kind = "ptp"
    platform = "ios"
    caps = BackendCaps(can_delete=False, can_remote_hash=False, accurate_mtime=False,
                       sees_raw_filesystem=False)

    def _storage_id(self, st: dict, index: int, fixed_seen: bool) -> str:
        # Same id as the AFC backend so a job can continue over PTP.
        return "afc" if index == 0 else f"afc{index}"

    def _gen_failure(self, detail: str) -> Exception:
        return EntryReadError(messages.plain(messages.PTP_KEEP_ORIGINALS), detail=detail)

    def scan_notices(self) -> list[tuple[str, str]]:
        return [("ptp_mode", messages.PTP_KEEP_ORIGINALS),
                ("ios_not_available", messages.IPHONE_NOT_AVAILABLE_OVER_USB)]

    def delete(self, entries: list[RemoteEntry]) -> list[DeleteResult]:
        raise PermissionError("iPhone backends are read-only")
