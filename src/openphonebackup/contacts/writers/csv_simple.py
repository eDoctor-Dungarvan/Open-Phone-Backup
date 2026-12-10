"""Simple CSV: name, phones, emails. Opens anywhere."""

from __future__ import annotations

import csv
from pathlib import Path

from ...core.naming import long_path
from ..model import Contact

HEADERS = ["Name", "Phones", "Emails"]


def write_simple_csv(contacts: list[Contact], path: Path) -> None:
    with open(long_path(path), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(HEADERS)
        for c in contacts:
            w.writerow([c.fn(), " / ".join(p.value for p in c.phones), " / ".join(e.value for e in c.emails)])
