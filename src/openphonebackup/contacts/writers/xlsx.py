"""contacts.xlsx: readable spreadsheet, one row per contact."""

from __future__ import annotations

import re
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from ...core.naming import long_path
from ..model import HOME, IPHONE, MOBILE, WORK, Contact

_ILLEGAL_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def _xml_safe(value: str) -> str:
    return _ILLEGAL_XML.sub("", value) if value else ""


COLUMNS = [
    ("Name", 28), ("First name", 16), ("Last name", 18), ("Company", 22), ("Job title", 18),
    ("Mobile", 18), ("Home phone", 18), ("Work phone", 18), ("Other phones", 24), ("Emails", 30),
    ("Address", 40), ("Birthday", 12), ("Notes", 40), ("Groups", 18), ("Account", 16),
]


def write_xlsx(contacts: list[Contact], path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Contacts"
    ws.append([name for name, _ in COLUMNS])
    for i, (_, width) in enumerate(COLUMNS, 1):
        ws.column_dimensions[get_column_letter(i)].width = width
        ws.cell(row=1, column=i).font = Font(bold=True)
    for c in contacts:
        by_label: dict[str, list[str]] = {}
        for p in c.phones:
            by_label.setdefault(p.label, []).append(p.value)
        mobile = by_label.pop(MOBILE, []) + by_label.pop(IPHONE, [])
        home = by_label.pop(HOME, [])
        work = by_label.pop(WORK, [])
        others = [v for vals in by_label.values() for v in vals]
        ws.append([
            _xml_safe(v) for v in (
                c.fn(), c.first, c.last, c.company, c.title,
                "\n".join(mobile), "\n".join(home), "\n".join(work), "\n".join(others),
                "\n".join(e.value for e in c.emails),
                "\n".join(a.one_line() for a in c.addresses),
                c.birthday, c.notes, ", ".join(c.groups), ", ".join(c.accounts),
            )
        ])
    wrap = Alignment(wrap_text=True, vertical="top")
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = wrap
            cell.number_format = "@"     # text: keep phone numbers exactly as stored
            if isinstance(cell.value, str) and cell.value.startswith("="):
                cell.data_type = "s"     # a value, never a formula
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = ws.dimensions
    wb.save(long_path(path))
