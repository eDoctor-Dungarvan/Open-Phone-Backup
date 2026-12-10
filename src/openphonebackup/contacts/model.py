"""One internal Contact model filled by every source; all formats are written from it.

Values are kept exactly as stored on the phone (no phone-number reformatting).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

# Normalised labels. Anything else is a custom label kept as text.
MOBILE, HOME, WORK, OTHER, MAIN = "mobile", "home", "work", "other", "main"
HOME_FAX, WORK_FAX, OTHER_FAX, PAGER, IPHONE = "home_fax", "work_fax", "other_fax", "pager", "iphone"

APP_ACCOUNTS = {
    "com.whatsapp": "WhatsApp", "com.whatsapp.w4b": "WhatsApp Business",
    "org.telegram.messenger": "Telegram", "org.telegram.messenger.web": "Telegram",
    "org.thoughtcrime.securesms": "Signal", "com.viber.voip": "Viber",
    "com.facebook.orca": "Messenger", "com.skype.raider": "Skype", "com.skype.m2": "Skype",
    "jp.naver.line.android": "LINE", "com.imo.android.imoim": "imo", "com.discord": "Discord",
    "com.google.android.apps.tachyon": "Google Meet",
}

ACCOUNT_NAMES = {
    "com.google": "Google", "vnd.sec.contact.phone": "Phone", "vnd.sec.contact.sim": "SIM",
    "vnd.sec.contact.sim2": "SIM 2", "com.android.sim": "SIM", "com.android.contacts.sim": "SIM",
    "com.osp.app.signin": "Samsung", "com.samsung.android.coreapps": "Samsung",
    "com.android.exchange": "Exchange", "com.google.android.gm.exchange": "Exchange",
    "com.microsoft.office.outlook.USER_ACCOUNT": "Outlook", "com.xiaomi": "Xiaomi",
    "com.huawei.hwid": "Huawei", "com.oneplus.account": "OnePlus", "com.local.contacts": "Phone",
    "com.android.localphone": "Phone", "Local Phone Account": "Phone",
}


def account_name(account_type: str | None) -> str:
    if not account_type:
        return "Phone"
    return ACCOUNT_NAMES.get(account_type) or APP_ACCOUNTS.get(account_type) or account_type


def is_app_account(account_type: str | None) -> bool:
    return bool(account_type) and account_type in APP_ACCOUNTS


@dataclass
class Item:
    value: str
    label: str = OTHER
    pref: bool = False


@dataclass
class PostalAddress:
    label: str = HOME
    street: str = ""
    pobox: str = ""
    extended: str = ""
    city: str = ""
    region: str = ""
    postal_code: str = ""
    country: str = ""
    formatted: str = ""

    def is_empty(self) -> bool:
        return not any((self.street, self.pobox, self.extended, self.city, self.region,
                        self.postal_code, self.country, self.formatted))

    def one_line(self) -> str:
        parts = [self.street, self.extended, self.pobox, self.city, self.region, self.postal_code, self.country]
        text = ", ".join(p.replace("\n", ", ") for p in parts if p)
        return text or self.formatted.replace("\n", ", ")


@dataclass
class Contact:
    source_id: str = ""
    prefix: str = ""
    first: str = ""
    middle: str = ""
    last: str = ""
    suffix: str = ""
    display_name: str = ""
    phonetic_first: str = ""
    phonetic_middle: str = ""
    phonetic_last: str = ""
    nickname: str = ""
    company: str = ""
    department: str = ""
    title: str = ""
    phones: list[Item] = field(default_factory=list)
    emails: list[Item] = field(default_factory=list)
    addresses: list[PostalAddress] = field(default_factory=list)
    websites: list[Item] = field(default_factory=list)
    ims: list[Item] = field(default_factory=list)        # label = service ("Skype")
    birthday: str = ""                                   # "YYYY-MM-DD" or "--MM-DD"
    dates: list[Item] = field(default_factory=list)      # anniversary, other
    related: list[Item] = field(default_factory=list)    # label = relation ("spouse")
    notes: str = ""
    groups: list[str] = field(default_factory=list)
    photo: bytes | None = None
    accounts: list[str] = field(default_factory=list)

    # --- names -------------------------------------------------------------------------

    def structured_name(self) -> str:
        return " ".join(p for p in (self.prefix, self.first, self.middle, self.last, self.suffix) if p)

    def fn(self) -> str:
        """Display name; falls back to company, then phone, then email (vCard FN rule)."""
        for candidate in (self.display_name, self.structured_name(), self.nickname, self.company):
            if candidate.strip():
                return candidate.strip()
        if self.phones:
            return self.phones[0].value
        if self.emails:
            return self.emails[0].value
        return ""

    def sort_key(self) -> str:
        return (self.last or self.fn() or "").strip().lower() + " " + (self.first or "").lower()

    def has_name(self) -> bool:
        return any(p.strip() for p in (self.display_name, self.first, self.middle, self.last,
                                        self.nickname, self.company))

    def is_empty(self) -> bool:
        """No name, phone, email or address: skipped (counted in the report)."""
        return not (self.has_name() or self.phones or self.emails
                    or any(not a.is_empty() for a in self.addresses))

    def dedupe_key(self) -> tuple:
        """Exact duplicates: same name, phones and emails after trimming spaces."""
        def norm(s: str) -> str:
            return "".join(s.split())
        return (norm(self.fn()).lower(),
                tuple(sorted(norm(p.value) for p in self.phones)),
                tuple(sorted(norm(e.value).lower() for e in self.emails)))

    def tidy(self) -> None:
        """Trim values; drop empty and repeated phones/emails (same value, any label)."""
        for name in ("prefix", "first", "middle", "last", "suffix", "display_name", "phonetic_first",
                     "phonetic_middle", "phonetic_last", "nickname", "company", "department", "title",
                     "birthday"):
            setattr(self, name, (getattr(self, name) or "").strip())
        self.notes = (self.notes or "").strip()
        for attr in ("phones", "emails", "websites", "ims", "dates", "related"):
            seen: set[str] = set()
            items = []
            for it in getattr(self, attr):
                v = (it.value or "").strip()
                key = "".join(v.split()).lower()
                if v and key not in seen:
                    seen.add(key)
                    items.append(Item(v, it.label or OTHER, it.pref))
            setattr(self, attr, items)
        self.addresses = [a for a in self.addresses if not a.is_empty()]
        self.groups = sorted({g.strip() for g in self.groups if g and g.strip()})
        self.accounts = list(dict.fromkeys(a for a in self.accounts if a))

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("photo")
        return d


@dataclass
class CleanResult:
    contacts: list[Contact]
    duplicates: int = 0
    empty: int = 0
    app_made: int = 0

    @property
    def skipped(self) -> int:
        return self.empty + self.app_made


def clean(contacts: list[Contact], app_only_ids: set[str] | None = None) -> CleanResult:
    """Drop empty and app-made entries, write exact duplicates once. Never merges
    different contacts."""
    out: list[Contact] = []
    seen: dict[tuple, Contact] = {}
    res = CleanResult(out)
    for c in contacts:
        c.tidy()
        if app_only_ids and c.source_id in app_only_ids:
            res.app_made += 1
            continue
        if c.is_empty():
            res.empty += 1
            continue
        key = c.dedupe_key()
        if key in seen:
            res.duplicates += 1
            kept = seen[key]
            if kept.photo is None and c.photo is not None:
                kept.photo = c.photo
            kept.accounts = list(dict.fromkeys(kept.accounts + c.accounts))
            continue
        seen[key] = c
        out.append(c)
    out.sort(key=lambda c: c.sort_key())
    return res
