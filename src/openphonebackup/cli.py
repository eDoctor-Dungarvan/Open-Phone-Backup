"""OpenPhoneBackup command line (Phase 1). The UI uses the same core.

  openphonebackup-cli devices
  openphonebackup-cli backup --out D:\\Backups [--ticket 1234] [--customer "John Murphy"]
                       [--backend auto|adb|mtp|afc|ptp] [--layout source|month] [--rename]
                       [--strict] [--audio] [--no-jpg] [--no-contacts] [--yes]
                       [--fake PHONE_FOLDER [--fake-ios]]
  openphonebackup-cli resume <job folder>
  openphonebackup-cli contacts --out D:\\Backups      (contacts only)
  openphonebackup-cli report <job folder>
"""

from __future__ import annotations

import argparse
import logging
import multiprocessing
import sys
import time
from pathlib import Path

from . import logs, messages
from .backends.base import BackendCaps, DeviceGone
from .core.devices import DeviceWatcher, PhoneState, open_backend
from .core.diskspace import human
from .core.job import Job, JobOptions, global_index
from .core.rules import load_rules
from .core.runner import BackupRunner, RunControl, RunnerEvents
from .core.store import UNFINISHED_JOB_STATES
from .platform.adb_server import AdbServer
from .platform.exiftool import ExifTool
from .resources import exiftool_exe

log = logging.getLogger("openphonebackup.cli")


def say(text: str) -> None:
    print(messages.plain(text), flush=True)


class CliEvents(RunnerEvents):
    def __init__(self) -> None:
        self._last = 0.0

    def stage(self, name: str) -> None:
        labels = {"contacts": "Exporting contacts...", "copying": "Copying photos and videos...",
                  "jpg": "Making JPG copies of HEIC photos...", "report": "Writing the report...", "done": "Done."}
        say("\n" + labels.get(name, name))

    def progress(self, p) -> None:
        now = time.monotonic()
        if now - self._last < 1.0:
            return
        self._last = now
        pct = 100 * (p.done_bytes + p.current_done) / p.total_bytes if p.total_bytes else 100
        eta = f"{int(p.eta_seconds // 60)}m{int(p.eta_seconds % 60):02d}s" if p.eta_seconds else "--"
        line = (f"\r{pct:5.1f}%  {p.done_files:,}/{p.total_files:,} files  {p.speed_bps / 1e6:5.1f} MB/s  "
                f"ETA {eta}  copied {p.copied:,} verified {p.verified:,} dup {p.duplicates:,} failed {p.failed:,}  "
                f"{p.current_name[:30]:<30}")
        print(line, end="", flush=True)

    def issue(self, text: str) -> None:
        say(f"\n  ! {text}")

    def paused(self, reason: str, message: str) -> None:
        say(f"\n\n*** PAUSED: {message}\n    (waiting; press Ctrl+C to stop - the job can be resumed later)")

    def resumed(self) -> None:
        say("*** Continuing.")

    def contacts_done(self, summary: dict) -> None:
        if summary.get("ok"):
            say(f"  Contacts: {summary['count']} exported ({summary['method']}).")
        else:
            say(f"  Contacts: not exported. {summary.get('reason', '')}")

    def passcode_needed(self) -> None:
        say("  " + messages.CONTACTS_IPHONE_PASSCODE)


# --- phones ------------------------------------------------------------------------------------

def pick_phone(watcher: DeviceWatcher, wait: bool = True) -> PhoneState:
    shown = None
    while True:
        phones = watcher.poll()
        if len(phones) == 1 and phones[0].usable_backends():
            p = phones[0]
            if p.status != "ready":
                say(f"  {p.title}: {p.message}")
            return p
        text = (messages.TWO_PHONES if len(phones) > 1 else
                phones[0].message if phones else messages.NO_PHONE)
        if text != shown:
            say(text)
            for h in (phones[0].hints if phones else []):
                say("  " + h)
            shown = text
        if not wait:
            raise SystemExit(1)
        time.sleep(2)


def make_opener(watcher: DeviceWatcher, adb: AdbServer, uid: str, platform: str, kind: str):
    def opener():
        phones = [p for p in watcher.poll() if p.platform == platform]
        match = [p for p in phones if uid in (p.uid, p.key, p.adb_serial, p.udid, p.wpd_serial)]
        if not match and len(phones) == 1 and not phones[0].uid:
            match = phones
        if not match:
            raise DeviceGone("phone not connected")
        p = match[0]
        usable = p.usable_backends()
        if not usable:
            raise DeviceGone(p.message)
        k = kind if kind in usable else usable[0]
        if k != kind:
            say(f"  Continuing over {k.upper()} instead of {kind.upper()}.")
        return open_backend(p, k, adb)
    return opener


def fake_opener(folder: Path, ios: bool):
    from .backends.fake import FakePhone

    caps = BackendCaps(can_delete=False, can_remote_hash=not ios, accurate_mtime=True, sees_raw_filesystem=not ios)
    phone = FakePhone(storages={"afc" if ios else "internal": folder}, platform="ios" if ios else "android",
                      uid=f"FAKE-{folder.name}", model="Folder", manufacturer="Test", caps=caps)
    return phone.open


