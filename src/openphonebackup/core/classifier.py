"""Media type, category and exclusions for one phone file (plan sections 7.2-7.4)."""

from __future__ import annotations

from dataclasses import dataclass

from .mediatype import split_ext
from .rules import Rules

OTHER = "other"


@dataclass(frozen=True)
class Category:
    key: str
    group: str
    dest_dir: str     # category folder + kept subfolders, e.g. "WhatsApp/Images/Sent"


@dataclass(frozen=True)
class Classification:
    media_type: str   # "image" | "video" | "audio" | "sidecar" | "unknown"
    ext: str          # lower-case, no dot ("" when none)
    category: Category
    excluded: str | None   # reason code (messages.EXCLUSION_REASONS) or None


def split_path(path: str) -> tuple[str, str]:
    """("DCIM/Camera", "IMG_1.jpg") for "DCIM/Camera/IMG_1.jpg"."""
    if "/" in path:
        folder, name = path.rsplit("/", 1)
        return folder, name
    return "", path


class Classifier:
    def __init__(self, rules: Rules, platform: str):
        self.rules = rules
        self.platform = platform
        self._cat_cache: dict[str, Category] = {}

    # --- media type -----------------------------------------------------------------

    def media_type(self, folder: str, name: str) -> tuple[str | None, str]:
        """(type, ext). Type None means: not media, don't record the file."""
        _, ext = split_ext(name)
        kind = self.rules.ext_type(ext)
        if kind:
            return kind, ext
        if name.startswith("."):
            return None, ext
        if ext in self.rules.types.get("known_other", ()):
            return None, ext
        if self.rules.media_folders.match(folder):
            return "unknown", ext
        return None, ext

    # --- category ---------------------------------------------------------------------

    def category(self, folder: str) -> Category:
        cached = self._cat_cache.get(folder)
        if cached is None:
            cached = self._category(folder)
            self._cat_cache[folder] = cached
        return cached

    def _category(self, folder: str) -> Category:
        for rule in self.rules.categories:
            if rule.platform and rule.platform != self.platform:
                continue
            m = rule.patterns.match(folder)
            if not m:
                continue
            caps = {k: v for k, v in m.groupdict().items() if v is not None}
            rest = caps.pop("rest", None)
            dest = rule.dest.format_map(_Missing(caps))
            if rest and not rule.flatten:
                dest = f"{dest}/{rest}"
            return Category(rule.key, rule.group, dest)
        return Category(OTHER, OTHER, f"Other/{folder}" if folder else "Other")

    # --- exclusions -------------------------------------------------------------------

    def exclusion(self, folder: str, name: str, size: int, media_type: str, group: str) -> str | None:
        ex = self.rules.exclusions
        if size == 0:
            return "empty"
        lname = name.lower()
        segs = folder.split("/") if folder else []
        if any(lname.startswith(p) for p in ex.pending_prefixes):
            return "pending"
        if any(lname.startswith(p) for p in ex.trashed_prefixes):
            return "trashed"
        if any(s.lower() in ex.statuses_folders for s in segs):
            return "statuses"
        if name.startswith(".") or any(s.startswith(".") for s in segs):
            return "hidden"
        if ex.android_data.match(folder) and not ex.android_data_allowed.match(folder):
            return "android_data"
        if ex.system_sound_folders.match(folder):
            return "system_sounds"
        if ex.sticker_folders.match(folder):
            return "stickers"
        if any(s.lower() in ex.cache_segments for s in segs):
            return "cache"
        if media_type == "unknown":
            return "unknown"
        if (media_type == "image" and size < self.rules.small_image_bytes
                and group not in ex.small_image_exempt_groups):
            return "small_image"
        return None

    # --- all together -------------------------------------------------------------------

    def classify(self, path: str, size: int) -> Classification | None:
        folder, name = split_path(path)
        kind, ext = self.media_type(folder, name)
        if kind is None:
            return None
        cat = self.category(folder)
        return Classification(kind, ext, cat, self.exclusion(folder, name, size, kind, cat.group))

    def reclassify_sniffed(self, path: str, size: int, media_type: str) -> str | None:
        """Exclusion for a file whose type was found by sniffing."""
        folder, name = split_path(path)
        return self.exclusion(folder, name, size, media_type, self.category(folder).group)

    def nomedia_allowed(self, folder: str) -> bool:
        return self.rules.exclusions.nomedia_allowed.match(folder) is not None

    def is_raw(self, ext: str) -> bool:
        return ext in self.rules.types.get("raw", ())

    def is_heic(self, ext: str) -> bool:
        return ext in self.rules.types.get("heic", ())


class _Missing(dict):
    def __missing__(self, key: str) -> str:
        return key
