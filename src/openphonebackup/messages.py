"""All operator-facing text in one place.

Text may contain <b>...</b> for emphasis. The UI renders it as rich text; the CLI
and logs use plain() to strip the tags. Keep the wording plain English: the
operator is a shop technician, not a programmer.
"""

from __future__ import annotations

import re

_TAG = re.compile(r"</?b>")


def plain(text: str) -> str:
    return _TAG.sub("", text)


# --- Connection states (section 5) -------------------------------------------

ANDROID_CHARGING_ONLY = (
    "Unlock the phone, swipe down, tap the USB notification and choose <b>File transfer</b>."
)
ANDROID_LOCKED = "Unlock the phone screen."
ADB_UNAUTHORIZED = (
    "Look at the phone: tap <b>Allow</b> on 'Allow USB debugging?' and tick "
    "'Always allow from this computer'."
)
ADB_OFFLINE = (
    "Unplug and replug the cable. If it repeats: Developer options > "
    "Revoke USB debugging authorisations, then reconnect."
)
ADB_DRIVER_MISSING = (
    "Windows is missing this phone's USB driver (Samsung USB Driver / Google USB Driver). "
    "File transfer mode still works."
)
ADB_SERVER_CONFLICT = (
    "Another program on this PC is using a different version of the Android tools (adb). "
    "Close other phone tools and press Retry. File transfer mode still works."
)
APPLE_SERVICE_MISSING = (
    "Install <b>Apple Devices</b> from the Microsoft Store (or download standalone <b>iTunes</b> "
    "from apple.com if Microsoft Store isn't available), then reconnect the iPhone."
)
IPHONE_NOT_TRUSTED = "Unlock the iPhone, tap <b>Trust</b>, then enter the passcode."
IPHONE_LOCKED = "Unlock the iPhone."
TWO_PHONES = "Connect one phone at a time."
NO_PHONE = "Plug in a phone with a USB cable."
READY = "Phone ready."
LOW_BATTERY = "Battery is low. Charge the phone first or use a powered hub."
MTP_SCREEN_TIMEOUT_TIP = (
    "Set the phone's screen timeout to 10 minutes. Some phones stop file transfer when the "
    "screen locks."
)
PTP_KEEP_ORIGINALS = (
    "Limited iPhone mode (Camera Roll only). On the iPhone open Settings > Photos "
    "(or Settings > Apps > Photos) and under 'Transfer to Mac or PC' choose "
    "<b>Keep Originals</b>. Otherwise Windows shows 'A device attached to the system is not "
    "functioning'."
)
IPHONE_NOT_AVAILABLE_OVER_USB = (
    "WhatsApp and Telegram media (unless saved to Photos), Voice Memos and music can't be "
    "copied from an iPhone over USB."
)

# --- Failures during a job (section 10) --------------------------------------

DISCONNECTED = "Phone disconnected. Plug it back in and unlock it. The backup will continue."
UNLOCK_TO_CONTINUE = "Unlock the phone to continue."
ADB_REVOKED_MID_JOB = (
    "USB debugging permission was lost. " + ADB_UNAUTHORIZED
)
OFFER_MTP_CONTINUE = "Continue with File transfer mode (slower)"
IPHONE_TRUST_LOST = "Unlock the iPhone and tap Trust."
STALLED = "Phone stopped responding. Unplug and replug the cable."
DISK_FULL = "Backup drive is full. Free {gb} GB, then press Continue."
DRIVE_REMOVED = "Backup drive disconnected. Reconnect it to continue."
RESUME_FOUND = "Unfinished backup found for {who}. Resume? {done:,} of {total:,} files done."
PREVIOUS_FOUND = (
    "A finished backup of this phone already exists in the output folder ({folder}). "
    "Add to it? Only new files will be copied."
)
SECURE_FOLDER = (
    "Secure Folder, Private Space and dual-app media can't be reached over USB. "
    "Ask the customer to move items out first."
)
BROKEN_SCREEN_HELP = (
    "<b>Broken screen?</b> Android: use a USB-C hub with a mouse (OTG) to tap the prompts. "
    "If this PC was authorised for USB debugging before, it works without tapping. "
    "iPhone: if this PC was trusted before, it may still work once the phone is unlocked."
)
ICLOUD_ONLY = (
    "About {n:,} photos are only in iCloud. To include them: on the iPhone go to "
    "Settings > [name] > iCloud > Photos > <b>Download and Keep Originals</b> and wait for the "
    "download, or get them from icloud.com."
)
ICLOUD_REMINDER = (
    "If the customer uses iCloud Photos with 'Optimize iPhone Storage', some full-size photos "
    "may only be in iCloud. To include them: Settings > [name] > iCloud > Photos > "
    "<b>Download and Keep Originals</b>, then wait for the download."
)