def contacts_fn(job: Job, platform: str, udid: str | None, title: str):
    from .contacts.export import export_android_adb, export_ios, export_vcf_pickup

    def run(backend):
        if platform == "ios":
            if not udid:
                return {"ok": False, "reason": "Contacts need the iPhone's AFC connection."}
            password = None
            from .contacts.sources.ios_backup import backup_will_encrypt
            if backup_will_encrypt(udid):
                import getpass
                password = getpass.getpass("  iPhone backup password (not stored, blank to skip): ") or None
                if not password:
                    return {"ok": False, "reason": messages.plain(messages.CONTACTS_ENCRYPTED_NO_PASSWORD)}
            say("  " + messages.CONTACTS_IPHONE_PASSCODE)
            return export_ios(udid, job.folder, title, password)
        if backend.kind == "adb":
            return export_android_adb(backend, job.folder, title)
        return export_vcf_pickup(backend, job.folder, title)
    return run


# --- commands -----------------------------------------------------------------------------------

def options_from(args) -> JobOptions:
    return JobOptions(layout=args.layout, rename_to_date=args.rename, jpg_copies=not args.no_jpg,
                      verify="strict" if args.strict else "standard", mtp_reread=args.strict,
                      audio=args.audio, contacts=not args.no_contacts)


def cmd_devices(args) -> None:
    adb = AdbServer()
    try:
        for p in DeviceWatcher(adb).poll() or []:
            say(f"{p.title}: {p.status} ({', '.join(p.connections) or '-'}) uid={p.uid}")
            say(f"   {p.message}")
            for h in p.hints:
                say(f"   {h}")
    finally:
        adb.shutdown()


def run_job(job: Job, opener, args, platform: str, udid: str | None) -> int:
    opts = job.options()
    title = f"Phone book - {job.meta.get('customer') or job.meta.get('model') or ''}".strip(" -")
    cfn = contacts_fn(job, platform, udid, title) if opts.contacts else None
    control = RunControl()
    et = None
    try:
        et = ExifTool(exiftool_exe())
        et.start()
    except Exception as e:
        log.warning("ExifTool unavailable: %s", e)
        say("  NOTE: " + messages.CHECK_EXIFTOOL_FAIL)
        et = None
    try:
        runner = BackupRunner(job, opener, CliEvents(), control, exiftool=et, contacts=cfn,
                              contacts_first=True)
        status = runner.run()
    except KeyboardInterrupt:
        control.cancel.set()
        say("\nStopped. Resume later with: openphonebackup-cli resume " + str(job.folder))
        return 2
    finally:
        if et is not None:
            et.close()
    s = job.progress_summary()
    say(f"\nStatus: {status}. Verified {s.get('verified', 0):,}, duplicates {s.get('skipped_duplicate', 0):,}, "
        f"failed {s.get('failed', 0):,}, vanished {s.get('vanished', 0):,}.")
    say(f"Backup folder: {job.folder}")
    say(f"Report: {job.folder / '_backup-info' / 'report.html'}")
    return 0 if status == "complete" else 1


def cmd_backup(args) -> int:
    rules = load_rules(args.rules)
    adb = AdbServer()
    index = global_index()
    try:
        if args.fake:
            opener = fake_opener(Path(args.fake), args.fake_ios)
            be = opener()
            platform, udid, kind = be.info().platform, None, "fake"
        else:
            watcher = DeviceWatcher(adb)
            say("Looking for a phone...")
            phone = pick_phone(watcher)
            usable = phone.usable_backends()
            kind = args.backend if args.backend != "auto" else usable[0]
            if kind not in usable:
                say(f"{kind} is not available for this phone (available: {', '.join(usable)}).")
                return 1
            be = open_backend(phone, kind, adb)
            platform, udid = phone.platform, phone.udid
            opener = make_opener(watcher, adb, be.info().uid, platform, kind)
            if kind == "mtp":
                say(messages.MTP_SCREEN_TIMEOUT_TIP)
            if kind == "ptp":
                say(messages.PTP_KEEP_ORIGINALS)
        info = be.info()
        say(f"Phone: {info.manufacturer} {info.model} ({info.os_version}), connection {be.kind.upper()}")
        if info.battery_pct is not None and info.battery_pct < 15:
            say(messages.LOW_BATTERY)
        job = Job.create(args.out, info, be.kind, rules, ticket=args.ticket or "", customer=args.customer or "",
                         index=index)
        say(f"Job folder: {job.folder}\nScanning...")
        last = [0.0]

        def scan_progress(p):
            if time.monotonic() - last[0] > 1:
                last[0] = time.monotonic()
                print(f"\r  {p.folders:,} folders, {p.files:,} files, {p.media:,} media, {p.elapsed:.0f}s",
                      end="", flush=True)

        res = job.scan(be, scan_progress)
        be.close()
        say(f"\r  {res.files:,} files scanned, {res.media:,} media files.            ")
        opts = options_from(args)
        for node in job.tree(opts):
            say(f"  {node.name:<34} {node.selected_files:>7,} of {node.files:>7,} files  {human(node.selected_bytes):>10}")
        for n in job.store.notices():
            say("  NOTE: " + n["message"])
        space = job.space_check(opts)
        say(f"Selected: {job.totals(opts)['files']:,} files. Needs {human(space.needed)}, free {human(space.free)}.")
        if space.fat32:
            say(messages.FAT32_WARNING)
        if not space.ok:
            say(messages.NOT_ENOUGH_SPACE.format(need=human(space.needed), free=human(space.free)))
            return 1
        if not args.yes and input("Start the backup? [y/n] ").strip().lower() not in ("y", "yes"):
            return 1
        job.start(opts)
        return run_job(job, opener, args, platform, udid)
    finally:
        adb.shutdown()


