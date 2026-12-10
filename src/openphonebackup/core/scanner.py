"""Scan a phone into the job database (plan section 7.1).

Entries are streamed into SQLite in batches; nothing large is kept in memory. After the
walk, post-passes handle things that need the whole picture: content sniffing,
.nomedia folders, raw+xmp pairs and iPhone Live Photo / AAE / edited-render groups.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Callable

from .. import messages
from ..backends.base import BackendError, DeviceBackend, RemoteEntry, Storage
from . import ios_library
from .classifier import Classifier
from .mediatype import SNIFF_BYTES, sniff, split_ext
from .rules import Rules
from .store import JobStore

log = logging.getLogger(__name__)

INSERT_BATCH = 500
IOS_MUTATIONS = "PhotoData/Mutations/"
NOT_IN_LIBRARY_DIR = "_Not in Photos library"

_IOS_AAE = re.compile(r"^(?P<prefix>[A-Z]+_)O(?P<num>\d+)$", re.IGNORECASE)    # IMG_O1234
_IOS_EDITED = re.compile(r"^(?P<prefix>[A-Z]+_)E(?P<num>\d+)$", re.IGNORECASE)  # IMG_E1234


class ScanCancelled(Exception):
    pass


@dataclass
class ScanProgress:
    folders: int = 0
    files: int = 0
    media: int = 0
    elapsed: float = 0.0
    current: str = ""


@dataclass
class ScanResult:
    files: int = 0
    media: int = 0
    non_media: int = 0
    non_media_bytes: int = 0
    storages: list[Storage] = field(default_factory=list)


class Scanner:
    def __init__(self, backend: DeviceBackend, store: JobStore, rules: Rules, platform: str,
                 progress: Callable[[ScanProgress], None] | None = None,
                 cancel: threading.Event | None = None):
        self.backend = backend
        self.store = store
        self.rules = rules
        self.platform = platform
        self.classifier = Classifier(rules, platform)
        self.progress_cb = progress or (lambda p: None)
        self.cancel = cancel or threading.Event()
        self.scan_gen = int(store.get_meta("scan_gen", 0)) + 1

    # --- main ---------------------------------------------------------------------------

    def run(self) -> ScanResult:
        started = time.monotonic()
        prog = ScanProgress()
        result = ScanResult()
        seen_dirs: set[tuple[str, str]] = set()
        last_emit = 0.0
        prune_set = {p.lower() for p in self.rules.prune} if self.platform == "android" else set()

        def prune(folder: str) -> bool:
            return folder.lower() in prune_set

        storages = self.backend.storages()
        result.storages = storages
        for st in storages:
            self.store.add_storage(st.id, st.label, st.total_bytes, st.free_bytes)

        if self.platform == "android":
            self.store.clear_nomedia()
        accurate_mtime = bool(self.backend.caps.accurate_mtime)
        batch: list[dict] = []
        for st in storages:
            for entry in self.backend.walk(st, prune):
                if self.cancel.is_set():
                    raise ScanCancelled()
                prog.files += 1
                key = (st.id, entry.parent)
                if key not in seen_dirs:
                    seen_dirs.add(key)
                    prog.folders += 1
                now = time.monotonic()
                if now - last_emit > 0.25:
                    last_emit = now
                    prog.elapsed = now - started
                    prog.current = entry.parent
                    self.progress_cb(replace(prog))
                row = self._row(entry)
                if not row:
                    continue
                prog.media += 1
                batch.append(row)
                if len(batch) >= INSERT_BATCH:
                    self.store.upsert_files(batch, accurate_mtime=accurate_mtime)
                    batch.clear()
        self.store.upsert_files(batch, accurate_mtime=accurate_mtime)
        self.store.commit()

        result.files = prog.files
        result.non_media = prog.files - prog.media
        self._post_sniff()
        if self.platform == "android":
            self._post_nomedia()
        self._post_xmp()
        if self.platform == "ios":
            self._post_ios_groups()
            self._post_ios_library()
        self._post_notices()

        result.media = int(self.store.scalar(
            "SELECT COUNT(*) FROM file WHERE media_type != 'unknown' AND scan_gen = ?",
            (self.scan_gen,)) or 0)
        self.store.set_meta("scan_gen", self.scan_gen)
        self.store.set_meta("scan_stats", {
            "files": result.files, "non_media": result.non_media,
            "folders": prog.folders, "seconds": round(time.monotonic() - started, 1),
        })
        self.store.commit()
        prog.elapsed = time.monotonic() - started
        prog.media = result.media
        self.progress_cb(replace(prog))
        return result

    def _row(self, entry: RemoteEntry) -> dict | bool:
        """A DB row, or False for a file that isn't recorded (non-media, .nomedia)."""
        name = entry.name
        if name.lower() == ".nomedia":
            self.store.add_nomedia(entry.storage_id, entry.parent)
            return False
        path = entry.path
        role = None
        if self.platform == "ios" and path.startswith(IOS_MUTATIONS):
            # Only the final edited render is wanted from the Photos edit history.
            if not name.lower().startswith("fullsizerender."):
                return False
            role = "render"
        c = self.classifier.classify(path, entry.size)
        if c is None:
            return False
        cat = c.category
        if role == "render":
            cat = self.classifier.category("DCIM")
        return {
            "storage": entry.storage_id,
            "remote_path": path,
            "remote_dir": entry.parent,
            "size": entry.size,
            "remote_mtime": entry.mtime.timestamp() if entry.mtime else None,
            "handle": _handle_text(entry.handle),
            "hidden_flag": int(entry.hidden_flag),
            "media_type": c.media_type,
            "ext": c.ext,
            "sniffed_ext": None,
            "category": cat.key,
            "cat_group": cat.group,
            "priority": self.rules.group_priority(cat.group),
            "category_dir": cat.dest_dir,
            "excluded_reason": c.excluded,
            "selected": 0 if c.excluded else 1,
            "group_id": None,
            "role": role,
            "ios_tag": None,
            "original_name": name,
            "scan_gen": self.scan_gen,
        }

    # --- post-passes --------------------------------------------------------------------

    def _post_sniff(self) -> None:
        rows = self.store.query(
            "SELECT id, storage, remote_path, size, handle, remote_mtime FROM file "
            "WHERE media_type = 'unknown' AND scan_gen = ? AND size > 0", (self.scan_gen,))
        for r in rows:
            if self.cancel.is_set():
                raise ScanCancelled()
            entry = RemoteEntry(r["storage"], r["remote_path"], r["size"], None, r["handle"])
            try:
                head = self.backend.read_head(entry, SNIFF_BYTES)
            except BackendError as e:
                log.info("sniff failed for %s: %s", r["remote_path"], e)
                continue
            found = sniff(head)
            if not found:
                continue
            excluded = self.classifier.reclassify_sniffed(r["remote_path"], r["size"], found.media_type)
            self.store.update_file(r["id"], media_type=found.media_type, sniffed_ext=found.ext,
                                   excluded_reason=excluded, selected=0 if excluded else 1,
                                   note=f"type found from content: .{found.ext}")
        self.store.commit()

    def _post_nomedia(self) -> None:
        dirs = self.store.query("SELECT storage, dir FROM nomedia_dir")
        if not dirs:
            return
        by_storage: dict[str, set[str]] = {}
        for d in dirs:
            by_storage.setdefault(d["storage"], set()).add(d["dir"])
        rows = self.store.query(
            "SELECT id, storage, remote_dir FROM file WHERE excluded_reason IS NULL")
        allowed_cache: dict[str, bool] = {}
        for r in rows:
            nm_dirs = by_storage.get(r["storage"])
            if not nm_dirs:
                continue
            rdir = r["remote_dir"]
            # Check exact dir and every ancestor folder against nomedia_dir in O(depth).
            hit = rdir in nm_dirs
            if not hit and rdir:
                cur = rdir
                while "/" in cur:
                    cur = cur.rsplit("/", 1)[0]
                    if cur in nm_dirs:
                        hit = True
                        break
            if not hit:
                continue
            allowed = allowed_cache.get(rdir)
            if allowed is None:
                allowed = self.classifier.nomedia_allowed(rdir)
                allowed_cache[rdir] = allowed
            if not allowed:
                self.store.update_file(r["id"], excluded_reason="nomedia", selected=0)
        self.store.commit()

    def _post_xmp(self) -> None:
        """xmp sidecars are kept only next to a raw file with the same name."""
        rows = self.store.query("SELECT id, storage, remote_dir, original_name FROM file "
                                "WHERE media_type = 'sidecar' AND ext = 'xmp' AND scan_gen = ?",
                                (self.scan_gen,))
        for r in rows:
            stem, _ = split_ext(r["original_name"])
            raw = None
            for cand in self.store.query(
                    "SELECT id, original_name, ext FROM file WHERE storage = ? AND remote_dir = ? "
                    "AND media_type = 'image'", (r["storage"], r["remote_dir"])):
                if self.classifier.is_raw(cand["ext"]) and split_ext(cand["original_name"])[0].lower() == stem.lower():
                    raw = cand["id"]
                    break
            if raw:
                self.store.update_file(raw, group_id=raw, role="leader")
                self.store.update_file(r["id"], group_id=raw, role="xmp")
            else:
                self.store.update_file(r["id"], excluded_reason="unknown", selected=0,
                                       note="xmp sidecar without a raw photo")
        self.store.commit()

    def _post_ios_groups(self) -> None:
        """Live Photo pairs, AAE sidecars, IMG_E edited copies and Mutations renders."""
        rows = self.store.query(
            "SELECT id, remote_dir, remote_path, original_name, media_type, ext, role FROM file "
            "WHERE scan_gen = ? ORDER BY id", (self.scan_gen,))
        groups: dict[tuple[str, str], dict[str, list]] = {}
        renders = []
        for r in rows:
            if r["role"] == "render":
                renders.append(r)
                continue
            stem, _ = split_ext(r["original_name"])
            kind = r["media_type"]
            m_aae, m_ed = _IOS_AAE.match(stem), _IOS_EDITED.match(stem)
            if kind == "sidecar" and m_aae:
                base, part = m_aae.group("prefix") + m_aae.group("num"), "aae"
            elif m_ed:
                base, part = m_ed.group("prefix") + m_ed.group("num"), "edited_copy"
            else:
                base = stem
                part = {"image": "image", "video": "video", "sidecar": "aae"}.get(kind, "other")
            g = groups.setdefault((r["remote_dir"], base.upper()), {})
            g.setdefault(part, []).append(r)

        def leader_of(g: dict[str, list]):
            for part in ("image", "video"):
                if g.get(part):
                    return g[part][0]
            return None

        for g in groups.values():
            lead = leader_of(g)
            members = [(r, part) for part, rs in g.items() for r in rs if lead is None or r["id"] != lead["id"]]
            if lead is None or not members:
                continue
            self.store.update_file(lead["id"], group_id=lead["id"], role="leader")
            for r, part in members:
                role = {"video": "live_video", "image": "edited_copy"}.get(part, part)
                self.store.update_file(r["id"], group_id=lead["id"], role=role)

        for r in renders:
            # PhotoData/Mutations/DCIM/100APPLE/IMG_1234/Adjustments/FullSizeRender.heic
            parts = r["remote_path"][len(IOS_MUTATIONS):].split("/")
            if len(parts) < 4:
                continue
            orig_dir, base = "/".join(parts[:-3]), parts[-3]
            g = groups.get((orig_dir, base.upper()))
            lead = leader_of(g) if g else None
            if lead:
                self.store.update_file(r["id"], group_id=lead["id"], role="render")
                self.store.update_file(lead["id"], group_id=lead["id"], role="leader")
        self.store.commit()

    def _post_ios_library(self) -> None:
        """Tag files using the iPhone's Photos library (optional, never fails the scan)."""
        if self.backend.kind == "ptp":    # PTP can't see PhotoData
            self.store.add_notice("icloud", messages.ICLOUD_REMINDER)
            return
        try:
            info = ios_library.fetch(self.backend)
        except Exception as e:  # schema changes between iOS versions: never fail the job
            log.warning("Photos library could not be read: %s", e)
            info = None
        if not info:
            self.store.add_notice("icloud", messages.ICLOUD_REMINDER)
            return
        tags: dict[tuple[str, str], str] = info.get("tags", {})
        # Only standalone files and group leaders are library assets. Live Photo videos,
        # AAE files and edited renders belong to their photo's asset.
        rows = self.store.query(
            "SELECT id, remote_dir, original_name FROM file WHERE scan_gen = ? "
            "AND remote_dir LIKE 'DCIM/%' AND media_type IN ('image', 'video') "
            "AND (role IS NULL OR role = 'leader')", (self.scan_gen,))
        originals = len(rows)
        for r in rows if tags else []:
            tag = tags.get((r["remote_dir"].upper(), r["original_name"].upper()), "not_in_library")
            fields: dict[str, str] = {"ios_tag": tag}
            if tag in ("recently_deleted", "not_in_library"):
                fields["category_dir"] = NOT_IN_LIBRARY_DIR
            self.store.update_file(r["id"], **fields)
        # Group members follow their leader's tag and folder.
        if tags:
            self.store.execute(
                "UPDATE file SET "
                "category_dir = (SELECT l.category_dir FROM file l WHERE l.id = file.group_id), "
                "ios_tag = (SELECT l.ios_tag FROM file l WHERE l.id = file.group_id) "
                "WHERE group_id IS NOT NULL AND group_id != id")
        assets = info.get("asset_count")
        if tags:
            originals = int(self.store.scalar(
                "SELECT COUNT(*) FROM file WHERE scan_gen = ? AND ios_tag IN ('normal', 'hidden') "
                "AND (role IS NULL OR role = 'leader')", (self.scan_gen,)) or 0)
        if isinstance(assets, int) and assets > 0:
            only_cloud = assets - originals
            if only_cloud > max(20, assets * 0.05):
                self.store.add_notice("icloud", messages.ICLOUD_ONLY.format(n=only_cloud))
        self.store.commit()

    def _post_notices(self) -> None:
        notices = getattr(self.backend, "scan_notices", None)
        if notices is None:
            return
        try:
            for kind, text in notices():
                self.store.add_notice(kind, text)
        except BackendError as e:
            log.info("scan notices unavailable: %s", e)
        self.store.commit()


def _handle_text(handle: object) -> str | None:
    return None if handle is None else str(handle)
