"""manifest.csv, errors.csv and report.html in <job>/_backup-info (plan section 17)."""

from __future__ import annotations

import csv
import html
import os
import socket
from datetime import datetime
from pathlib import Path

from .. import APP_NAME, CREATOR_NAME, WEBSITE_URL, __version__, messages
from .diskspace import human
from .store import JobStore

MANIFEST_COLUMNS = ["dest_path", "source_path", "storage", "size", "sha256", "date_taken",
                    "date_source", "status", "original_name", "notes"]
ERROR_COLUMNS = ["source_path", "storage", "size", "status", "reason", "dest_path"]


def _open_csv(path: Path):
    return open(path, "w", newline="", encoding="utf-8-sig")   # BOM: Excel shows Ł, Ó correctly


def _notes(r) -> str:
    parts = []
    if r["excluded_reason"]:
        parts.append(f"skipped: {messages.EXCLUSION_REASONS.get(r['excluded_reason'], r['excluded_reason'])}")
    if r["duplicate_of"]:
        parts.append(f"duplicate of file #{r['duplicate_of']}")
    if r["note"]:
        parts.append(r["note"])
    if r["error"] and r["status"] in ("failed", "vanished"):
        parts.append(r["error"])
    if r["ios_tag"] and r["ios_tag"] != "normal":
        parts.append(f"iPhone library: {r['ios_tag'].replace('_', ' ')}")
    if r["verify_level"]:
        parts.append(f"checked: {r['verify_level']}")
    return "; ".join(parts)


def write_manifest(store: JobStore, out: Path) -> int:
    rows = store.query("SELECT * FROM file ORDER BY storage, remote_path")
    with _open_csv(out) as f:
        w = csv.writer(f)
        w.writerow(MANIFEST_COLUMNS)
        for r in rows:
            w.writerow([r["dest_relpath"] or "", r["remote_path"], r["storage"], r["size"],
                        r["sha256"] or "", r["date_taken"] or "", r["date_source"] or "",
                        r["status"], r["original_name"], _notes(r)])
    return len(rows)


def write_errors(store: JobStore, out: Path) -> int:
    rows = store.query(
        "SELECT * FROM file WHERE status IN ('failed', 'vanished') "
        "OR excluded_reason = 'unknown' OR note LIKE '%renamed from%' OR note LIKE '%found from content%' "
        "ORDER BY status, remote_path")
    conv = store.query("SELECT f.remote_path, f.storage, f.size, c.error, c.dest_relpath FROM conversion c "
                       "JOIN file f ON f.id = c.file_id WHERE c.status = 'failed'")
    with _open_csv(out) as f:
        w = csv.writer(f)
        w.writerow(ERROR_COLUMNS)
        for r in rows:
            if r["status"] in ("failed", "vanished"):
                reason = r["note"] if r["error"] == "fat32" else (r["error"] or r["status"])
                if r["status"] == "vanished":
                    reason = "no longer on the phone"
            elif r["excluded_reason"] == "unknown":
                reason = "unknown file type (not copied)"
            else:
                reason = r["note"] or ""
            w.writerow([r["remote_path"], r["storage"], r["size"], r["status"], reason, r["dest_relpath"] or ""])
        for r in conv:
            w.writerow([r["remote_path"], r["storage"], r["size"], "jpg_copy_failed", r["error"] or "", r["dest_relpath"]])
    return len(rows) + len(conv)


def _category_totals(store: JobStore) -> list[tuple[str, int, int]]:
    rows = store.query("SELECT dest_relpath, size FROM file WHERE status IN ('verified', 'copied')")
    totals: dict[str, list[int]] = {}
    for r in rows:
        rel = r["dest_relpath"] or ""
        if not rel:
            continue
        parts = rel.split("/")
        key = "/".join(parts[:2]) if parts[0] in ("WhatsApp", "WhatsApp Business", "Pictures", "Videos") and len(parts) > 2 else parts[0]
        t = totals.setdefault(key, [0, 0])
        t[0] += 1
        t[1] += r["size"]
    return sorted(((k, v[0], v[1]) for k, v in totals.items()), key=lambda x: -x[2])


