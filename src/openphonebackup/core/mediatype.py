"""Media type by extension and by magic bytes (plan section 7.2)."""

from __future__ import annotations

from dataclasses import dataclass

SNIFF_BYTES = 32

_HEIF_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1", b"heim", b"heis"}
_MP4_BRANDS = {b"isom", b"iso2", b"iso4", b"iso5", b"iso6", b"mp41", b"mp42", b"avc1", b"dash",
               b"mmp4", b"msnv", b"f4v "}


@dataclass(frozen=True)
class Sniffed:
    ext: str          # extension to add to the backup copy name (no dot)
    media_type: str   # "image" | "video" | "audio"


def split_name(name: str) -> tuple[str, str]:
    """("IMG_1", "JPG") for "IMG_1.JPG", extension case kept. A leading dot alone is not
    an extension."""
    dot = name.rfind(".")
    if dot <= 0 or dot == len(name) - 1:
        return name, ""
    return name[:dot], name[dot + 1:]


def split_ext(name: str) -> tuple[str, str]:
    """("IMG_1", "jpg") for "IMG_1.JPG" (lower-case extension, for type checks)."""
    stem, ext = split_name(name)
    return stem, ext.lower()


def sniff(head: bytes) -> Sniffed | None:
    """Identify a file from its first bytes. None when unknown."""
    h = head[:SNIFF_BYTES]
    if h.startswith(b"\xff\xd8\xff"):
        return Sniffed("jpg", "image")
    if h.startswith(b"\x89PNG"):
        return Sniffed("png", "image")
    if h.startswith(b"GIF8"):
        return Sniffed("gif", "image")
    if h.startswith(b"RIFF") and len(h) >= 12:
        kind = h[8:12]
        if kind == b"WEBP":
            return Sniffed("webp", "image")
        if kind == b"WAVE":
            return Sniffed("wav", "audio")
        if kind == b"AVI ":
            return Sniffed("avi", "video")
    if len(h) >= 12 and h[4:8] == b"ftyp":
        brand = h[8:12]
        if brand in _HEIF_BRANDS:
            return Sniffed("heic", "image")
        if brand in (b"avif", b"avis"):
            return Sniffed("avif", "image")
        if brand == b"qt  ":
            return Sniffed("mov", "video")
        if brand.startswith(b"3g"):
            return Sniffed("3gp", "video")
        if brand in (b"M4A ", b"M4B "):
            return Sniffed("m4a", "audio")
        if brand in (b"M4V ", b"M4VH", b"M4VP"):
            return Sniffed("m4v", "video")
        if brand in _MP4_BRANDS:
            return Sniffed("mp4", "video")
    if h.startswith(b"\x1a\x45\xdf\xa3"):
        return Sniffed("webm" if b"webm" in h else "mkv", "video")
    if h.startswith(b"OggS"):
        return Sniffed("opus" if b"OpusHead" in head else "ogg", "audio")
    if h.startswith(b"#!AMR"):
        return Sniffed("amr", "audio")
    if h.startswith(b"fLaC"):
        return Sniffed("flac", "audio")
    if h.startswith(b"ID3") or h[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return Sniffed("mp3", "audio")
    if h.startswith(b"II*\x00") or h.startswith(b"MM\x00*"):
        return Sniffed("tif", "image")
    if (h.startswith(b"BM") and len(h) >= 18
            and int.from_bytes(h[14:18], "little") in (12, 40, 52, 56, 64, 108, 124)):
        return Sniffed("bmp", "image")
    return None
