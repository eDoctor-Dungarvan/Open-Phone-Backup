"""Android over MTP ("File transfer" mode) through WPD (plan section 6.2).

Shows the phone's media index, not the raw file system; no remote checksums; slow with
tens of thousands of files; some phones drop MTP when the screen locks.

UNVERIFIED on real phones until docs/phase0-findings.md says otherwise.
"""

from __future__ import annotations

from .base import BackendCaps
from .wpd.backend import WpdBackend


class AndroidMtpBackend(WpdBackend):
    kind = "mtp"
    platform = "android"
    # MTP dates can be the phone's indexing date: lowest trust (section 11.2).
    caps = BackendCaps(can_delete=False, can_remote_hash=False, accurate_mtime=False,
                       sees_raw_filesystem=False)
