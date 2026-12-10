"""Phase 0 hardware spike: answer the [VERIFY] items on real phones (plan sections 20, 22).

Run from the repo:   .venv\\Scripts\\python -m openphonebackup.spike.phase0 <command>
Commands:
  env                 PC checks: Windows, Apple service name, adb, ExifTool, WPD, usbmux
  devices             what is connected; compares WPD serial with adb serial      (#1, #2)
  android-adb         ADB walk/pull/hash/timestamps, other users, Telegram data   (#7, #8, #13)
  android-mtp         MTP walk/pull, dates, Telegram data, screen-lock test       (#7, #10)
  ios-afc             AFC walk/pull, edited renders, Photos.sqlite                (#3, #4, #5, #6)
  ios-ptp             PTP fallback walk/pull
  heic                HEIC -> JPG orientation sheet from iPhone samples           (#11)
  dates               ExifTool video/photo dates on pulled samples                (#12)
  contacts-android    Method A / Method B / SIM contacts, writes all formats      (#14-#17, #20)
  contacts-ios        local backup + AddressBook read                             (#18, #19)
  delete-test         TEST PHONE ONLY: Gallery after MTP / ADB deletion            (#9)
  findings            rebuild the results section of docs/phase0-findings.md

Every command saves samples and results under phase0-results/ and updates
docs/phase0-findings.md. Nothing is written to a phone except by delete-test, which only
creates and deletes its own test files after you confirm it is a test phone.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import os
import platform
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

from .. import __version__
from ..resources import app_root, exiftool_exe

RESULTS_DIR = app_root() / "phase0-results"
FINDINGS = app_root() / "docs" / "phase0-findings.md"
RESULTS_JSON = RESULTS_DIR / "results.json"
START = "<!-- SPIKE-RESULTS-START -->"
END = "<!-- SPIKE-RESULTS-END -->"

log = logging.getLogger("spike")


# --- recording ------------------------------------------------------------------------------

def load_results() -> list[dict]:
    if RESULTS_JSON.exists():
        return json.loads(RESULTS_JSON.read_text(encoding="utf-8"))
    return []


def record(item: int | str, title: str, outcome: str, details: object, device: str = "") -> None:
    """outcome: PASS / FAIL / INFO / MANUAL"""
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    results = load_results()
    results.append({"time": datetime.now().isoformat(timespec="seconds"), "item": item, "title": title,
                    "outcome": outcome, "device": device, "details": details})
    RESULTS_JSON.write_text(json.dumps(results, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    print(f"  [{outcome}] #{item} {title}: {_short(details)}")
    rebuild_findings()


def _short(details: object) -> str:
    text = details if isinstance(details, str) else json.dumps(details, ensure_ascii=False, default=str)
    return text if len(text) < 300 else text[:300] + " ..."


def ask(question: str) -> bool:
    while True:
        a = input(f"  ? {question} [y/n] ").strip().lower()
        if a in ("y", "yes"):
            return True
        if a in ("n", "no"):
            return False


def note(question: str) -> str:
    return input(f"  ? {question} ").strip()


def sample_dir(name: str) -> Path:
    d = RESULTS_DIR / "samples" / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def rebuild_findings() -> None:
    if not FINDINGS.exists():
        return
    text = FINDINGS.read_text(encoding="utf-8")
    if START not in text or END not in text:
        return
    lines = ["", "| Time | # | Check | Device | Result | Details |", "|---|---|---|---|---|---|"]
    for r in load_results():
        details = _short(r["details"]).replace("|", "\\|").replace("\n", " ")
        lines.append(f"| {r['time']} | {r['item']} | {r['title']} | {r.get('device', '')} | "
                     f"**{r['outcome']}** | {details} |")
    lines.append("")
    head, rest = text.split(START, 1)
    _, tail = rest.split(END, 1)
    FINDINGS.write_text(head + START + "\n".join(lines) + END + tail, encoding="utf-8")


def step(title: str):
    print(f"\n== {title}")


def guarded(fn):
    def run(args):
        try:
            fn(args)
        except KeyboardInterrupt:
            print("\n  stopped")
        except Exception as e:
            print(f"  ERROR: {type(e).__name__}: {e}")
            record("-", f"{fn.__name__} crashed", "FAIL", traceback.format_exc(limit=6))
    return run


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --- env / devices ----------------------------------------------------------------------------

@guarded
def cmd_env(args) -> None:
    from ..platform import apple_service
    from ..platform.adb_server import AdbServer
    from ..platform.exiftool import ExifTool

    step("PC environment")
    record("env", "Windows / Python", "INFO", {"windows": platform.platform(), "python": sys.version.split()[0],
                                              "openphonebackup": __version__})
    st = apple_service.status()
    name, running = apple_service.find_service()
    apps = note("Is the 'Apple Devices' app or iTunes installed on this PC? (type which, or none)")
    record(2, "Apple Mobile Device Service name", "INFO",
           {"service_name": name, "running": running, "usbmuxd_port_27015": st.usbmuxd, "installed": apps})
    try:
        record("env", "adb", "INFO", AdbServer().version_text())
    except Exception as e:
        record("env", "adb", "FAIL", str(e))
    try:
        with ExifTool(exiftool_exe()) as et:
            record("env", "ExifTool", "INFO", et.version())
    except Exception as e:
        record("env", "ExifTool", "FAIL", str(e))


@guarded
def cmd_devices(args) -> None:
    from ..backends.wpd.client import WpdDevice, WpdManager
    from ..core.devices import DeviceWatcher
    from ..platform import usb_hints
    from ..platform.adb_server import AdbServer

    step("Connected devices")
    srv = AdbServer()
    adb_list = srv.devices()
    print("  adb:", adb_list)
    wpd = []
    for s in WpdManager().summaries():
        try:
            d = WpdDevice(s.pnp_id)
            props = d.device_properties()
            props["storages"] = [(x["description"] or x["name"], x["type"], x["serial"]) for x in d.storages()]
            d.close()
        except Exception as e:
            props = {"error": str(e)}
        wpd.append({"friendly": s.friendly_name, "pnp": s.pnp_id, **props})
        print("  WPD:", s.friendly_name, props)
    try:
        from ..backends.ios_afc import list_udids
        ios = list_udids()
    except Exception as e:
        ios = f"usbmux unavailable: {e}"
    print("  usbmux:", ios)
    print("  USB hints:", usb_hints.phone_usb_devices(max_age=0))
    phones = DeviceWatcher(srv).poll()
    for p in phones:
        print(f"  -> {p.title}: {p.status} via {p.connections}; key={p.key}")
    android_wpd = [w for w in wpd if not str(w.get("manufacturer", "")).lower().startswith("apple")
                   and not str(w.get("protocol", "")).upper().startswith("MSC")]
    if adb_list and android_wpd:
        serials = [w.get("serial") for w in android_wpd]
        match = any(s and s.upper() == a.upper() for a, _ in adb_list for s in serials)
        record(1, "WPD serial == adb serial", "PASS" if match else "FAIL",
               {"adb": [a for a, _ in adb_list], "wpd": serials}, device=android_wpd[0].get("model", ""))
    else:
        print("  (for check #1 connect an Android phone with USB debugging ON and File transfer mode)")
    record("devices", "Device watcher snapshot", "INFO",
           [{"title": p.title, "status": p.status, "connections": p.connections} for p in phones])
    srv.shutdown()


def _pick_phone(platform_name: str):
    from ..core.devices import DeviceWatcher
    from ..platform.adb_server import AdbServer

    srv = AdbServer()
    phones = [p for p in DeviceWatcher(srv).poll() if p.platform == platform_name]
    if not phones:
        raise SystemExit(f"No {platform_name} phone found. Run 'devices' to see what is connected.")
    if len(phones) > 1:
        raise SystemExit("Connect one phone at a time.")
    p = phones[0]
    print(f"  phone: {p.title} status={p.status} connections={p.connections}")
    return p, srv


def _walk_stats(backend, storage, limit_seconds: float | None = None) -> dict:
    t = time.monotonic()
    n = 0
    dirs = set()
    largest = None
    entries = []
    for e in backend.walk(storage, lambda d: d.lower() == "android/obb"):
        n += 1
        dirs.add(e.parent)
        entries.append(e)
        if largest is None or e.size > largest.size:
            largest = e
        if limit_seconds and time.monotonic() - t > limit_seconds:
            break
    return {"files": n, "folders": len(dirs), "seconds": round(time.monotonic() - t, 1), "entries": entries,
            "largest": largest}


def _pull(backend, entry, out_dir: Path) -> tuple[Path, float]:
    out = out_dir / entry.name
    t = time.monotonic()
    with open(out, "wb") as f:
        backend.read(entry, f, lambda n: None, threading.Event())
    return out, time.monotonic() - t


# --- Android ADB ------------------------------------------------------------------------------

@guarded
def cmd_android_adb(args) -> None:
    from ..backends.android_adb import AndroidAdbBackend

    step("Android over ADB")
    phone, srv = _pick_phone("android")
    if "adb" not in phone.usable_backends():
        raise SystemExit("USB debugging is not ready (tap Allow on the phone).")
    be = AndroidAdbBackend(srv.client(), phone.adb_serial)
    info = be.info()
    dev = f"{info.manufacturer} {info.model} {info.os_version}"
    record("adb", "Device info", "INFO", info.__dict__, dev)
    sdk = be.getprop("ro.build.version.sdk")
    storages = be.storages()
    record("adb", "Storages", "INFO", [s.__dict__ for s in storages], dev)
    toybox = be.shell("toybox --version 2>&1; find --version 2>&1 | head -1").decode(errors="replace")
    st = _walk_stats(be, storages[0])
    record(13, "find + stat walk works", "PASS" if st["files"] else "FAIL",
           {"files": st["files"], "folders": st["folders"], "seconds": st["seconds"], "sdk": sdk,
            "toybox": toybox.strip()[:200]}, dev)
    # LIST fallback on DCIM only (compare counts)
    t = time.monotonic()
    root = storages[0].handle
    lst = list(be._walk_list(storages[0], root, "DCIM", lambda d: False))
    find_dcim = [e for e in st["entries"] if e.path.startswith("DCIM/")]
    record(13, "sync LIST fallback works (DCIM)", "PASS" if len(lst) == len(find_dcim) else "FAIL",
           {"list": len(lst), "find": len(find_dcim), "seconds": round(time.monotonic() - t, 1)}, dev)
    # Pull + hashes + timestamps
    sample = next((e for e in find_dcim if 100_000 < e.size < 30_000_000), None) or st["largest"]
    if sample:
        local, secs = _pull(be, sample, sample_dir("android-adb"))
        sha = sha256_of(local)
        remote = be.remote_hash(sample, "sha256") or be.remote_hash(sample, "md5")
        md5 = hashlib.md5(local.read_bytes()).hexdigest()
        ok = remote in (sha, md5)
        record("adb", "Pull one file + phone checksum", "PASS" if ok else "FAIL",
               {"file": sample.path, "size": sample.size, "MB/s": round(sample.size / max(secs, 0.01) / 1e6, 1),
                "local_sha256": sha, "remote": remote, "tools": be._tools()}, dev)
        record("adb", "Timestamps", "INFO", {"phone_mtime_utc": sample.mtime,
                                             "stat": be.shell(f"stat {root}/{sample.path}".encode()).decode(errors='replace')[:400]}, dev)
    # Other users (Secure Folder, Private Space, Dual Messenger)
    users = be.shell("pm list users").decode(errors="replace")
    readable = {}
    for line in users.splitlines():
        if "UserInfo{" in line and "UserInfo{0:" not in line:
            uid = line.split("UserInfo{", 1)[1].split(":", 1)[0]
            out = be.shell(f"ls /storage/emulated/{uid}/DCIM 2>&1 | head -3").decode(errors="replace")
            readable[line.strip()] = out.strip()[:200]
    record(8, "Other Android users readable?", "INFO" if readable else "INFO",
           {"users": users.strip(), "probe": readable or "no other users"}, dev)
    # Telegram under Android/data
    tg = be.shell(f"ls -d {root}/Android/data/org.telegram.messenger*/files/Telegram/* 2>&1 | head -5").decode(errors="replace")
    record(7, "Telegram Android/data readable over ADB", "INFO", {"sdk": sdk, "ls": tg.strip()}, dev)
    srv.shutdown()


# --- Android MTP ------------------------------------------------------------------------------

@guarded
def cmd_android_mtp(args) -> None:
    from ..backends.android_mtp import AndroidMtpBackend
    from ..backends.base import ReadStalled

    step("Android over MTP (File transfer)")
    phone, srv = _pick_phone("android")
    if not phone.wpd_pnp:
        raise SystemExit("Phone is not in File transfer mode.")
    be = AndroidMtpBackend(phone.wpd_pnp, uid_hint=phone.adb_serial)
    info = be.info()
    dev = f"{info.manufacturer} {info.model}"
    print("  USB debugging is", "ON" if phone.adb_serial else "OFF")
    storages = be.storages()
    record("mtp", "Device + storages", "INFO", {"info": info.__dict__, "storages": [s.__dict__ for s in storages],
                                                "bulk_properties": be.dev.bulk_supported(),
                                                "usb_debugging_on": bool(phone.adb_serial)}, dev)
    st = _walk_stats(be, storages[0], limit_seconds=args.walk_seconds)
    record("mtp", "Walk", "INFO", {"files": st["files"], "folders": st["folders"], "seconds": st["seconds"],
                                   "stopped_early": st["seconds"] >= args.walk_seconds}, dev)
    tg = [e.path for e in st["entries"] if "org.telegram" in e.path][:5]
    record(7, "Telegram Android/data visible over MTP", "INFO", {"examples": tg or "none seen"}, dev)
    sample = next((e for e in st["entries"] if e.path.startswith("DCIM/") and 100_000 < e.size < 30_000_000), None)
    if sample:
        local, secs = _pull(be, sample, sample_dir("android-mtp"))
        record("mtp", "Pull one file", "PASS" if local.stat().st_size == sample.size else "FAIL",
               {"file": sample.path, "size": sample.size, "MB/s": round(sample.size / max(secs, 0.01) / 1e6, 1),
                "mtp_date_utc": sample.mtime, "sha256": sha256_of(local)}, dev)
        right = note(f"Open {sample.path} in the phone's Gallery details: what time does it show? "
                     f"(MTP says {sample.mtime.astimezone() if sample.mtime else 'nothing'} local)")
        record("mtp", "MTP date vs Gallery date", "MANUAL", {"mtp_local": sample.mtime.astimezone() if sample.mtime else None,
                                                              "gallery_says": right}, dev)
    if st["largest"] and ask("Run the screen-lock test now? (copies the largest file; lock the phone when asked)"):
        big = st["largest"]
        print(f"  copying {big.path} ({big.size / 1e6:.0f} MB). LOCK THE PHONE SCREEN NOW and wait 30 s.")
        cancel = threading.Event()
        got = {"n": 0, "last": time.monotonic()}

        def prog(n):
            got["n"] += n
            got["last"] = time.monotonic()

        def watchdog():
            while not cancel.wait(1):
                if time.monotonic() - got["last"] > 25:
                    cancel.set()

        threading.Thread(target=watchdog, daemon=True).start()
        outcome = "completed"
        try:
            with open(sample_dir("android-mtp") / "locktest.bin", "wb") as f:
                be.read(big, f, prog, cancel)
        except ReadStalled:
            outcome = "stalled (no data for 25 s)"
        except Exception as e:
            outcome = f"{type(e).__name__}: {e}"
        cancel.set()
        record(10, "MTP with screen locked", "INFO", {"result": outcome, "bytes": got["n"], "size": big.size,
                                                       "usb_debugging_on": bool(phone.adb_serial)}, dev)
    be.close()
    srv.shutdown()


# --- iPhone -----------------------------------------------------------------------------------

@guarded
def cmd_ios_afc(args) -> None:
    from ..backends.ios_afc import IosAfcBackend
    from ..core import ios_library
    from ..core.mediatype import split_ext

    step("iPhone over AFC")
    phone, srv = _pick_phone("ios")
    if not phone.udid:
        raise SystemExit("iPhone not visible over usbmux (Apple Mobile Device Service?).")
    import pymobiledevice3
    t = time.monotonic()
    be = IosAfcBackend(phone.udid, pair_timeout=60)
    info = be.info()
    dev = f"{info.model} {info.os_version}"
    record(3, "AFC works (no developer mode)", "PASS",
           {"pymobiledevice3": getattr(pymobiledevice3, "__version__", "?"), "api": "asyncio (private loop)",
            "connect_seconds": round(time.monotonic() - t, 1), "info": info.__dict__}, dev)
    storage = be.storages()[0]
    st = _walk_stats(be, storage)
    dcim = [e for e in st["entries"] if e.path.startswith("DCIM/")]
    muts = [e.path for e in st["entries"] if e.path.startswith("PhotoData/Mutations/")]
    record("afc", "Walk", "INFO", {"dcim_files": len(dcim), "seconds": st["seconds"],
                                   "dcim_folders": sorted({e.parent for e in dcim})[:20]}, dev)
    record(4, "Edited renders under PhotoData/Mutations", "INFO",
           {"count": len(muts), "examples": muts[:10]}, dev)
    sample = next((e for e in dcim if e.path.upper().endswith(".HEIC")), None) or (dcim[0] if dcim else None)
    if sample:
        local, secs = _pull(be, sample, sample_dir("ios-afc"))
        record("afc", "Pull one file", "PASS" if local.stat().st_size == sample.size else "FAIL",
               {"file": sample.path, "size": sample.size, "MB/s": round(sample.size / max(secs, 0.01) / 1e6, 1),
                "mtime_utc": sample.mtime}, dev)
    for e in [x for x in dcim if split_ext(x.name)[1] == "heic"][: args.samples]:
        _pull(be, e, sample_dir("ios-heic"))
    for e in [x for x in dcim if split_ext(x.name)[1] in ("mov", "mp4")][: args.samples]:
        if e.size < 200_000_000:
            _pull(be, e, sample_dir("ios-video"))
    lib = ios_library.fetch(be)
    if lib is None:
        record(5, "Photos.sqlite readable", "FAIL", "could not read PhotoData/Photos.sqlite", dev)
    else:
        tags = lib["tags"]
        dcim_keys = {(e.parent.upper(), e.name.upper()) for e in dcim}
        lib_keys = set(tags)
        orphans = [k for k in dcim_keys if k not in lib_keys and not k[1].endswith((".AAE", ".MOV"))]
        trashed = [k for k, v in tags.items() if v == "recently_deleted" and k in dcim_keys]
        record(5, "DCIM vs Photos library (recently deleted / orphans)", "INFO",
               {"table": lib["table"], "library_live_assets": lib["asset_count"], "dcim_files": len(dcim),
                "recently_deleted_in_dcim": len(trashed), "dcim_not_in_library": len(orphans),
                "orphan_examples": orphans[:5]}, dev)
        icloud = note("Is iCloud Photos with 'Optimize iPhone Storage' ON for this iPhone? (yes/no/unknown)")
        photos_app = note("How many items does the Photos app show under Library (All)? (number or blank)")
        record(6, "Library asset count usable for the iCloud warning", "MANUAL",
               {"library_live_assets": lib["asset_count"], "dcim_originals": len(dcim),
                "optimize_storage": icloud, "photos_app_count": photos_app}, dev)
    be.close()
    srv.shutdown()


@guarded
def cmd_ios_ptp(args) -> None:
    from ..backends.ios_ptp import IosPtpBackend

    step("iPhone over PTP (fallback)")
    phone, srv = _pick_phone("ios")
    if not phone.wpd_pnp:
        raise SystemExit("iPhone not visible as a Windows portable device.")
    be = IosPtpBackend(phone.wpd_pnp, uid_hint=phone.udid)
    storages = be.storages()
    st = _walk_stats(be, storages[0], limit_seconds=args.walk_seconds)
    record("ptp", "PTP walk", "INFO", {"files": st["files"], "seconds": st["seconds"],
                                       "folders": sorted({e.parent for e in st["entries"]})[:10]}, be.info().model)
    sample = next((e for e in st["entries"] if e.size > 100_000), None)
    if sample:
        try:
            local, secs = _pull(be, sample, sample_dir("ios-ptp"))
            record("ptp", "PTP pull", "PASS", {"file": sample.path, "size": sample.size}, be.info().model)
        except Exception as e:
            record("ptp", "PTP pull", "FAIL", f"{e} (Keep Originals setting?)", be.info().model)
    be.close()
    srv.shutdown()


@guarded
def cmd_heic(args) -> None:
    from ..core.convert import convert_one

    step("HEIC -> JPG orientation")
    src_dir = Path(args.dir) if args.dir else sample_dir("ios-heic")
    heics = sorted(p for p in src_dir.iterdir() if p.suffix.lower() in (".heic", ".heif"))
    if not heics:
        raise SystemExit(f"No HEIC files in {src_dir}. Run ios-afc first or pass --dir.")
    out = sample_dir("heic-check")
    rows = []
    for p in heics:
        dst = out / (p.stem + ".jpg")
        try:
            size = convert_one(str(p), str(dst))
            rows.append(f"<tr><td>{p.name}<br>{size[0]}x{size[1]}</td><td><img src='{dst.name}' height=240></td></tr>")
        except Exception as e:
            rows.append(f"<tr><td>{p.name}</td><td>FAILED: {e}</td></tr>")
    sheet = out / "check.html"
    sheet.write_text("<html><body><h3>Each JPG copy must be upright, as in the iPhone's Photos app."
                     "</h3><table border=1>" + "".join(rows) + "</table></body></html>", encoding="utf-8")
    os.startfile(sheet) if os.name == "nt" else None
    print(f"  opened {sheet}. Compare with the iPhone (portrait, landscape, selfie, edited).")
    ok = ask("Are ALL the JPG copies the right way up?")
    record(11, "HEIC to JPG orientation", "PASS" if ok else "FAIL",
           {"files": [p.name for p in heics], "notes": note("Anything odd? (blank if none)")})


@guarded
def cmd_dates(args) -> None:
    from ..core.dates import from_metadata
    from ..platform.exiftool import ExifTool

    step("ExifTool dates")
    dirs = [Path(args.dir)] if args.dir else [sample_dir("ios-video"), sample_dir("android-adb"), sample_dir("ios-heic")]
    files = [p for d in dirs if d.exists() for p in sorted(d.iterdir()) if p.is_file()]
    if not files:
        raise SystemExit("No samples. Run android-adb / ios-afc first or pass --dir.")
    out = []
    with ExifTool(exiftool_exe()) as et:
        for p, meta in zip(files, et.read_dates(files)):
            kind = "video" if p.suffix.lower() in (".mov", ".mp4", ".3gp", ".m4v") else "image"
            chosen = from_metadata(meta, kind)
            print(f"  {p.name}: {chosen.astimezone() if chosen else None}  raw={ {k: v for k, v in meta.items() if 'Date' in k} }")
            out.append({"file": p.name, "chosen_local": str(chosen.astimezone()) if chosen else None,
                        "raw": {k: v for k, v in meta.items() if "Date" in k}})
    ok = ask("Do the chosen local times match what the phone's Gallery/Photos app shows?")
    record(12, "ExifTool -api QuickTimeUTC local times", "PASS" if ok else "FAIL", out)


# --- contacts ---------------------------------------------------------------------------------

@guarded
def cmd_contacts_android(args) -> None:
    from collections import Counter

    from ..backends.android_adb import AndroidAdbBackend
    from ..contacts.export import finish
    from ..contacts.sources.android_adb import AndroidContactsReader

    step("Android contacts over ADB")
    phone, srv = _pick_phone("android")
    be = AndroidAdbBackend(srv.client(), phone.adb_serial)
    info = be.info()
    dev = f"{info.manufacturer} {info.model} {info.os_version}"
    reader = AndroidContactsReader(be)
    try:
        rows = reader.query("content://com.android.contacts/contacts", ["_id", "lookup"])
        record(14, "adb shell can read contacts", "PASS", {"contacts": len(rows)}, dev)
    except Exception as e:
        record(14, "adb shell can read contacts", "FAIL", str(e), dev)
        return
    for batch in (1, 10, 50, 200):
        import openphonebackup.contacts.sources.android_adb as aa
        aa.VCARD_BATCH = batch
        t = time.monotonic()
        try:
            res = reader.method_a()
            photos = sum(1 for c in res.contacts if c.photo)
            record(15, f"as_multi_vcard batch {batch}", "PASS" if res.contacts else "FAIL",
                   {"cards": len(res.contacts), "with_photo": photos, "seconds": round(time.monotonic() - t, 1),
                    "key_example": rows[0].get("lookup") if rows else None}, dev)
        except Exception as e:
            record(15, f"as_multi_vcard batch {batch}", "FAIL", str(e)[:300], dev)
    t = time.monotonic()
    b = reader.method_b()
    record(16, "Method B + photos", "PASS" if b.contacts else "FAIL",
           {"contacts": len(b.contacts), "with_photo": sum(1 for c in b.contacts if c.photo),
            "seconds": round(time.monotonic() - t, 1)}, dev)
    accounts = Counter(a for c in b.contacts for a in c.accounts)
    record(17, "SIM contacts in the provider", "INFO", {"accounts": dict(accounts)}, dev)
    count = note("How many contacts does the phone's Contacts app show? (number or blank)")
    out = sample_dir("contacts-android")
    summary = finish(b.contacts, out, b.method, f"Phone book - {dev}", b.app_only_ids)
    record("contacts", "Exported (method B) for import tests", "MANUAL",
           {"exported": summary["count"], "app_says": count, "folder": str(out),
            "todo": "#20: import contacts_google.csv into Google, contacts_outlook.csv into Outlook"}, dev)
    srv.shutdown()


@guarded
def cmd_contacts_ios(args) -> None:
    from ..contacts.sources.ios_backup import IosContactsBackup, backup_will_encrypt, estimate

    step("iPhone contacts via local backup")
    phone, srv = _pick_phone("ios")
    est = estimate(phone.udid)
    enc = backup_will_encrypt(phone.udid)
    print(f"  used storage {est['used_bytes'] / 1e9:.1f} GB, encrypted backups: {enc}")
    password = None
    if enc:
        import getpass
        password = getpass.getpass("  Backup password (not stored): ") or None
    print("  >>> Type the passcode on the iPhone when it asks. <<<")
    last = {"pct": 0.0}

    def prog(p):
        if p - last["pct"] >= 5:
            last["pct"] = p
            print(f"  backup {p:.0f}%")

    t = time.monotonic()
    out = sample_dir("contacts-ios")
    try:
        res = IosContactsBackup(phone.udid, out, password, progress=prog).run()
        record(18, "iPhone local backup (filtered)", "PASS",
               {"seconds": round(time.monotonic() - t), "encrypted": enc, "contacts": len(res.contacts),
                "used_storage_gb": round(est["used_bytes"] / 1e9, 1)}, phone.title)
    except Exception as e:
        record(18, "iPhone local backup (filtered)", "FAIL", f"{type(e).__name__}: {e}", phone.title)
        return
    prompted = ask("Did the iPhone ask for its passcode?")
    record(18, "Passcode prompt on backup", "MANUAL", {"asked": prompted}, phone.title)
    from ..contacts.export import finish
    summary = finish(res.contacts, out / "Contacts", res.method, "Phone book - iPhone")
    count = note("How many contacts does the iPhone's Contacts app show? (number or blank)")
    record(19, "AddressBook read", "PASS" if res.contacts else "FAIL",
           {"exported": summary["count"], "app_says": count, "accounts": summary["accounts"]}, phone.title)
    srv.shutdown()


# --- deletion (test phones only) -------------------------------------------------------------------

@guarded
def cmd_delete_test(args) -> None:
    """Pushes 3 generated JPGs into DCIM/OpenPhoneBackupTest and deletes them three ways."""
    from PIL import Image

    from ..backends.android_adb import AndroidAdbBackend, shell_quote
    from ..backends.wpd.client import WpdDevice

    step("Gallery after deletion (TEST PHONE ONLY)")
    print("  This creates 3 small test pictures on the phone and deletes ONLY those.")
    if not ask("Is this a TEST phone (not a customer's)?"):
        return
    phone, srv = _pick_phone("android")
    if "adb" not in phone.usable_backends():
        raise SystemExit("Needs USB debugging ON (to create the test files).")
    be = AndroidAdbBackend(srv.client(), phone.adb_serial)
    dev = be.info().model
    folder = "/storage/emulated/0/DCIM/OpenPhoneBackupTest"
    names = ["mp_test_mtp.jpg", "mp_test_scanfile.jpg", "mp_test_broadcast.jpg"]
    be.shell(f"mkdir -p {folder}")
    for i, n in enumerate(names):
        buf = io.BytesIO()
        Image.new("RGB", (400, 300), [(200, 0, 0), (0, 160, 0), (0, 0, 200)][i]).save(buf, "JPEG")
        local = RESULTS_DIR / n
        local.write_bytes(buf.getvalue())
        srv.client().device(phone.adb_serial).sync.push(str(local), f"{folder}/{n}")
        be.shell(f"content call --uri content://media --method scan_file --arg {shell_quote(folder + '/' + n)}")
    print("  Open the Gallery app and look for the album 'OpenPhoneBackupTest' (3 coloured pictures).")
    if not ask("Do you see the 3 test pictures in the Gallery?"):
        record(9, "Test pictures visible before deletion", "FAIL", "not visible", dev)
        return
    # 1. MTP delete
    if phone.wpd_pnp:
        try:
            d = WpdDevice(phone.wpd_pnp, write=True)
            st = d.storages()[0]["object_id"]
            oid = st
            for part in ["DCIM", "OpenPhoneBackupTest", names[0]]:
                kids = d.infos(d.children(oid))
                oid = next(k.object_id for k in kids if k.name.lower() == part.lower())
            d.delete_objects([oid])
            d.close()
            gone = ask("RED picture (MTP delete): has it disappeared from the Gallery?")
            record(9, "Gallery after MTP delete", "PASS" if gone else "FAIL", {"gallery_updated": gone}, dev)
        except Exception as e:
            record(9, "Gallery after MTP delete", "FAIL", str(e), dev)
    else:
        print("  (File transfer mode is off: skipping the MTP delete test)")
    # 2. rm + content call scan_file
    p2 = f"{folder}/{names[1]}"
    be.shell(f"rm {shell_quote(p2)}; content call --uri content://media --method scan_file --arg {shell_quote(p2)}")
    gone = ask("GREEN picture (rm + scan_file): has it disappeared from the Gallery?")
    record(9, "Gallery after ADB rm + content call scan_file", "PASS" if gone else "FAIL", {"gallery_updated": gone}, dev)
    # 3. rm + am broadcast
    p3 = f"{folder}/{names[2]}"
    be.shell(f"rm {shell_quote(p3)}; am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d {shell_quote('file://' + p3)}")
    gone = ask("BLUE picture (rm + am broadcast): has it disappeared from the Gallery?")
    record(9, "Gallery after ADB rm + am broadcast", "PASS" if gone else "FAIL", {"gallery_updated": gone}, dev)
    be.shell(f"rmdir {folder} 2>/dev/null")
    srv.shutdown()


def cmd_findings(args) -> None:
    rebuild_findings()
    print(f"updated {FINDINGS}")


COMMANDS = {
    "env": cmd_env, "devices": cmd_devices, "android-adb": cmd_android_adb, "android-mtp": cmd_android_mtp,
    "ios-afc": cmd_ios_afc, "ios-ptp": cmd_ios_ptp, "heic": cmd_heic, "dates": cmd_dates,
    "contacts-android": cmd_contacts_android, "contacts-ios": cmd_contacts_ios,
    "delete-test": cmd_delete_test, "findings": cmd_findings,
}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="openphonebackup-spike", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=sorted(COMMANDS))
    ap.add_argument("--dir", help="folder with sample files (heic, dates)")
    ap.add_argument("--samples", type=int, default=6, help="how many HEIC/video samples to pull (ios-afc)")
    ap.add_argument("--walk-seconds", type=float, default=300, help="stop slow MTP/PTP walks after this")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    COMMANDS[args.command](args)


if __name__ == "__main__":
    main()
