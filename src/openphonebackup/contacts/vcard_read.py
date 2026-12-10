"""Parse vCards (2.1 / 3.0 / 4.0) into Contact objects with vobject.

Each card is parsed on its own so one broken card can't stop the rest (plan 12A.5:
"export what parses, log the contact id").
"""

from __future__ import annotations

import base64
import logging
import re

import vobject

from .model import (
    HOME, HOME_FAX, IPHONE, MAIN, MOBILE, OTHER, OTHER_FAX, PAGER, WORK, WORK_FAX, Contact, Item,
    PostalAddress,
)

log = logging.getLogger(__name__)

_CARD = re.compile(r"BEGIN:VCARD.*?END:VCARD", re.IGNORECASE | re.DOTALL)
_IM_PROPS = {"X-AIM": "AIM", "X-MSN": "MSN", "X-YAHOO": "Yahoo", "X-SKYPE": "Skype",
             "X-SKYPE-USERNAME": "Skype", "X-QQ": "QQ", "X-GOOGLE-TALK": "Google Talk",
             "X-ICQ": "ICQ", "X-JABBER": "Jabber", "X-GTALK": "Google Talk"}
_APPLE_LABEL = re.compile(r"^_\$!<(.+)>!\$_$")
_ANDROID_RELATION = {"1": "assistant", "2": "brother", "3": "child", "4": "domestic partner",
                     "5": "father", "6": "friend", "7": "manager", "8": "mother", "9": "parent",
                     "10": "partner", "11": "referred by", "12": "relative", "13": "sister", "14": "spouse"}
_ANDROID_EVENT = {"1": "anniversary", "2": "other", "3": "birthday"}


def split_cards(text: str) -> list[str]:
    return _CARD.findall(text)


_V21 = re.compile(r"^VERSION:\s*2\.1\s*$", re.IGNORECASE | re.MULTILINE)
_UNESCAPED_COMMA = re.compile(r"(?<!\\),")


def escape_v21_commas(block: str) -> str:
    """vCard 2.1 commas are literal, but vobject decodes text with 3.0 rules and keeps
    only the part before the first unescaped comma. Escape commas in values (including
    folded and quoted-printable continuation lines) so nothing is cut off."""
    out = []
    qp_continues = False
    for line in block.split("\n"):
        cr = "\r" if line.endswith("\r") else ""
        body = line[:-1] if cr else line
        if not qp_continues and not body.startswith((" ", "\t")) and ":" in body:
            name, _, value = body.partition(":")
            body = name + ":" + _UNESCAPED_COMMA.sub(r"\\,", value)
            is_qp = "QUOTED-PRINTABLE" in name.upper()
        else:
            body = _UNESCAPED_COMMA.sub(r"\\,", body)
            is_qp = qp_continues
        qp_continues = is_qp and body.endswith("=")
        out.append(body + cr)
    return "\n".join(out)


def _types(prop) -> set[str]:
    out: set[str] = set()
    for key, vals in (prop.params or {}).items():
        if key.upper() == "TYPE":
            for v in vals:
                out.update(x.strip().upper() for x in str(v).split(","))
    for v in getattr(prop, "singletonparams", []) or []:
        out.add(str(v).upper())
    return out


def apple_label(text: str) -> str:
    m = _APPLE_LABEL.match(text or "")
    return (m.group(1) if m else text or "").strip()


def norm_label(label: str) -> str:
    """Apple/Google label text -> our label."""
    low = apple_label(label).lower().replace(" ", "")
    return {"mobile": MOBILE, "cell": MOBILE, "home": HOME, "work": WORK, "main": MAIN, "other": OTHER,
            "homefax": HOME_FAX, "workfax": WORK_FAX, "otherfax": OTHER_FAX, "fax": OTHER_FAX,
            "pager": PAGER, "iphone": IPHONE}.get(low, apple_label(label))


def phone_label(types: set[str]) -> str:
    if "FAX" in types:
        return HOME_FAX if "HOME" in types else WORK_FAX if "WORK" in types else OTHER_FAX
    for t, label in (("IPHONE", IPHONE), ("CELL", MOBILE), ("PAGER", PAGER), ("MAIN", MAIN),
                     ("HOME", HOME), ("WORK", WORK)):
        if t in types:
            return label
    custom = [t for t in types if t.startswith("X-")]
    return custom[0][2:].lower() if custom else OTHER


def _str(v) -> str:
    if v is None:
        return ""
    if isinstance(v, list):
        return ", ".join(_str(x) for x in v if x)
    return str(v).replace("\r\n", "\n").replace("\r", "\n")


def _date(v: str) -> str:
    v = v.strip()
    m = re.match(r"^(\d{4})-?(\d{2})-?(\d{2})", v)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.match(r"^--(\d{2})-?(\d{2})", v)
    if m:
        return f"--{m.group(1)}-{m.group(2)}"
    return v


