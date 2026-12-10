"""Android contacts over ADB (plan section 12A.2). Read-only; nothing is installed.

Method A: Android's own vCard export through the contacts provider
          (content read .../contacts/as_multi_vcard/<lookup keys>).
Method B: query the data table and map the standard mimetypes ourselves.

[VERIFY on Android 10-16: that the adb shell may read contacts at all, the lookup-key
format and batch size for as_multi_vcard, photos, SIM contacts.]
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from urllib.parse import quote

from ...backends.android_adb import AndroidAdbBackend, shell_quote
from ..model import (
    HOME, HOME_FAX, MAIN, MOBILE, OTHER, OTHER_FAX, PAGER, WORK, WORK_FAX, Contact, Item,
    PostalAddress, account_name, is_app_account,
)
from ..vcard_read import parse_vcards

log = logging.getLogger(__name__)

CONTACTS_URI = "content://com.android.contacts/contacts"
RAW_URI = "content://com.android.contacts/raw_contacts"
DATA_URI = "content://com.android.contacts/data"
GROUPS_URI = "content://com.android.contacts/groups"
MULTI_VCARD = "content://com.android.contacts/contacts/as_multi_vcard/"
VCARD_BATCH = 50
DATA_COLUMNS = ["contact_id", "raw_contact_id", "account_type", "mimetype"] + [f"data{i}" for i in range(1, 15)]

_ROW = re.compile(r"^Row: \d+ ")
_DENIED = ("Permission Denial", "SecurityException", "Error while accessing provider",
           "java.lang.", "Unknown URI")


class ContactsAccessError(RuntimeError):
    pass


# --- content query output parser -----------------------------------------------------------

def parse_content_query(text: str, columns: list[str]) -> list[dict[str, str | None]]:
    """Parse `content query` output.

    Lines look like "Row: 3 _id=7, lookup=abc, display_name=O'Brien, Mary". Values can
    contain ", " and newlines, so columns are found in their known order and lines that
    don't start with "Row: " continue the previous value.
    """
    raw_rows: list[str] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if _ROW.match(line):
            raw_rows.append(line)
        elif raw_rows:
            raw_rows[-1] += "\n" + line
    out = []
    for raw in raw_rows:
        body = _ROW.sub("", raw, count=1)
        row: dict[str, str | None] = {}
        pos = 0
        for i, col in enumerate(columns):
            prefix = col + "="
            if not body.startswith(prefix, pos):
                log.debug("content query: column %s not where expected in %r", col, body[:120])
                break
            start = pos + len(prefix)
            if i + 1 < len(columns):
                end = body.find(", " + columns[i + 1] + "=", start)
                if end < 0:
                    end = len(body)
                value = body[start:end]
                pos = end + 2
            else:
                value = body[start:].rstrip("\n")
            row[col] = None if value == "NULL" else value
        out.append(row)
    return out


@dataclass
class AndroidContactsResult:
    contacts: list[Contact]
    method: str
    app_only_ids: set[str] = field(default_factory=set)
    notes: list[str] = field(default_factory=list)


class AndroidContactsReader:
    def __init__(self, backend: AndroidAdbBackend):
        self.be = backend

    def _run(self, cmd: str) -> str:
        out = self.be.shell(cmd).decode("utf-8", "replace")
        head = out[:400]
        if any(marker in head for marker in _DENIED) and not head.startswith("Row:"):
            raise ContactsAccessError(head.strip().splitlines()[0] if head.strip() else "access denied")
        return out

    def query(self, uri: str, columns: list[str], where: str | None = None) -> list[dict]:
        cmd = f"content query --uri {uri} --projection {':'.join(columns)}"
        if where:
            cmd += f" --where {shell_quote(where)}"
        out = self._run(cmd)
        if out.strip().startswith("No result found"):
            return []
        return parse_content_query(out, columns)

    def read_bytes(self, uri: str) -> bytes:
        # Use binary-clean exec_raw (no PTY \n -> \r\n corruption on JPEG/PNG contact photos).
        fn = getattr(self.be, "exec_raw", self.be.shell)
        return fn(f"content read --uri {shell_quote(uri)} 2>/dev/null")

    # --- shared ---------------------------------------------------------------------------

    def accounts_by_contact(self) -> tuple[dict[str, list[str]], set[str]]:
        rows = self.query(RAW_URI, ["contact_id", "account_type", "deleted"])
        types: dict[str, set[str | None]] = {}
        for r in rows:
            if r.get("deleted") == "1" or not r.get("contact_id"):
                continue
            types.setdefault(r["contact_id"], set()).add(r.get("account_type"))
        accounts = {cid: sorted({account_name(t) for t in ts if not is_app_account(t)}) for cid, ts in types.items()}
        app_only = {cid for cid, ts in types.items() if ts and all(is_app_account(t) for t in ts)}
        return accounts, app_only

    # --- Method A -------------------------------------------------------------------------

    def method_a(self) -> AndroidContactsResult:
        rows = self.query(CONTACTS_URI, ["_id", "lookup", "display_name"])
        accounts, app_only = self.accounts_by_contact()
        by_name: dict[str, list[str]] = {}
        for r in rows:
            by_name.setdefault((r.get("display_name") or "").strip().lower(), []).append(r["_id"])
        keys = [r["lookup"] for r in rows if r.get("lookup")]
        contacts: list[Contact] = []
        errors = 0
        for i in range(0, len(keys), VCARD_BATCH):
            batch = keys[i:i + VCARD_BATCH]
            data = self.read_bytes(MULTI_VCARD + quote(":".join(batch), safe=""))
            text = data.decode("utf-8", "replace")
            if "BEGIN:VCARD" not in text:
                raise ContactsAccessError(f"as_multi_vcard returned no vCards: {text[:200]!r}")
            cards, errs = parse_vcards(text)
            errors += len(errs)
            contacts += cards
        # vCards carry no contact id: map by batch order when counts match, else by display name.
        app_only_ids: set[str] = set()
        valid_rows = [r for r in rows if r.get("lookup")]
        if len(contacts) == len(valid_rows):
            for c, r in zip(contacts, valid_rows):
                cid = r["_id"]
                c.source_id = cid
                c.accounts = accounts.get(cid, [])
                if cid in app_only:
                    app_only_ids.add(cid)
        else:
            for c in contacts:
                ids = by_name.get(c.fn().strip().lower(), [])
                if ids:
                    c.source_id = ids[0]
                    c.accounts = sorted({a for cid in ids for a in accounts.get(cid, [])})
                    if all(cid in app_only for cid in ids):
                        app_only_ids.add(c.source_id)
        notes = [f"{errors} vCard(s) could not be read"] if errors else []
        log.info("contacts method A: %d contacts from %d lookup keys", len(contacts), len(keys))
        return AndroidContactsResult(contacts, "Android vCard export (ADB)", app_only_ids, notes)

    # --- Method B -------------------------------------------------------------------------

    def method_b(self, photos: bool = True) -> AndroidContactsResult:
        groups = {r["_id"]: r.get("title") or "" for r in self.query(GROUPS_URI, ["_id", "title"])}
        rows = self.query(DATA_URI, DATA_COLUMNS)
        by_contact: dict[str, Contact] = {}
        accounts: dict[str, set[str]] = {}
        app_types: dict[str, set[bool]] = {}
        for r in rows:
            cid = r.get("contact_id")
            if not cid:
                continue
            c = by_contact.setdefault(cid, Contact(source_id=cid))
            at = r.get("account_type")
            app_types.setdefault(cid, set()).add(is_app_account(at))
            if is_app_account(at):
                continue    # "Message +353..." rows etc. duplicate the real contact
            accounts.setdefault(cid, set()).add(account_name(at))
            try:
                _apply_data_row(c, r, groups)
            except Exception as e:   # odd data: export what parses, log the id
                log.warning("contact %s: unreadable %s row: %s", cid, r.get("mimetype"), e)
        for cid, c in by_contact.items():
            c.accounts = sorted(accounts.get(cid, set()))
        app_only = {cid for cid, flags in app_types.items() if flags == {True}}
        if photos:
            self._photos(by_contact)
        log.info("contacts method B: %d contacts from %d data rows", len(by_contact), len(rows))
        return AndroidContactsResult(list(by_contact.values()), "Android contacts database (ADB)", app_only)

    def _photos(self, contacts: dict[str, Contact]) -> None:
        try:
            with_photo = {r["_id"] for r in self.query(CONTACTS_URI, ["_id", "photo_id"]) if r.get("photo_id")}
        except ContactsAccessError:
            return
        for cid in with_photo:
            c = contacts.get(cid)
            if c is None:
                continue
            for suffix in ("display_photo", "photo"):
                data = self.read_bytes(f"{CONTACTS_URI}/{cid}/{suffix}")
                if data[:3] == b"\xff\xd8\xff" or data[:4] == b"\x89PNG":
                    c.photo = data
                    break

    # --- both -----------------------------------------------------------------------------

    def read(self) -> AndroidContactsResult:
        """Method A, falling back to Method B."""
        notes = []
        try:
            res = self.method_a()
            if res.contacts:
                return res
            notes.append("Android vCard export returned no contacts")
        except Exception as e:
            log.info("contacts method A failed: %s", e)
            notes.append(f"Android vCard export failed: {e}")
        res = self.method_b()
        res.notes = notes + res.notes
        return res


_PHONE_TYPES = {"1": HOME, "2": MOBILE, "3": WORK, "4": WORK_FAX, "5": HOME_FAX, "6": PAGER, "7": OTHER,
                "8": "callback", "9": "car", "10": "company main", "11": "isdn", "12": MAIN,
                "13": OTHER_FAX, "14": "radio", "15": "telex", "16": "tty", "17": "work mobile",
                "18": "work pager", "19": "assistant", "20": "mms"}
_EMAIL_TYPES = {"1": HOME, "2": WORK, "3": OTHER, "4": MOBILE}
_ADDR_TYPES = {"1": HOME, "2": WORK, "3": OTHER}
_WEB_TYPES = {"1": "homepage", "2": "blog", "3": "profile", "4": HOME, "5": WORK, "6": "ftp", "7": OTHER}
_IM_PROTOCOLS = {"0": "AIM", "1": "MSN", "2": "Yahoo", "3": "Skype", "4": "QQ", "5": "Google Talk",
                 "6": "ICQ", "7": "Jabber", "8": "NetMeeting"}
_EVENT_TYPES = {"1": "anniversary", "2": OTHER, "3": "birthday"}
_RELATION_TYPES = {"1": "assistant", "2": "brother", "3": "child", "4": "domestic partner", "5": "father",
                   "6": "friend", "7": "manager", "8": "mother", "9": "parent", "10": "partner",
                   "11": "referred by", "12": "relative", "13": "sister", "14": "spouse"}


def _typed(table: dict[str, str], type_value: str | None, custom: str | None, default: str = OTHER) -> str:
    if type_value == "0" and custom:
        return custom
    return table.get(type_value or "", default)


def _apply_data_row(c: Contact, r: dict, groups: dict[str, str]) -> None:
    mime = (r.get("mimetype") or "").rsplit("/", 1)[-1]
    d = {i: (r.get(f"data{i}") or "") for i in range(1, 15)}
    if mime == "name":
        c.display_name = c.display_name or d[1]
        c.first, c.last = c.first or d[2], c.last or d[3]
        c.prefix, c.middle, c.suffix = c.prefix or d[4], c.middle or d[5], c.suffix or d[6]
        c.phonetic_first = c.phonetic_first or d[7]
        c.phonetic_middle = c.phonetic_middle or d[8]
        c.phonetic_last = c.phonetic_last or d[9]
    elif mime == "phone_v2" and d[1]:
        c.phones.append(Item(d[1], _typed(_PHONE_TYPES, d[2], d[3])))
    elif mime == "email_v2" and d[1]:
        c.emails.append(Item(d[1], _typed(_EMAIL_TYPES, d[2], d[3])))
    elif mime == "postal-address_v2":
        c.addresses.append(PostalAddress(
            label=_typed(_ADDR_TYPES, d[2], d[3], HOME), formatted=d[1], street=d[4], pobox=d[5],
            extended=d[6], city=d[7], region=d[8], postal_code=d[9], country=d[10]))
    elif mime == "organization":
        c.company = c.company or d[1]
        c.title = c.title or d[4]
        c.department = c.department or d[5]
    elif mime == "nickname" and d[1]:
        c.nickname = c.nickname or d[1]
    elif mime == "note" and d[1]:
        c.notes = (c.notes + "\n" if c.notes else "") + d[1]
    elif mime == "website" and d[1]:
        c.websites.append(Item(d[1], _typed(_WEB_TYPES, d[2], d[3])))
    elif mime == "im" and d[1]:
        service = d[6] if d[5] == "-1" else _IM_PROTOCOLS.get(d[5], "IM")
        c.ims.append(Item(d[1], service))
    elif mime == "contact_event" and d[1]:
        label = _typed(_EVENT_TYPES, d[2], d[3])
        if label == "birthday":
            c.birthday = c.birthday or d[1]
        else:
            c.dates.append(Item(d[1], label))
    elif mime == "relation" and d[1]:
        c.related.append(Item(d[1], _typed(_RELATION_TYPES, d[2], d[3])))
    elif mime == "group_membership" and d[1]:
        title = groups.get(d[1], "")
        if title and title not in ("My Contacts", "Starred in Android", "Contacts"):
            c.groups.append(title)
    elif mime == "sip_address" and d[1]:
        c.ims.append(Item(d[1], "SIP"))
    # Any other mimetype (vnd.com.whatsapp..., etc.) is app-specific: ignored.
