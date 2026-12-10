<p align="center">
  <img src="resources/icon.png" alt="OpenPhoneBackup icon" width="96" height="96">
</p>

<h1 align="center">OpenPhoneBackup</h1>

<p align="center">
  <b>Free, safe, offline Windows tool to back up photos, videos, and contacts from Android phones and iPhones.</b><br>
  Made with care by <a href="https://www.e-doctor.ie">e-Doctor</a> &middot; 100% Free for Personal &amp; Repair-Shop Use (GPL-3.0)
</p>

---

## Why OpenPhoneBackup?

Copying photos off a phone with Windows Explorer is slow, messy, and fragile. Folders are scattered everywhere, original dates disappear, iPhone `.HEIC` photos won't open on older PCs, and one loose cable forces you to start all over again.

**OpenPhoneBackup fixes all of that:**

- **Organized automatically:** Sorts your files into clean folders (`Camera`, `Screenshots`, `WhatsApp`, `Telegram`, `Downloads`, etc.) while keeping the original dates taken.
- **Every single file verified:** Checks every copied photo and video on your PC so nothing is half-copied or corrupted.
- **Survives bumped cables:** If the USB cable comes loose, the screen locks, or the backup drive fills up, it pauses safely and continues right where it left off.
- **Skips exact duplicates:** Saves space by copying identical files once.
- **iPhone HEIC to JPG copies:** Keeps your original `.HEIC` files untouched and creates ready-to-view `.jpg` copies in a separate `JPG copies` folder.
- **Contacts in every format at once:** Exports contacts as `contacts.vcf` (Android/iPhone/Google), `contacts_old-phones.vcf` (classic phones & car kits), Google & Outlook CSVs, Excel (`.xlsx`), a printable A-Z PDF phone book, and JSON, with full support for international characters (Polish, Irish, German, French, Spanish, and more).
- **100% read-only & offline:** Never deletes, renames, or installs anything on your phone, and your personal data never leaves your PC.

> **Early Release Notice (`v0.1.0`):** OpenPhoneBackup is currently in early beta (`v0.1.0`). It is strictly read-only on phones (it never deletes or modifies files on your device), and we welcome real-world feedback and bug reports on GitHub!

---

## How to Download & Use (Windows 10 / 11, 64-bit)

