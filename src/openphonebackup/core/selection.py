"""Scan tree and selection (plan sections 7.4 and 15 "Scan and select").

Included files are grouped Category > subfolders. Files excluded by the rules are listed
under "Skipped by default" > reason > folder, greyed out, and can be ticked to include.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .. import messages
from .store import JobStore

SKIPPED_ROOT = "Skipped by default"
NEVER_COPIED = ("empty",)          # zero-byte files are never copied


@dataclass
class TreeNode:
    name: str
    path: str                      # category_dir prefix ("WhatsApp/Images")
    reason: str | None = None      # exclusion reason for nodes under SKIPPED_ROOT
    files: int = 0
    bytes: int = 0
    selected_files: int = 0
    selected_bytes: int = 0
    children: dict[str, "TreeNode"] = field(default_factory=dict)

    @property
    def check_state(self) -> str:
        if self.selected_files == 0:
            return "off"
        if self.selected_files == self.files:
            return "on"
        return "partial"

    def sorted_children(self) -> list["TreeNode"]:
        return list(self.children.values())


def media_types(photos: bool, videos: bool, audio: bool) -> list[str]:
    types = ["unknown"]
    if photos:
        types += ["image", "sidecar"]
    if videos:
        types.append("video")
    if audio:
        types.append("audio")
    return types


def _marks(items: list) -> str:
    return ", ".join("?" * len(items))


def build_tree(store: JobStore, types: list[str]) -> list[TreeNode]:
    """Top-level nodes: categories in transfer-priority order, then the skipped branch."""
    rows = store.query(
        f"SELECT category_dir, excluded_reason, MIN(priority) AS pr, COUNT(*) AS n, SUM(size) AS b, "
        f"SUM(selected) AS sn, SUM(CASE WHEN selected = 1 THEN size ELSE 0 END) AS sb "
        f"FROM file WHERE media_type IN ({_marks(types)}) "
        f"GROUP BY category_dir, excluded_reason ORDER BY pr, category_dir", types)
    roots: dict[str, TreeNode] = {}
    skipped = TreeNode(SKIPPED_ROOT, "", reason="*")
    for r in rows:
        reason = r["excluded_reason"]
        parts = r["category_dir"].split("/")
        if reason is None:
            parent_map, prefix, node = roots, "", None
        else:
            reason_node = skipped.children.setdefault(
                reason, TreeNode(messages.EXCLUSION_REASONS.get(reason, reason), "", reason=reason))
            parent_map, prefix, node = reason_node.children, "", None
            _add(reason_node, r)
            _add(skipped, r)
        for part in parts:
            prefix = f"{prefix}/{part}" if prefix else part
            node = parent_map.setdefault(part, TreeNode(part, prefix, reason=reason))
            _add(node, r)
            parent_map = node.children
    out = list(roots.values())
    if skipped.files:
        out.append(skipped)
    return out


def _add(node: TreeNode, r) -> None:
    node.files += r["n"]
    node.bytes += r["b"] or 0
    node.selected_files += r["sn"] or 0
    node.selected_bytes += r["sb"] or 0


def set_selected(store: JobStore, path: str, reason: str | None, selected: bool) -> None:
    """Tick/untick a tree node. reason=None: included files under path; reason="*": the
    whole skipped branch; otherwise that reason (optionally limited to path)."""
    value = 1 if selected else 0
    where, params = [], []
    if reason is None:
        where.append("excluded_reason IS NULL")
    elif reason != "*":
        where.append("excluded_reason = ?")
        params.append(reason)
    else:
        where.append("excluded_reason IS NOT NULL")
    if path:
        where.append("(category_dir = ? OR substr(category_dir, 1, ?) = ?)")
        params += [path, len(path) + 1, path + "/"]
    where.append(f"(excluded_reason IS NULL OR excluded_reason NOT IN ({_marks(list(NEVER_COPIED))}))")
    params += list(NEVER_COPIED)
    store.execute(f"UPDATE file SET selected = ? WHERE {' AND '.join(where)}", [value, *params])
    store.commit()


def reason_state(store: JobStore, reason: str) -> bool | None:
    """True if all files with this exclusion reason are ticked, None if there are none."""
    row = store.query_one("SELECT COUNT(*), SUM(selected) FROM file WHERE excluded_reason = ?", (reason,))
    if not row or not row[0]:
        return None
    return row[1] == row[0]


def set_reason(store: JobStore, reason: str, selected: bool) -> None:
    set_selected(store, "", reason, selected)


def apply_selection(store: JobStore, types: list[str]) -> None:
    """Turn ticks + Photos/Videos/Audio filters into pending/excluded statuses. Files
    already copied, verified, skipped or failed are left alone. Live Photo videos, AAE
    files and edited renders follow their photo."""
    store.execute(
        f"UPDATE file SET status = CASE WHEN selected = 1 AND media_type IN ({_marks(types)}) "
        f"AND IFNULL(excluded_reason, '') NOT IN ({_marks(list(NEVER_COPIED))}) "
        f"THEN 'pending' ELSE 'excluded' END WHERE status IN ('pending', 'excluded')",
        [*types, *NEVER_COPIED])
    store.execute(
        "UPDATE file SET status = 'pending' WHERE status = 'excluded' AND group_id IS NOT NULL "
        "AND group_id != id AND size > 0 AND group_id IN "
        "(SELECT id FROM file WHERE status IN ('pending', 'copying', 'copied', 'verified'))")
    store.execute(
        "UPDATE file SET status = 'excluded' WHERE status = 'pending' AND group_id IS NOT NULL "
        "AND group_id != id AND group_id IN (SELECT id FROM file WHERE status = 'excluded')")
    store.commit()


def selection_totals(store: JobStore, types: list[str], heic_exts: list[str]) -> dict[str, int]:
    """Selected files/bytes as apply_selection() would make them, before applying."""
    row = store.query_one(
        f"SELECT COUNT(*) AS n, SUM(size) AS b, "
        f"SUM(CASE WHEN ext IN ({_marks(heic_exts)}) THEN size ELSE 0 END) AS heic, "
        f"SUM(CASE WHEN size >= 4294967296 THEN 1 ELSE 0 END) AS big "
        f"FROM file WHERE selected = 1 AND media_type IN ({_marks(types)}) "
        f"AND status IN ('pending', 'excluded') "
        f"AND IFNULL(excluded_reason, '') NOT IN ({_marks(list(NEVER_COPIED))})",
        [*heic_exts, *types, *NEVER_COPIED])
    return {"files": row["n"] or 0, "bytes": row["b"] or 0, "heic_bytes": row["heic"] or 0,
            "big_files": row["big"] or 0}
