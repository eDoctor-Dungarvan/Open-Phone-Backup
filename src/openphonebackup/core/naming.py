"""Backup file names and paths (plan sections 9 "Filenames and paths" and 11.4-11.5)."""

from __future__ import annotations

import os
import re
from datetime import datetime
from typing import Callable

from .mediatype import split_name

MAX_FULL_PATH = 236          # leaves room for "JPG copies/" and " (2)" under Explorer's 260 limit
MIN_SEGMENT = 12             # don't shorten folder names below this

_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = (
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in "123456789¹²³"}
    | {f"LPT{i}" for i in "123456789¹²³"}
)

LAYOUT_SOURCE = "source"
LAYOUT_MONTH = "month"


def sanitize_component(name: str) -> str:
    """Make one file or folder name legal on Windows."""
    out = _ILLEGAL.sub("_", name)
    # Lone surrogates come from non-UTF-8 names on the phone (surrogateescape).
    out = "".join("_" if 0xD800 <= ord(c) <= 0xDFFF else c for c in out)
    out = out.rstrip(" .")
    if not out:
        out = "_"
    if out.split(".", 1)[0].rstrip(" ").upper() in _RESERVED:
        out = "_" + out
    return out


def sanitize_relpath(rel: str) -> str:
    return "/".join(sanitize_component(p) for p in rel.split("/") if p)


def date_prefix(taken: datetime) -> str:
    return taken.strftime("%Y-%m-%d_%H-%M-%S")


def build_name(original_name: str, *, sniffed_ext: str | None = None, edited: bool = False,
               edited_base: str | None = None, rename_date: datetime | None = None) -> str:
    """File name for the backup copy (not yet sanitised).

    sniffed_ext: extension found by content sniffing, appended to the original name.
    edited: an iPhone edited render; named "<edited_base>_edited.<render ext>".
    rename_date: "Rename to date taken" prefix (the photo's date for a whole Live Photo group).
    """
    name = original_name
    if sniffed_ext:
        name = f"{name}.{sniffed_ext}"
    if edited and edited_base:
        _, ext = split_name(original_name)
        base, _ = split_name(edited_base)
        name = f"{base}_edited.{ext}" if ext else f"{base}_edited"
    if rename_date is not None:
        name = f"{date_prefix(rename_date)}_{name}"
    return name


def build_dir(category_dir: str, layout: str, taken: datetime | None) -> str:
    if layout == LAYOUT_MONTH and taken is not None:
        return f"{category_dir}/{taken:%Y-%m}"
    return category_dir


def fit_path(root: str, rel: str, limit: int = MAX_FULL_PATH) -> str:
    """Shorten deep folder names, then the file name, so len(root\\rel) <= limit."""
    parts = rel.split("/")

    def total() -> int:
        return len(root) + 1 + len("/".join(parts))

    if total() <= limit:
        return rel
    # Folders: deepest first, never the first (category) segment.
    for i in range(len(parts) - 2, 0, -1):
        excess = total() - limit
        if excess <= 0:
            break
        seg = parts[i]
        keep = max(MIN_SEGMENT, len(seg) - excess)
        if keep < len(seg):
            parts[i] = sanitize_component(seg[:keep])
    excess = total() - limit
    if excess > 0:
        stem, ext = split_name(parts[-1])
        keep = max(8, len(stem) - excess)
        parts[-1] = sanitize_component(stem[:keep]) + (f".{ext}" if ext else "")
    return "/".join(parts)


def numbered(name: str, n: int) -> str:
    """"IMG_1 (2).jpg" for n=2."""
    stem, ext = split_name(name)
    return f"{stem} ({n}).{ext}" if ext else f"{stem} ({n})"


def unique_relpath(rel: str, taken: Callable[[str], bool]) -> str:
    """First of rel, "name (2).ext", "(3)"... for which taken() is False."""
    if not taken(rel):
        return rel
    folder, _, name = rel.rpartition("/")
    n = 2
    while True:
        candidate = f"{folder}/{numbered(name, n)}" if folder else numbered(name, n)
        if not taken(candidate):
            return candidate
        n += 1


def long_path(path: str | os.PathLike[str]) -> str:
    r"""Absolute path with the \\?\ prefix on Windows (long paths for all file operations)."""
    p = os.path.abspath(os.fspath(path))
    if os.name != "nt" or p.startswith("\\\\?\\"):
        return p
    if p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + p[2:]
    return "\\\\?\\" + p


def to_local_path(root: str | os.PathLike[str], rel: str) -> str:
    return os.path.join(os.fspath(root), *rel.split("/"))