1. Go to the **[Releases page](https://github.com/eDoctor-Dungarvan/Open-Phone-Backup/releases)** on GitHub and download `OpenPhoneBackup-0.1.0.zip`.
2. Right-click the `.zip` file → **Extract All...** to a folder (for example, `C:\OpenPhoneBackup`).
3. Open the extracted folder and double-click **`OpenPhoneBackup.exe`**.

### Seeing "Windows protected your PC" on first run?

Because OpenPhoneBackup is a brand-new, free open-source app without an expensive corporate code-signing certificate yet, Windows SmartScreen will show a blue warning pop-up the first time you open it.

To run it safely:
1. Click **More info**.
2. Click **Run anyway**.

*(You can also check the `SHA256SUMS.txt` file on the Releases page, inspect all the source code right here on GitHub, or run it directly from Python source below.)*

### Seeing a Windows Firewall pop-up for `adb.exe`?

OpenPhoneBackup disables wireless ADB scanning automatically so Windows Firewall shouldn't normally pop up. If your firewall ever asks about `adb.exe` anyway, **you can safely click Cancel or Deny**. OpenPhoneBackup only communicates over your USB cable, so USB backups work completely fine either way.

---

## Step-by-Step: Backing Up a Phone

### 1. Plug in your phone
- **Android phones:** Works right away with **no extra drivers**! Unlock your phone, swipe down from the top, tap the USB notification, and choose **File transfer**.
  - *Want faster backups and automatic contacts export?* Click **Setup & Drivers** at the top of OpenPhoneBackup to download Google's official Android Tools (ADB) in one click, and turn on **USB debugging** (see the [easy guide below](#android-contacts-and-usb-debugging-guide)).
- **iPhones:** Install the free **Apple Devices** app from the Microsoft Store, or if the Microsoft Store doesn't work on your PC, download the official standalone **[iTunes 64-bit installer from Apple](https://www.apple.com/itunes/download/win64)** (both buttons are built right into **Setup & Drivers**; either one installs Apple's USB driver and you don't need to sign in to iTunes). Then plug in your iPhone, unlock it, and tap **Trust**.

### 2. Choose where to save & click **Scan phone**
- Pick your backup folder (an external USB drive or a folder on your PC).
- *(Repair shops: tick **"Add repair shop / job details"** or turn on **Workshop mode** in Settings to record Ticket numbers, Customer names, and put your own Shop Name on printable backup reports!)*
- Click **Scan phone** (or **Contacts only** if you only need the phone book).

### 3. Pick what to copy
- Browse the folders found on the phone and tick/untick anything you want to include or skip.
- Filter by **Photos**, **Videos**, and **Audio** with one click.

### 4. Review simple options & start
- Choose **By source** (`Camera/`, `WhatsApp/...`) or **By source, then month** (`Camera/2026-10/...`).
- Keep **JPG copies of iPhone HEIC photos** ticked if you want standard `.jpg` copies alongside your originals.
- Tick **Export contacts** if you want the full contacts folder too (see [how contacts work on Android and iPhone](#android-contacts-and-usb-debugging-guide)).
- Click **Start backup**. OpenPhoneBackup keeps your PC awake and notifies you with a sound when everything is finished and verified.

### 5. Done!
- Click **Open backup folder** to see all your organized photos & videos, **Open contacts folder** for your phone book, or **Open report** for a clean printable summary.

---

## Android Contacts and USB Debugging Guide

- **iPhones:** Contacts export automatically. Just install Apple Devices (or iTunes), tap **Trust** on your iPhone, and enter your iPhone passcode when prompted. No extra settings needed.
- **Android phones:** Standard **File transfer** mode copies all your photos and videos right away, but Android does not let Windows read the contacts database directly over File transfer. You have **two easy choices**:

### Option A: Export contacts on the phone (no technical settings needed)
If you prefer not to turn on Developer options, just save a contacts file (`.vcf`) on your phone once and OpenPhoneBackup will pick it up automatically and create all your contact formats (VCF, old-phone VCF, Google/Outlook CSV, Excel, printable PDF, and JSON).

Open the **Contacts** app on your Android phone:
- **Samsung Galaxy:** Tap the **3 lines (Menu)** at the top left -> **Manage contacts** -> **Export contacts** -> choose **Internal storage** -> tap **Export**.
- **Google Contacts (Pixel, Motorola, Nokia, Sony, Xiaomi, most Androids):** Tap **Organize** (or **Fix & manage**) at the bottom -> **Export to file** -> pick your account(s) -> tap **Save**.
- **Other Android phones:** Open **Contacts** -> tap the **3 dots** or **Settings** icon -> **Import/Export** -> **Export to `.vcf` file** (save it to **Downloads**, **Documents**, or your main internal storage).

OpenPhoneBackup automatically checks your phone's main storage, `Downloads`, and `Documents` for the newest `.vcf` file. If you already ran the backup before exporting the file, just click **Look for contacts file** on the Done screen.

### Option B: Turn on Developer options and USB debugging (automatic contacts + faster backups)
Turning on USB debugging is completely safe, lets OpenPhoneBackup export Android contacts automatically, and makes photo and video transfers noticeably faster. You can switch it right back off when you're done.

1. In OpenPhoneBackup, click **Setup & Drivers** at the top and click **Download Android Tools (ADB)**.
2. On your Android phone, open **Settings** and find your phone brand below:
   - **Samsung Galaxy:** Tap **About phone** -> **Software information** -> tap **Build number** 7 times.
   - **Google Pixel / Motorola / Nokia / most Androids:** Tap **About phone** -> scroll to the bottom -> tap **Build number** 7 times.
   - **Xiaomi / Redmi / POCO:** Tap **About phone** -> tap **OS version** (HyperOS) or **MIUI version** 7 times.
   - **OnePlus / OPPO / Realme:** Tap **About device** -> **Version** -> tap **Version number** (or **Build number**) 7 times.
3. Enter your phone's unlock PIN or pattern if asked. You will see a short message saying *"You are now a developer!"*.
4. Go back to the main **Settings** screen and open **Developer options** (usually at the very bottom of Settings, or inside **System** or **Additional settings**).
5. Scroll down, switch **USB debugging** ON, and tap **OK**.
6. Plug your phone into your PC. When a pop-up asks **"Allow USB debugging?"**, tap **Allow**.

*(When your backup is finished, you can open **Developer options** again and switch **USB debugging** back OFF at any time.)*

---

## For Repair Shops (Workshop Mode)

OpenPhoneBackup was originally designed for a busy phone repair bench:

- Turn on **Workshop mode** in **Settings** to always show **Ticket no.** and **Customer name** on the Connect screen.
- Set your own **Shop name** in **Settings** so every customer's printable `report.html` carries your shop's heading.
- Use **Contacts only** for fast phone-to-phone contact transfers.
- Use **Strict verification** (under Advanced options) when you need phone-to-PC checksum proof.
- Need command-line automation? `openphonebackup-cli.exe` is included in the same folder.

---

## Free Forever: Support Our Little Repair Shop

OpenPhoneBackup is **100% free** for both **private/personal** use and **commercial use** (including other phone repair shops!). No paywalls, no file limits, no watermarks, no subscriptions.

Built by **[e-Doctor](https://www.e-doctor.ie)**.

If this tool saved your family photos or helped your repair bench save time, please consider leaving us a quick **Google Review**. It doesn't cost anything, takes 30 seconds, and genuinely helps our little repair shop keep the lights on!

<p align="center">
  <a href="https://g.page/r/CXcrW6FiFupuEAE/review"><b>⭐ Leave a Google Review for e-Doctor</b></a><br><br>
  <img src="resources/qr.png" alt="QR code to leave a Google Review for e-Doctor" width="160">
</p>

---

## Huge Thanks to Open-Source Developers

OpenPhoneBackup wouldn't exist without the incredible work of open-source developers around the world. A huge thank you to:

- **Phil Harvey** for **[ExifTool](https://exiftool.org)**: the gold standard for accurately reading photo and video dates without touching a single byte of your original files.
- **DoronZ & contributors** for **[pymobiledevice3](https://github.com/doronz88/pymobiledevice3)** and **pyiosbackup**: making reliable, read-only iPhone access possible on Windows.
- **The Qt Company** for **[PySide6 (Qt for Python)](https://www.qt.io/qt-for-python)**: powering the clean desktop interface and printable PDF phone book.
- **Alexander Piskun, Struktur AG & the Pillow team** for **[pillow-heif](https://github.com/bigcat88/pillow_heif)** (`libheif` / `libde265`) and **[Pillow](https://python-pillow.org)**: turning iPhone HEIC photos into crisp JPG copies with accurate orientation and color profiles.
- **The maintainers of** **[adbutils](https://github.com/openatx/adbutils)**, **[comtypes](https://github.com/enthought/comtypes)**, **[pywin32](https://github.com/mhammond/pywin32)**, **[vobject](https://github.com/py-vobject/vobject)**, **[openpyxl](https://openpyxl.readthedocs.io)**, and **[PyInstaller](https://pyinstaller.org)**.

Full licence details are in [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt).

---

<details>
<summary><b>For Developers: Running &amp; Building from Source</b></summary>

### Requirements
- Windows 10 or 11 (64-bit)
- Python 3.12 or 3.13
- Optional for dev/releases: download the 64-bit Windows build of [ExifTool](https://exiftool.org) and place `exiftool.exe` + `exiftool_files/` inside `vendor\exiftool\` (rename `exiftool(-k).exe` to `exiftool.exe`).

### Run from source
```powershell
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.lock
.venv\Scripts\python -m pip install -e . --no-deps

.venv\Scripts\python -m openphonebackup.app          # desktop app
.venv\Scripts\python -m openphonebackup.cli devices  # command line
.venv\Scripts\python -m pytest                       # run test suite
```

### Test Phone Mode (no real phone needed)
Any local folder laid out like a phone (`DCIM\Camera\...`) can act as a test phone:
```powershell
$env:OPENPHONEBACKUP_FAKE_PHONE = "C:\TestPhone"
.venv\Scripts\python -m openphonebackup.app
```
Create an empty file `C:\TestPhone.unplugged` to simulate pulling the USB cable; delete it to plug the phone back in.

### Build standalone Windows release
```powershell
powershell -ExecutionPolicy Bypass -File build\build.ps1
```
This builds `dist\OpenPhoneBackup\OpenPhoneBackup.exe`, `dist\OpenPhoneBackup-0.1.0.zip`, and `dist\SHA256SUMS.txt`.

</details>

---

## Licence

OpenPhoneBackup is free software licensed under the **GNU General Public License v3.0 or later (`GPL-3.0-or-later`)**. See [LICENSE](LICENSE).
