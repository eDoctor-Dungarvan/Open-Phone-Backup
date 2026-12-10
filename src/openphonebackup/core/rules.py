"""Load and compile rules/default_rules.toml (categories, exclusions, filename dates)."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from ..resources import default_rules_file


class RulesError(ValueError):
    pass


def compile_glob(pattern: str) -> re.Pattern[str]:
    """Compile a folder pattern (see the rules file header) to a regex.

    The regex is matched against a folder path relative to the storage root, without
    leading or trailing "/". A trailing "/**" captures the remainder as group "rest".
    """
    pat = pattern.strip().strip("/")
    tail = False
    if pat.endswith("/**"):
        pat, tail = pat[:-3], True
    elif pat == "**":
        return re.compile(r"^(?P<rest>.*)$", re.IGNORECASE | re.DOTALL)
    parts = pat.split("/") if pat else []
    rx = ""
    for i, seg in enumerate(parts):
        last = i == len(parts) - 1
        if seg == "**":
            rx += r"(?:[^/]+/)*"
            continue
        rx += _segment_regex(seg)
        if not last:
            rx += "/"
    if tail:
        rx += r"(?:/(?P<rest>.*))?"
    return re.compile("^" + rx + "$", re.IGNORECASE | re.DOTALL)


_CAPTURE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _segment_regex(seg: str) -> str:
    out = ""
    pos = 0
    for m in _CAPTURE.finditer(seg):
        out += _literal(seg[pos:m.start()])
        out += f"(?P<{m.group(1)}>[^/]+)"
        pos = m.end()
    out += _literal(seg[pos:])
    return out


def _literal(text: str) -> str:
    return re.escape(text).replace(r"\*", r"[^/]*")


@dataclass
class GlobSet:
    patterns: list[str]
    compiled: list[re.Pattern[str]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.compiled = [compile_glob(p) for p in self.patterns]

    def match(self, folder: str) -> re.Match[str] | None:
        for rx in self.compiled:
            m = rx.match(folder)
            if m:
                return m
        return None

    def __bool__(self) -> bool:
        return bool(self.patterns)


@dataclass
class CategoryRule:
    key: str
    group: str
    dest: str
    patterns: GlobSet
    platform: str | None = None
    flatten: bool = False


@dataclass
class GroupInfo:
    priority: int
    cleanup: str  # "on" | "off" | "never"


@dataclass
class FilenameDateRule:
    regex: re.Pattern[str]
    example: str


@dataclass
class Exclusions:
    pending_prefixes: list[str]
    trashed_prefixes: list[str]
    statuses_folders: set[str]
    system_sound_folders: GlobSet
    cache_segments: set[str]
    sticker_folders: GlobSet
    android_data: GlobSet
    android_data_allowed: GlobSet
    nomedia_allowed: GlobSet
    small_image_exempt_groups: set[str]


@dataclass
class Rules:
    source: Path
    small_image_bytes: int
    media_folders: GlobSet
    prune: list[str]
    types: dict[str, set[str]]
    groups: dict[str, GroupInfo]
    categories: list[CategoryRule]
    exclusions: Exclusions
    filename_dates: list[FilenameDateRule]

    def group_priority(self, group: str) -> int:
        info = self.groups.get(group)
        return info.priority if info else 99

    def ext_type(self, ext: str) -> str | None:
        ext = ext.lower()
        for kind in ("image", "video", "audio", "sidecar"):
            if ext in self.types.get(kind, ()):
                return kind
        return None


def load_rules(path: Path | str | None = None) -> Rules:
    path = Path(path) if path else default_rules_file()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise RulesError(f"Can't read rules file {path}: {e}") from e
    try:
        return _parse(path, data)
    except (KeyError, TypeError, re.error) as e:
        raise RulesError(f"Rules file {path} is invalid: {e!r}") from e


def _parse(path: Path, data: dict) -> Rules:
    settings = data.get("settings", {})
    types = {k: {e.lower() for e in v} for k, v in data["types"].items()}
    groups = {
        name: GroupInfo(priority=int(g["priority"]), cleanup=str(g.get("cleanup", "never")))
        for name, g in data["groups"].items()
    }
    categories = []
    for c in data["category"]:
        if c["group"] not in groups:
            raise KeyError(f"category {c['key']}: unknown group {c['group']}")
        categories.append(
            CategoryRule(
                key=c["key"],
                group=c["group"],
                dest=c["dest"],
                patterns=GlobSet(list(c["patterns"])),
                platform=c.get("platform"),
                flatten=bool(c.get("flatten", False)),
            )
        )
    ex = data["exclusions"]
    exclusions = Exclusions(
        pending_prefixes=[p.lower() for p in ex.get("pending_prefixes", [])],
        trashed_prefixes=[p.lower() for p in ex.get("trashed_prefixes", [])],
        statuses_folders={s.lower() for s in ex.get("statuses_folders", [])},
        system_sound_folders=GlobSet(ex.get("system_sound_folders", [])),
        cache_segments={s.lower() for s in ex.get("cache_segments", [])},
        sticker_folders=GlobSet(ex.get("sticker_folders", [])),
        android_data=GlobSet(ex.get("android_data", [])),
        android_data_allowed=GlobSet(ex.get("android_data_allowed", [])),
        nomedia_allowed=GlobSet(ex.get("nomedia_allowed", [])),
        small_image_exempt_groups=set(ex.get("small_image_exempt_groups", [])),
    )
    filename_dates = [
        FilenameDateRule(regex=re.compile(f["regex"], re.IGNORECASE), example=f.get("example", ""))
        for f in data.get("filename_date", [])
    ]
    return Rules(
        source=path,
        small_image_bytes=int(settings.get("small_image_kb", 10)) * 1024,
        media_folders=GlobSet(settings.get("media_folders", [])),
        prune=[p.strip("/") for p in settings.get("prune", [])],
        types=types,
        groups=groups,
        categories=categories,
        exclusions=exclusions,
        filename_dates=filename_dates,
    )