def cmd_resume(args) -> int:
    rules = load_rules(args.rules)
    adb = AdbServer()
    try:
        job = Job.open(args.job, rules, global_index())
        meta = job.meta
        say(f"Resuming {job.folder.name} ({meta.get('manufacturer')} {meta.get('model')}).")
        if args.fake:
            opener = fake_opener(Path(args.fake), args.fake_ios)
        else:
            opener = make_opener(DeviceWatcher(adb), adb, meta["device_uid"], meta["platform"], meta["backend"])
        need_scan = getattr(args, "rescan", False) or meta["status"] not in UNFINISHED_JOB_STATES
        if meta["status"] not in UNFINISHED_JOB_STATES:
            say("This job is finished. Rescanning for new files...")
        if need_scan:
            be = None
            while be is None:
                try:
                    be = opener()
                except Exception:
                    say(messages.DISCONNECTED)
                    time.sleep(2)
            job.scan(be)
            be.close()
            job.start(job.options())
        udid = meta["device_uid"] if meta["platform"] == "ios" else None
        return run_job(job, opener, args, meta["platform"], udid)
    finally:
        adb.shutdown()


def cmd_contacts(args) -> int:
    rules = load_rules(args.rules)
    adb = AdbServer()
    try:
        phone = pick_phone(DeviceWatcher(adb))
        kind = phone.usable_backends()[0]
        be = open_backend(phone, kind, adb)
        info = be.info()
        job = Job.create(args.out, info, kind, rules, ticket=args.ticket or "", customer=args.customer or "",
                         index=global_index())
        title = f"Phone book - {args.customer or info.model}"
        summary = contacts_fn(job, phone.platform, phone.udid, title)(be)
        job.store.set_meta("contacts", summary)
        be.close()
        CliEvents().contacts_done(summary)
        from .core.report import write_all
        job.mark_complete()
        write_all(job.store, job.folder, contacts=summary)
        say(f"Folder: {job.folder / 'Contacts'}")
        return 0 if summary.get("ok") else 1
    finally:
        adb.shutdown()


def cmd_report(args) -> int:
    from .core.report import write_all

    job = Job.open(args.job, load_rules(args.rules))
    path = write_all(job.store, job.folder, contacts=job.store.get_meta("contacts"))
    say(str(path))
    return 0


def main(argv: list[str] | None = None) -> int:
    multiprocessing.freeze_support()
    ap = argparse.ArgumentParser(prog="openphonebackup-cli", description="OpenPhoneBackup phone backup (command line)")
    ap.add_argument("--rules", help="rules file (default: rules/default_rules.toml)")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("devices")
    for name in ("backup", "contacts"):
        b = sub.add_parser(name)
        b.add_argument("--out", required=True, help="output root folder")
        b.add_argument("--ticket")
        b.add_argument("--customer")
        if name == "backup":
            b.add_argument("--backend", default="auto", choices=["auto", "adb", "mtp", "afc", "ptp"])
            b.add_argument("--layout", default="source", choices=["source", "month"])
            b.add_argument("--rename", action="store_true", help="rename to date taken")
            b.add_argument("--strict", action="store_true", help="strict verification")
            b.add_argument("--audio", action="store_true", help="include audio")
            b.add_argument("--no-jpg", action="store_true", help="no JPG copies of HEIC")
            b.add_argument("--no-contacts", action="store_true")
            b.add_argument("--yes", action="store_true", help="don't ask before starting")
            b.add_argument("--fake", help="use a folder as the phone (testing)")
            b.add_argument("--fake-ios", action="store_true")
    r = sub.add_parser("resume")
    r.add_argument("job")
    r.add_argument("--rescan", action="store_true", help="rescan phone for new files before continuing")
    r.add_argument("--fake")
    r.add_argument("--fake-ios", action="store_true")
    rep = sub.add_parser("report")
    rep.add_argument("job")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    logs.setup(logging.DEBUG if args.verbose else logging.INFO)
    return {"devices": lambda a: cmd_devices(a) or 0, "backup": cmd_backup, "resume": cmd_resume,
            "contacts": cmd_contacts, "report": cmd_report}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