# --- Disk space (section 9) ---------------------------------------------------

NOT_ENOUGH_SPACE = (
    "Not enough free space on the backup drive. Needed: {need}. Free: {free}. "
    "Choose another folder or free some space."
)
FAT32_WARNING = (
    "The backup drive uses FAT32. Files of 4 GB or more can't be stored there and will be "
    "skipped. Use an NTFS or exFAT drive to copy them."
)
FAT32_SKIPPED = "Skipped: 4 GB or larger, can't be stored on a FAT32 drive."

# --- Contacts (section 12A) ---------------------------------------------------

CONTACTS_PICKUP = (
    "To export contacts without USB debugging: on the phone open Contacts > menu > "
    "Manage/Import-Export contacts > Export to internal storage. Then press "
    "<b>Look for contacts file</b>."
)
CONTACTS_IPHONE_PASSCODE = "Type the iPhone passcode on the phone to allow the backup."
CONTACTS_ENCRYPTED_NO_PASSWORD = (
    "This iPhone's backups are password protected. Ask the customer for the backup password. "
    "If their contacts are in iCloud, they can be exported from icloud.com instead."
)
CONTACTS_PASSCODE_TIMEOUT = "The iPhone passcode wasn't entered in time. Contacts were skipped."
CONTACTS_NO_SPACE = "Not enough space for the temporary iPhone backup. Needed: {need}."
CONTACTS_NOT_FOUND = "No contacts file was found on the phone."

# --- Cleanup (section 13) -----------------------------------------------------

CLEANUP_NOT_READY = (
    "Phone cleanup is not available in this version yet. It will be switched on after it has "
    "been tested on real phones."
)
CLEANUP_IPHONE = (
    "This app doesn't delete from iPhones. To free space: Photos > Library > Select > select "
    "items > Delete, then Albums > Recently Deleted > Delete All. If iCloud Photos is on, "
    "deleting also removes the photos from iCloud and all the customer's devices."
)

# --- Report notes -------------------------------------------------------------

HEIC_HELP = (
    "To open HEIC photos and HEVC videos on an older Windows PC, install 'HEIF Image "
    "Extensions' and 'HEVC Video Extensions' from the Microsoft Store, or use VLC for videos. "
    "The 'JPG copies' folder has every HEIC photo as a normal JPG."
)
PRIVACY_REMINDER = (
    "This folder contains the customer's personal photos and contacts. Delete it after "
    "handover."
)

# --- Exclusion reasons shown in the scan tree (section 7.4) -------------------

EXCLUSION_REASONS = {
    "pending": "Files still being written by the phone",
    "trashed": "Phone trash / recently deleted",
    "statuses": "WhatsApp statuses (other people's content)",
    "hidden": "Hidden files and folders",
    "nomedia": "App images hidden from the Gallery (stickers, cache)",
    "android_data": "App data folders",
    "system_sounds": "Ringtones and notification sounds",
    "stickers": "WhatsApp stickers and profile photos",
    "cache": "Cache and thumbnail folders",
    "small_image": "Small images (icons, thumbnails)",
    "empty": "Empty files on the phone",
    "unknown": "Unknown file type",
    "audio_off": "Audio (tick to include)",
}

# --- First-run checklist ------------------------------------------------------

CHECK_APPLE_OK = "Apple Mobile Device Service is installed (ready for iPhones)."
CHECK_APPLE_MISSING = (
    "Apple Mobile Device Service not found (optional — only needed for iPhones). "
    "Install <b>Apple Devices</b> or standalone <b>iTunes</b> below."
)
CHECK_ADB_OK = "Android fast mode (ADB) is ready."
CHECK_ADB_NOT_DOWNLOADED = (
    "Android fast mode (ADB) is not downloaded yet (optional — standard File transfer works "
    "without it). Click <b>Download Android Tools</b> below for faster Android backups &amp; contacts."
)
CHECK_ADB_FAIL = "Android tools (ADB) could not start. Standard File transfer mode still works."
CHECK_EXIFTOOL_OK = "ExifTool is ready (reads original photo &amp; video dates)."
CHECK_EXIFTOOL_FAIL = "ExifTool didn't start. Photo dates will come from file names instead."
CHECK_OUTPUT_OK = "Backup output folder is writable."
CHECK_OUTPUT_FAIL = "Can't write to the backup output folder. Choose another folder."
