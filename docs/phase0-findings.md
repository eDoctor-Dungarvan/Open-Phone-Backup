# Phase 0 findings (hardware spike)

**Status: waiting for real-phone runs.** OpenPhoneBackup was developed on a PC with no phone
attached and no Apple software installed. Every item below marked *open* still needs
checking on real phones. Until then the phone backends count as **unverified**.

## How to run the spike

On the shop PC (Windows 10/11, 64-bit), from the OpenPhoneBackup folder:

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.lock
.venv\Scripts\python -m pip install -e . --no-deps
.venv\Scripts\python -m openphonebackup.spike.phase0 env
```

Then connect **one phone at a time** and run the commands below. Each command prints its
results, saves samples under `phase0-results\` and fills in the results table at the end
of this file. Some steps ask a yes/no question about what you see on the phone.

| Phone | Commands, in order |
|---|---|
| Android, USB debugging **on** and File transfer mode | `devices`, `android-adb`, `android-mtp`, `contacts-android`, `dates` |
| Android, USB debugging **off**, File transfer mode | `devices`, `android-mtp` |
| **Test** Android phone only | `delete-test` (creates 3 test pictures and deletes only those) |
| iPhone (install Apple Devices or iTunes first) | `devices`, `ios-afc`, `heic`, `dates`, `contacts-ios`, `ios-ptp` |

Per section 19, try at least: Samsung (recent One UI), Pixel, Xiaomi/Redmi, an old
Android 8–10 phone, a phone with an SD card, a recent iPhone on current iOS, an older
iPhone (iOS 15–16), and an iPhone with iCloud "Optimize Storage" on and with edited photos.

## The [VERIFY] checklist (plan section 22)

| # | Question | Command | Status |
|---|---|---|---|
| 1 | WPD serial equals the adb serial for the same Android phone | `devices` | open |
| 2 | Exact Windows service name: Apple Devices app vs iTunes | `env` (on two PCs) | open |
| 3 | pymobiledevice3 AFC works on Windows without developer mode; sync/async API | `ios-afc` | API answered (see D1); hardware open |
| 4 | Edited-render path `PhotoData/Mutations/...` and naming on current iOS | `ios-afc` | open |
| 5 | Raw DCIM holds Recently Deleted / orphaned files; Photos.sqlite can tag them | `ios-afc` | open |
| 6 | Photos.sqlite asset count usable for the iCloud Optimize warning | `ios-afc` | open |
| 7 | Telegram under `Android/data/org.telegram.messenger*/` readable over MTP and ADB (Android 13+) | `android-adb`, `android-mtp` | open |
| 8 | Secure Folder / Private Space / Dual Messenger readable or not | `android-adb` | open |
| 9 | Gallery updates after MTP delete; after `rm` + `content call scan_file`; after `am broadcast` | `delete-test` | open |
| 10 | MTP when the screen locks mid-transfer, and with USB debugging on at the same time | `android-mtp` | open |
| 11 | HEIC → JPG orientation (portrait, landscape, selfie, edited) | `ios-afc` then `heic` | synthetic test passes (see D7); real photos open |
| 12 | ExifTool `-api QuickTimeUTC` gives correct local times for iPhone and Android videos | `dates` | open |
| 13 | toybox `find ... -exec stat -c` on the oldest Android; sync LIST fallback | `android-adb` | open |
| 14 | adb shell can read contacts with `content query` (Android 10–16) | `contacts-android` | open |
| 15 | `content read` of `as_multi_vcard`: key format, batch size, photos | `contacts-android` | open |
| 16 | Contact photos readable with `content read` (Method B) | `contacts-android` | open |
| 17 | SIM contacts appear in the contacts provider (Samsung, Pixel) | `contacts-android` | open |
| 18 | iPhone local backup on Windows: passcode prompt, password decrypt, discarding Camera Roll | `contacts-ios` | partly answered from library code (see D9) |
| 19 | AddressBook.sqlitedb location in Manifest.db, table names, ABMultiValue property numbers | `contacts-ios` | open |
| 20 | Google/Outlook CSV headers match current import; Outlook reads a UTF-8 BOM CSV | manual import of `contacts-android` output | open |

Extra things to note while testing:
- MTP file dates vs the Gallery's dates (the spike asks). See D5.
- SD card storage ids over MTP vs ADB (`sd:XXXX-XXXX`). A job started over ADB can only
  continue over MTP if both give the same id.
- iPhone PTP folder names vs AFC folder names (`100APPLE` vs `202610__`).
- Whether repeated pairing attempts while the Trust prompt is open cause problems.

## What development already showed (deviations and decisions)

These came up while building against the real libraries (and one real WPD device). If a
phone result contradicts any of them, follow the phone.

- **D1 pymobiledevice3 11.49 is asyncio-only.** The AFC backend runs a private event loop
  in its own thread and submits every call to it, so any worker thread can use it
  (plan 4.4). The library is GPL-3.0-or-later (see README).
- **D2 adbutils starts its own adb.** When nothing listens on port 5037, adbutils
  silently runs the adb.exe bundled *inside adbutils*. OpenPhoneBackup now checks for a server
  with a raw socket, starts `vendor\platform-tools\adb.exe` itself, sets
  `ADBUTILS_ADB_PATH` to it, reuses any server already running, and stops the server on
  exit only if it started it.
- **D3 ADB file transfer uses OpenPhoneBackup's own sync code.** adbutils' sync reads have no
  socket timeout (a stalled phone would hang forever), decode names strictly, and use
  32-bit sizes. The ADB backend runs RECV/LIST itself on adbutils transports, with a
  20-second socket timeout and surrogateescape names. Walking uses the plan's
  `find ... -exec stat` command (prune pattern `*/Android/obb`, because a trailing `/` on
  the root is needed to follow the `/storage/emulated/0` symlink).
- **D4 WPD through comtypes, tested on a real WPD device** (a Windows storage volume,
  not a phone): enumeration, device and storage properties, children, per-object
  properties, stream reads with hashing, and a full backup job (strict re-read verify,
  resume in a new session) all work. Findings:
  - The typelib lacks `IPortableDevicePropertiesBulk`; it is declared by hand (callback
    in MTA). The storage volume driver doesn't support bulk; phones may. Per-object reads
    are the fallback.
  - `IEnumPortableDeviceObjectIDs::Next` and `IPortableDeviceManager::GetDevices` have
    unusable generated signatures; they are called through the raw vtable.
  - comtypes 1.4.17 already fixes `ISequentialStream.RemoteRead`.
  - The frozen exe must ship pre-generated `comtypes.gen` modules (build step).
- **D5 WPD VT_DATE dates.** On the tested driver, VT_DATE is local time computed with
  the PC's *current* UTC offset (a May file read in October was one hour off with a
  DST-aware conversion). OpenPhoneBackup decodes it the same way. MTP phone dates are the
  lowest-priority date source anyway; check them against the Gallery.
- **D6 Handles after reconnect.** MTP object ids are only trusted inside the session
  that produced them. Stored handles carry a session token and are re-resolved from the
  path after a reconnect, so an old id can never point at a different file.
- **D7 HEIC orientation.** pillow-heif 1.8.1 (libheif 1.23.6) applies the HEIF
  rotation to the pixels and resets EXIF Orientation to 1 (the original value is kept
  in `info["original_orientation"]`). Writing its EXIF unchanged applies the rotation
  exactly once. This passes with synthetic files; real iPhone photos are still open (#11).
- **D8 vobject and vCard 2.1.** vobject decodes text with 3.0 rules and keeps only the
  part before the first unescaped comma, so Android 2.1 exports (Method A) would lose
  text after commas in notes and addresses. OpenPhoneBackup escapes commas in 2.1 cards
  before parsing. Tested, including quoted-printable soft line breaks.
- **D9 iPhone contacts backup.** pymobiledevice3's `backup(filter_callback=...)` keeps
  only matching files: Camera Roll payloads are drained but not stored, so disk use stays
  small, but transfer time does not shrink (time is open for #18). Encrypted backups are
  read with pyiosbackup (bundled with pymobiledevice3) using the customer's password.
  The code only starts backups; a unit test checks there are no restore, erase or
  password calls.
- **D10 Staging instead of `<dest>.part`.** The destination name depends on the date
  taken (month layout, rename option), which ExifTool can only read from the copied
  file. Files stream to `_backup-info\incoming\<id>_part.<ext>` and are moved into place
  with `os.replace` (same volume). Leftovers are deleted on resume.
- **D11 Disconnects don't use up a file's attempts.** Only read errors, stalls and
  failed checks count towards the 4 attempts per file. A file that kept hitting cable
  pulls would otherwise end up `failed`.
- **D12 Backends don't delete yet.** `delete()` raises in every backend until Phase 4.
  Only the spike's `delete-test` deletes, and only its own test files on a phone you
  confirm is a test phone.
- **D13 Python 3.13.** All pinned dependencies install cleanly on 3.13
  (`requirements.lock`).

## Results

Filled in automatically by the spike. Don't edit between the markers.

<!-- SPIKE-RESULTS-START -->
| Time | # | Check | Device | Result | Details |
|---|---|---|---|---|---|
<!-- SPIKE-RESULTS-END -->

## Owner decisions after the spike

- [ ] Phase 4 cleanup: which deletion methods are allowed (from #9)
- [ ] Contacts on Android: Method A, Method B, or both (from #14–#16)
- [ ] iPhone contacts: acceptable time for the local backup (from #18)
- [ ] Anything in "D" above that should change