def from_vobject(card) -> Contact:
    c = Contact()
    labels: dict[str, str] = {}
    for prop in card.getChildren():
        if prop.name.upper() == "X-ABLABEL" and prop.group:
            labels[prop.group.lower()] = norm_label(_str(prop.value))

    def label_for(prop, default: str) -> str:
        return labels.get((prop.group or "").lower(), default)

    for prop in card.getChildren():
        name = prop.name.upper()
        val = prop.value
        if name == "N":
            if hasattr(val, "family"):
                c.last, c.first, c.middle = _str(val.family), _str(val.given), _str(val.additional)
                c.prefix, c.suffix = _str(val.prefix), _str(val.suffix)
            elif val:
                c.display_name = c.display_name or _str(val)
        elif name == "FN":
            c.display_name = _str(val)
        elif name in ("NICKNAME", "X-NICKNAME"):
            c.nickname = _str(val)
        elif name == "ORG":
            parts = val if isinstance(val, list) else [val]
            c.company = _str(parts[0]) if parts else ""
            c.department = ", ".join(_str(p) for p in parts[1:] if p)
        elif name == "TITLE":
            c.title = _str(val)
        elif name == "TEL":
            t = _types(prop)
            c.phones.append(Item(_str(val), label_for(prop, phone_label(t)), "PREF" in t))
        elif name == "EMAIL":
            t = _types(prop)
            default = HOME if "HOME" in t else WORK if "WORK" in t else MOBILE if "CELL" in t else OTHER
            c.emails.append(Item(_str(val), label_for(prop, default), "PREF" in t))
        elif name == "ADR":
            t = _types(prop)
            default = HOME if "HOME" in t else WORK if "WORK" in t else OTHER
            if hasattr(val, "street"):
                c.addresses.append(PostalAddress(
                    label=label_for(prop, default), street=_str(val.street), pobox=_str(val.box),
                    extended=_str(val.extended), city=_str(val.city), region=_str(val.region),
                    postal_code=_str(val.code), country=_str(val.country)))
            elif val:
                c.addresses.append(PostalAddress(label=label_for(prop, default), formatted=_str(val)))
        elif name == "URL":
            c.websites.append(Item(_str(val), label_for(prop, OTHER)))
        elif name == "BDAY":
            c.birthday = _date(_str(val))
        elif name in ("X-ANNIVERSARY", "ANNIVERSARY"):
            c.dates.append(Item(_date(_str(val)), "anniversary"))
        elif name == "X-ABDATE":
            c.dates.append(Item(_date(_str(val)), label_for(prop, OTHER).lower()))
        elif name in ("X-ABRELATEDNAMES", "RELATED"):
            c.related.append(Item(_str(val), label_for(prop, OTHER).lower()))
        elif name == "NOTE":
            c.notes = (c.notes + "\n" if c.notes else "") + _str(val)
        elif name == "CATEGORIES":
            c.groups += [g for g in (val if isinstance(val, list) else [val]) if g]
        elif name == "PHOTO":
            if isinstance(val, bytes):
                c.photo = val
            elif isinstance(val, str) and val and not val.lower().startswith(("http", "file:")):
                try:
                    c.photo = base64.b64decode(val, validate=False)
                except ValueError:
                    pass
        elif name in _IM_PROPS:
            c.ims.append(Item(_str(val), _IM_PROPS[name]))
        elif name == "IMPP":
            service = (prop.params.get("X-SERVICE-TYPE") or [""])[0] or _str(val).split(":", 1)[0]
            c.ims.append(Item(_str(val).split(":", 1)[-1], str(service)))
        elif name == "X-PHONETIC-FIRST-NAME":
            c.phonetic_first = _str(val)
        elif name == "X-PHONETIC-MIDDLE-NAME":
            c.phonetic_middle = _str(val)
        elif name == "X-PHONETIC-LAST-NAME":
            c.phonetic_last = _str(val)
        elif name == "X-ANDROID-CUSTOM":
            _android_custom(c, _str(val) if not isinstance(val, list) else ";".join(map(str, val)))
    return c


def _android_custom(c: Contact, raw: str) -> None:
    """X-ANDROID-CUSTOM:vnd.android.cursor.item/<mimetype>;data1;data2;..."""
    parts = re.split(r"(?<!\\);", raw)
    if not parts:
        return
    mime = parts[0].rsplit("/", 1)[-1]
    data = [p.replace("\\;", ";") for p in parts[1:]] + [""] * 15
    if mime == "nickname" and data[0]:
        c.nickname = c.nickname or data[0]
    elif mime == "relation" and data[0]:
        label = _ANDROID_RELATION.get(data[1], data[2] or OTHER)
        c.related.append(Item(data[0], label))
    elif mime == "contact_event" and data[0]:
        label = _ANDROID_EVENT.get(data[1], data[2] or OTHER)
        if label == "birthday":
            c.birthday = c.birthday or _date(data[0])
        else:
            c.dates.append(Item(_date(data[0]), label))


def parse_vcards(text: str) -> tuple[list[Contact], list[str]]:
    contacts: list[Contact] = []
    errors: list[str] = []
    for i, block in enumerate(split_cards(text)):
        try:
            if _V21.search(block):
                block = escape_v21_commas(block)
            card = vobject.readOne(block, allowQP=True, ignoreUnreadable=True)
            contacts.append(from_vobject(card))
        except Exception as e:
            snippet = block[:120].replace("\r", " ").replace("\n", " ")
            log.warning("vCard #%d unreadable (%s): %s", i, e, snippet)
            errors.append(f"card {i}: {e}")
    return contacts, errors