def write_report(store: JobStore, job_folder: Path, out: Path, contacts: dict | None = None,
                 cleanup: dict | None = None, shop_name: str = "") -> None:
    job = store.job()
    counts = store.count_by_status()
    sizes = store.bytes_by_status()
    notices = store.notices()
    empty = store.scalar("SELECT COUNT(*) FROM file WHERE excluded_reason = 'empty'") or 0
    fat32 = store.scalar("SELECT COUNT(*) FROM file WHERE error = 'fat32'") or 0
    failed = store.query("SELECT remote_path, error, status FROM file WHERE status IN ('failed', 'vanished') "
                         "AND IFNULL(error, '') != 'fat32' ORDER BY remote_path LIMIT 50")
    conv = {r[0]: r[1] for r in store.query("SELECT status, COUNT(*) FROM conversion GROUP BY status")}
    copied = counts.get("verified", 0) + counts.get("copied", 0)
    e = html.escape
    pc = os.environ.get("COMPUTERNAME") or socket.gethostname()
    created = (job.get("created") or "")[:16].replace("T", " ")
    backend_names = {"adb": "USB debugging (ADB)", "mtp": "File transfer (MTP)", "afc": "iPhone (AFC)",
                     "ptp": "iPhone limited mode (PTP)", "fake": "Test device"}

    def row(label: str, value: str) -> str:
        return f"<tr><th>{e(label)}</th><td>{value}</td></tr>"

    cats = "".join(f"<tr><td>{e(k)}</td><td class=n>{n:,}</td><td class=n>{human(b)}</td></tr>"
                   for k, n, b in _category_totals(store))
    warnings = [messages.plain(n["message"]) for n in notices]
    if fat32:
        warnings.append(f"{fat32} file(s) of 4 GB or more were skipped: the backup drive is FAT32.")
    if counts.get("failed", 0) - fat32 > 0:
        warnings.append(f"{counts.get('failed', 0) - fat32} file(s) could not be read from the phone (see errors.csv).")
    if counts.get("vanished", 0):
        warnings.append(f"{counts['vanished']} file(s) disappeared from the phone during the backup.")
    if conv.get("failed"):
        warnings.append(f"{conv['failed']} JPG copies could not be made (the HEIC originals are fine).")
    if job.get("status") != "complete":
        warnings.append("This backup is not finished yet.")
    warn_html = "".join(f"<li>{e(w)}</li>" for w in warnings) or "<li>None</li>"
    fail_html = "".join(f"<li>{e(r['remote_path'])}: {e(r['error'] or r['status'])}</li>" for r in failed)

    contacts_html = ""
    if contacts:
        if contacts.get("ok"):
            accounts = ", ".join(f"{e(k)} ({v})" for k, v in (contacts.get("accounts") or {}).items())
            contacts_html = (
                "<h2>Contacts</h2><table>"
                + row("Contacts exported", f"{contacts.get('count', 0):,}")
                + row("Source accounts", accounts or "-")
                + row("Method", e(contacts.get("method", "")))
                + row("Duplicates removed", str(contacts.get("duplicates", 0)))
                + row("Empty or app-made entries skipped", str(contacts.get("skipped", 0)))
                + row("Files written", e(", ".join(contacts.get("formats", []))))
                + "</table>")
        else:
            contacts_html = f"<h2>Contacts</h2><p>Not exported: {e(contacts.get('reason', ''))}</p>"

    cleanup_html = ""
    if cleanup:
        cleanup_html = ("<h2>Phone cleanup</h2><table>"
                        + row("Files deleted from the phone", f"{cleanup.get('count', 0):,}")
                        + row("Size", human(cleanup.get("bytes", 0)))
                        + row("Customer agreed", e(cleanup.get("agreed_at", "")))
                        + "</table>")

    heading = f"{shop_name.strip()} phone backup report" if shop_name.strip() else "Phone backup report"
    doc = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Backup report - {e(job.get('customer') or job.get('model') or '')}</title>
