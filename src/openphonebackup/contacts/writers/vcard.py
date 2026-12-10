"""vCard 3.0 (with photos), vCard 2.1 (quoted-printable, no photos), one file per contact."""

from __future__ import annotations

import base64
from pathlib import Path

from ...core.naming import long_path, numbered, sanitize_component
from ..model import (
    HOME, HOME_FAX, IPHONE, MAIN, MOBILE, OTHER, OTHER_FAX, PAGER, WORK, WORK_FAX, Contact,
)

CRLF = "\r\n"

_TEL_TYPES_30 = {
    MOBILE: "CELL", HOME: "HOME,VOICE", WORK: "WORK,VOICE", MAIN: "MAIN", HOME_FAX: "HOME,FAX",
    WORK_FAX: "WORK,FAX", OTHER_FAX: "FAX", PAGER: "PAGER", IPHONE: "IPHONE,CELL", OTHER: "VOICE",
}
_TEL_TYPES_21 = {
    MOBILE: "CELL", HOME: "HOME", WORK: "WORK", MAIN: "PREF", HOME_FAX: "HOME;FAX",
    WORK_FAX: "WORK;FAX", OTHER_FAX: "FAX", PAGER: "PAGER", IPHONE: "CELL", OTHER: "VOICE",
}
_STD_EMAIL = {HOME: "HOME", WORK: "WORK"}
_IM_X = {"skype": "X-SKYPE", "aim": "X-AIM", "icq": "X-ICQ", "jabber": "X-JABBER", "msn": "X-MSN",
         "yahoo": "X-YAHOO", "qq": "X-QQ", "google talk": "X-GOOGLE-TALK", "hangouts": "X-GOOGLE-TALK"}


def _photo_type(data: bytes) -> str:
    if data[:3] == b"\xff\xd8\xff":
        return "JPEG"
    if data[:4] == b"\x89PNG":
        return "PNG"
    if data[:4] == b"GIF8":
        return "GIF"
    return "JPEG"


# --- vCard 3.0 ------------------------------------------------------------------------------

def esc(value: str) -> str:
    """Escape a text value: backslash, newline, comma, semicolon."""
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    return (value.replace("\\", "\\\\").replace("\n", "\\n")
            .replace(",", "\\,").replace(";", "\\;"))


def fold(line: str, limit: int = 75) -> str:
    """Fold at `limit` octets (UTF-8) without splitting a character. Continuation lines
    start with one space, which counts towards the limit."""
    data = line.encode("utf-8")
    if len(data) <= limit:
        return line
    parts = []
    start = 0
    width = limit
    while start < len(data):
        end = min(start + width, len(data))
        while end < len(data) and (data[end] & 0xC0) == 0x80:   # inside a UTF-8 sequence
            end -= 1
        parts.append(data[start:end].decode("utf-8"))
        start = end
        width = limit - 1
    return (CRLF + " ").join(parts)


class _Lines:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.item = 0

    def add(self, line: str) -> None:
        self.lines.append(fold(line))

    def labelled(self, prop: str, params: str, value: str, label: str | None) -> None:
        """Custom labels use the grouped X-ABLabel form that Apple and Google read."""
        if label:
            self.item += 1
            g = f"item{self.item}."
            self.add(f"{g}{prop}{params}:{value}")
            self.add(f"{g}X-ABLabel:{esc(label)}")
        else:
            self.add(f"{prop}{params}:{value}")


def contact_to_vcard30(c: Contact, photos: bool = True) -> str:
    L = _Lines()
    L.add("BEGIN:VCARD")
    L.add("VERSION:3.0")
    L.add("N:" + ";".join(esc(x) for x in (c.last, c.first, c.middle, c.prefix, c.suffix)))
    L.add("FN:" + esc(c.fn()))
    if c.nickname:
        L.add("NICKNAME:" + esc(c.nickname))
    for prop, val in (("X-PHONETIC-FIRST-NAME", c.phonetic_first),
                      ("X-PHONETIC-MIDDLE-NAME", c.phonetic_middle),
                      ("X-PHONETIC-LAST-NAME", c.phonetic_last)):
        if val:
            L.add(f"{prop}:{esc(val)}")
    if c.company or c.department:
        L.add("ORG:" + esc(c.company) + (";" + esc(c.department) if c.department else ""))
    if c.title:
        L.add("TITLE:" + esc(c.title))
    for p in c.phones:
        std = _TEL_TYPES_30.get(p.label)
        params = f";TYPE={std}" if std else ""
        if p.pref:
            params += ";TYPE=PREF"
        L.labelled("TEL", params, esc(p.value), None if std else p.label)
    for e in c.emails:
        std = _STD_EMAIL.get(e.label)
        params = ";TYPE=INTERNET" + (f",{std}" if std else "")
        custom = None if std or e.label == OTHER else e.label
        L.labelled("EMAIL", params, esc(e.value), custom)
    for a in c.addresses:
        std = {HOME: "HOME", WORK: "WORK"}.get(a.label)
        parts = (a.pobox, a.extended, a.street, a.city, a.region, a.postal_code, a.country)
        if any(parts):
            value = ";".join(esc(x) for x in parts)
        else:
            value = ";;" + esc(a.formatted) + ";;;;"
        custom = None if std or a.label == OTHER else a.label
        L.labelled("ADR", f";TYPE={std}" if std else "", value, custom)
    for w in c.websites:
        L.add("URL:" + esc(w.value))
    for im in c.ims:
        prop = _IM_X.get(im.label.lower())
        if prop:
            L.add(f"{prop}:{esc(im.value)}")
        else:
            L.add(f"IMPP;X-SERVICE-TYPE={esc(im.label or 'Other')}:{esc(im.value)}")
    if c.birthday:
        L.add("BDAY:" + c.birthday)
    for d in c.dates:
        if d.label == "anniversary":
            L.add("X-ANNIVERSARY:" + esc(d.value))
        else:
            L.labelled("X-ABDATE", "", esc(d.value), d.label or OTHER)
    for r in c.related:
        L.labelled("X-ABRELATEDNAMES", "", esc(r.value), r.label or OTHER)
    if c.notes:
        L.add("NOTE:" + esc(c.notes))
    if c.groups:
        L.add("CATEGORIES:" + ",".join(esc(g) for g in c.groups))
    if photos and c.photo:
        L.add(f"PHOTO;ENCODING=b;TYPE={_photo_type(c.photo)}:"
              + base64.b64encode(c.photo).decode("ascii"))
    L.add("END:VCARD")
    return CRLF.join(L.lines) + CRLF


