"""contacts.json: full data including source accounts and photos (base64)."""

from __future__ import annotations

import base64
import json as _json
from pathlib import Path

from ...core.naming import long_path
from ..model import Contact


def write_json(contacts: list[Contact], path: Path, meta: dict | None = None) -> None:
    items = []
    for c in contacts:
        d = c.to_dict()
        if c.photo:
            d["photo_base64"] = base64.b64encode(c.photo).decode("ascii")
        items.append(d)
    payload = {"format": "openphonebackup-contacts", "version": 1, **(meta or {}), "contacts": items}
    with open(long_path(path), "w", encoding="utf-8") as f:
        f.write(_json.dumps(payload, ensure_ascii=False, indent=1))