<style>
 body {{ font-family: Segoe UI, Arial, sans-serif; font-size: 12px; color: #111; margin: 24px; }}
 h1 {{ font-size: 20px; margin: 0 0 4px; }} h2 {{ font-size: 14px; margin: 18px 0 6px; border-bottom: 1px solid #999; }}
 table {{ border-collapse: collapse; width: 100%; }} th, td {{ text-align: left; padding: 2px 6px; vertical-align: top; }}
 th {{ width: 34%; font-weight: 600; }} td.n {{ text-align: right; }} .muted {{ color: #555; }}
 ul {{ margin: 4px 0; padding-left: 18px; }}
 @media print {{ body {{ margin: 10mm; }} }}
</style></head><body>
<h1>{e(heading)}</h1>
<div class=muted>{e(APP_NAME)} {e(__version__)} &middot; {e(created)} &middot; PC {e(pc)}</div>
<h2>Job</h2><table>
{row("Ticket", e(job.get("ticket") or "-"))}
{row("Customer", e(job.get("customer") or "-"))}
{row("Backup folder", e(str(job_folder)))}
{row("Status", e(job.get("status") or ""))}
</table>
<h2>Phone</h2><table>
{row("Model", e(" ".join(x for x in (job.get("manufacturer"), job.get("model")) if x)))}
{row("Name", e(job.get("device_name") or ""))}
{row("System", e(job.get("os_version") or ""))}
{row("Connection", e(backend_names.get(job.get("backend") or "", job.get("backend") or "")))}
</table>
<h2>Copied</h2><table>
<tr><th>Folder</th><th class=n>Files</th><th class=n>Size</th></tr>{cats}
<tr><th>Total copied and checked</th><th class=n>{copied:,}</th><th class=n>{human(sizes.get('verified', 0) + sizes.get('copied', 0))}</th></tr>
</table>
<table>
{row("Duplicates skipped (same content)", f"{counts.get('skipped_duplicate', 0):,}")}
{row("Could not read / disappeared", f"{counts.get('failed', 0) + counts.get('vanished', 0):,}")}
{row("Empty files on the phone (not copied)", f"{empty:,}")}
{row("JPG copies of HEIC photos", f"{conv.get('done', 0):,}")}
</table>
<h2>Warnings</h2><ul>{warn_html}</ul>
{f"<h2>Problems</h2><ul>{fail_html}</ul>" if fail_html else ""}
{contacts_html}
{cleanup_html}
<h2>Opening the photos</h2><p>{e(messages.plain(messages.HEIC_HELP))}</p>
<h2>Privacy</h2><p>{e(messages.PRIVACY_REMINDER)}</p>
<p class=muted>Generated {datetime.now():%Y-%m-%d %H:%M} with {e(APP_NAME)} {e(__version__)} (free &amp; open-source tool by {e(CREATOR_NAME)} &mdash; <a href="{e(WEBSITE_URL)}">{e(WEBSITE_URL.replace('https://', ''))}</a>). Full file list: manifest.csv. Problems: errors.csv.</p>
</body></html>"""
    out.write_text(doc, encoding="utf-8")


def write_all(store: JobStore, job_folder: Path, contacts: dict | None = None,
              cleanup: dict | None = None, shop_name: str = "") -> Path:
    info = Path(job_folder) / "_backup-info"
    info.mkdir(parents=True, exist_ok=True)
    store.commit()
    write_manifest(store, info / "manifest.csv")
    write_errors(store, info / "errors.csv")
    report = info / "report.html"
    write_report(store, Path(job_folder), report, contacts, cleanup, shop_name=shop_name)
    return report