# --- vCard 2.1 ------------------------------------------------------------------------------

def _needs_qp(value: str) -> bool:
    return any(ord(ch) > 126 or ch in "\r\n" for ch in value)


def _qp(value: str) -> str:
    """Quoted-printable UTF-8. Embedded newlines become =0D=0A; lines are soft-broken
    with "=" + CRLF so none is longer than 76 characters."""
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    raw = text.replace("\n", "\r\n").encode("utf-8")
    tokens = [chr(b) if (33 <= b <= 126 and b != 61) or b == 32 else f"={b:02X}" for b in raw]
    if tokens and tokens[-1] == " ":
        tokens[-1] = "=20"
    lines, cur = [], ""
    for tok in tokens:
        if len(cur) + len(tok) > 75:
            lines.append(cur + "=")
            cur = ""
        cur += tok
    lines.append(cur)
    return CRLF.join(lines)


def _prop21(prop: str, params: str, parts: list[str] | str) -> str:
    values = [parts] if isinstance(parts, str) else parts
    # vCard 2.1 only defines "\;" escaping; old phones would show "\\" literally.
    joined = ";".join(v.replace(";", "\\;") for v in values)
    if _needs_qp(joined):
        return f"{prop}{params};CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:{_qp(joined)}"
    return f"{prop}{params}:{joined}"


def contact_to_vcard21(c: Contact) -> str:
    lines = ["BEGIN:VCARD", "VERSION:2.1",
             _prop21("N", "", [c.last, c.first, c.middle, c.prefix, c.suffix]),
             _prop21("FN", "", c.fn())]
    if c.nickname:
        lines.append(_prop21("X-NICKNAME", "", c.nickname))
    if c.company or c.department:
        lines.append(_prop21("ORG", "", [c.company] + ([c.department] if c.department else [])))
    if c.title:
        lines.append(_prop21("TITLE", "", c.title))
    for p in c.phones:
        t = _TEL_TYPES_21.get(p.label, "VOICE")
        pref = ";PREF" if p.pref and "PREF" not in t else ""
        lines.append(_prop21("TEL", ";" + t + pref, p.value))
    for e in c.emails:
        std = _STD_EMAIL.get(e.label)
        lines.append(_prop21("EMAIL", ";INTERNET" + (f";{std}" if std else ""), e.value))
    for a in c.addresses:
        std = {HOME: ";HOME", WORK: ";WORK"}.get(a.label, "")
        parts = [a.pobox, a.extended, a.street, a.city, a.region, a.postal_code, a.country]
        if not any(parts):
            parts = ["", "", a.formatted, "", "", "", ""]
        lines.append(_prop21("ADR", std, parts))
    for w in c.websites:
        lines.append(_prop21("URL", "", w.value))
    if c.birthday:
        lines.append("BDAY:" + c.birthday)
    if c.notes:
        lines.append(_prop21("NOTE", "", c.notes))
    lines.append("END:VCARD")
    return CRLF.join(lines) + CRLF


# --- files -----------------------------------------------------------------------------------

def write_vcard30(contacts: list[Contact], path: Path) -> None:
    with open(long_path(path), "w", encoding="utf-8", newline="") as f:
        for c in contacts:
            f.write(contact_to_vcard30(c))


def write_vcard21(contacts: list[Contact], path: Path) -> None:
    with open(long_path(path), "w", encoding="utf-8", newline="") as f:
        for c in contacts:
            f.write(contact_to_vcard21(c))


def write_individual(contacts: list[Contact], folder: Path) -> int:
    folder.mkdir(parents=True, exist_ok=True)
    used: set[str] = set()
    for c in contacts:
        base = sanitize_component((c.fn() or "Contact")[:80]) + ".vcf"
        name, n = base, 1
        while name.lower() in used:
            n += 1
            name = numbered(base, n)
        used.add(name.lower())
        with open(long_path(folder / name), "w", encoding="utf-8", newline="") as f:
            f.write(contact_to_vcard30(c))
    return len(contacts)
