"""Classifier: real-world paths -> category folder or exclusion (plan section 19)."""

import pytest

from openphonebackup.core.classifier import Classifier
from openphonebackup.core.rules import compile_glob

WA = "Android/media/com.whatsapp/WhatsApp/Media"
WAB = "Android/media/com.whatsapp.w4b/WhatsApp Business/Media"
BIG = 500_000

# (path, expected category_dir, expected exclusion reason or None)
ANDROID_CASES = [
    # Camera
    ("DCIM/Camera/IMG_20261031_194500.jpg", "Camera", None),
    ("DCIM/Camera/20261031_194500.jpg", "Camera", None),
    ("DCIM/Camera/PXL_20261031_194500123.jpg", "Camera", None),
    ("DCIM/Camera/PXL_20261031_194500123.MP.jpg", "Camera", None),
    ("DCIM/Camera/VID_20261031_194500.mp4", "Camera", None),
    ("DCIM/Camera/IMG_1234.HEIC", "Camera", None),
    ("DCIM/Camera/IMG_1234.dng", "Camera", None),
    ("DCIM/Camera/2023/IMG_1.jpg", "Camera/2023", None),
    ("dcim/camera/IMG_lower.JPG", "Camera", None),
    ("DCIM/Camera/MVIMG_20261031_194500.jpg", "Camera", None),
    ("DCIM/Camera/PANO_20261031_194500.jpg", "Camera", None),
    ("DCIM/Camera/clip.3gp", "Camera", None),
    ("DCIM/Camera/clip.webm", "Camera", None),
    ("DCIM/Camera/raw.CR3", "Camera", None),
    ("DCIM/100ANDRO/DSC_0001.JPG", "Camera/100ANDRO", None),
    ("DCIM/OpenCamera/IMG_1.jpg", "Camera/OpenCamera", None),
    ("DCIM/IMG_root.jpg", "Camera", None),
    ("DCIM/Video Editor/edit.mp4", "Camera/Video Editor", None),
    # Screenshots / screen recordings
    ("DCIM/Screenshots/Screenshot_20261031-194500.png", "Screenshots", None),
    ("Pictures/Screenshots/Screenshot_20261031_194500_WhatsApp.jpg", "Screenshots", None),
    ("DCIM/Screen recordings/Screen_Recording_20261031_194500.mp4", "Screen recordings", None),
    ("Movies/Screen recordings/rec.mp4", "Screen recordings", None),
    ("DCIM/ScreenRecorder/Screenrecorder-2026-10-31.mp4", "Screen recordings", None),
    # WhatsApp (current location)
    (f"{WA}/WhatsApp Images/IMG-20261031-WA0001.jpg", "WhatsApp/Images", None),
    (f"{WA}/WhatsApp Images/Sent/IMG-20261031-WA0002.jpg", "WhatsApp/Images/Sent", None),
    (f"{WA}/WhatsApp Images/Private/IMG-20261031-WA0003.jpg", "WhatsApp/Images/Private", None),
    (f"{WA}/WhatsApp Video/VID-20261031-WA0001.mp4", "WhatsApp/Video", None),
    (f"{WA}/WhatsApp Video/Sent/VID-20261031-WA0002.mp4", "WhatsApp/Video/Sent", None),
    (f"{WA}/WhatsApp Animated Gifs/VID-20261031-WA0004.mp4", "WhatsApp/GIFs", None),
    (f"{WA}/WhatsApp Voice Notes/202644/PTT-20261031-WA0001.opus", "WhatsApp/Voice notes/202644", None),
    (f"{WA}/WhatsApp Audio/AUD-20261031-WA0001.m4a", "WhatsApp/Audio", None),
    (f"{WA}/WhatsApp Documents/scan.jpg", "WhatsApp/Documents media", None),
    (f"{WA}/WhatsApp Video Notes/VID-1.mp4", "WhatsApp/Video notes", None),
    (f"{WA}/.Statuses/abc.jpg", "WhatsApp/Statuses", "statuses"),
    (f"{WA}/.Statuses/abc.mp4", "WhatsApp/Statuses", "statuses"),
    (f"{WA}/WhatsApp Stickers/STK-1.webp", "WhatsApp/Stickers", "stickers"),
    (f"{WA}/WhatsApp Profile Photos/me.jpg", "WhatsApp/Profile photos", "stickers"),
    (f"{WA}/WallPaper/wall.jpg", "WhatsApp/WallPaper", None),
    # WhatsApp (legacy location at storage root)
    ("WhatsApp/Media/WhatsApp Images/IMG-20201031-WA0001.jpg", "WhatsApp/Images", None),
    ("WhatsApp/Media/WhatsApp Images/Sent/IMG-20201031-WA0002.jpg", "WhatsApp/Images/Sent", None),
    ("WhatsApp/Media/WhatsApp Video/VID-20201031-WA0001.mp4", "WhatsApp/Video", None),
    ("WhatsApp/Media/.Statuses/x.jpg", "WhatsApp/Statuses", "statuses"),
    ("WhatsApp/Media/WhatsApp Stickers/s.webp", "WhatsApp/Stickers", "stickers"),
    # WhatsApp Business
    (f"{WAB}/WhatsApp Business Images/IMG-20261031-WA0001.jpg", "WhatsApp Business/Images", None),
    (f"{WAB}/WhatsApp Business Images/Sent/IMG-1.jpg", "WhatsApp Business/Images/Sent", None),
    (f"{WAB}/WhatsApp Business Video/VID-1.mp4", "WhatsApp Business/Video", None),
    (f"{WAB}/WhatsApp Business Voice Notes/PTT-1.opus", "WhatsApp Business/Voice notes", None),
    (f"{WAB}/WhatsApp Business Stickers/s.webp", "WhatsApp Business/WhatsApp Business Stickers", "stickers"),
    ("WhatsApp Business/Media/WhatsApp Business Images/IMG-1.jpg", "WhatsApp Business/Images", None),
    # Telegram
    ("Pictures/Telegram/IMG_1.jpg", "Telegram", None),
    ("Movies/Telegram/VID_1.mp4", "Telegram", None),
    ("Download/Telegram/photo_2026-10-31_19-45-00.jpg", "Telegram", None),
    ("Telegram/Telegram Images/1.jpg", "Telegram/Telegram Images", None),
    ("Telegram/Telegram Video/1.mp4", "Telegram/Telegram Video", None),
    ("Android/data/org.telegram.messenger/files/Telegram/Telegram Images/1.jpg",
     "Telegram/Telegram Images", None),
    ("Android/data/org.telegram.messenger.web/files/Telegram/Telegram Video/2.mp4",
     "Telegram/Telegram Video", None),
    ("Android/media/org.telegram.messenger/Telegram/Telegram Images/3.jpg",
     "Telegram/Telegram Images", None),
    # Other apps in Pictures / Movies
    ("Pictures/Instagram/IMG_1.jpg", "Pictures/Instagram", None),
    ("Pictures/Messenger/received_1.jpeg", "Pictures/Messenger", None),
    ("Pictures/Snapchat/Snapchat-1.jpg", "Pictures/Snapchat", None),
    ("Pictures/Signal/signal-2026-10-31-194500.jpg", "Pictures/Signal", None),
    ("Pictures/Facebook/FB_IMG_1.jpg", "Pictures/Facebook", None),
    ("Pictures/Viber/1.jpg", "Pictures/Viber", None),
    ("Pictures/Gallery/owner/Edit/1.jpg", "Pictures/Gallery/owner/Edit", None),
    ("Pictures/loose.jpg", "Pictures", None),
    ("Movies/Instagram/VID_1.mp4", "Videos/Instagram", None),
    ("Movies/clip.mp4", "Videos", None),
    ("Movies/Samsung/Video Editor/edit.mp4", "Videos/Samsung/Video Editor", None),
    # Downloads, music, recordings
    ("Download/image.jpg", "Downloads", None),
    ("Download/sub/clip.mp4", "Downloads/sub", None),
    ("Downloads/image.png", "Downloads", None),
    ("Music/song.mp3", "Music", None),
    ("Music/Album/track.flac", "Music/Album", None),
    ("Recordings/Voice Recorder/Voice 001.m4a", "Recordings/Voice Recorder", None),
    ("Sounds/rec.amr", "Recordings", None),
    ("Call/call_2026.m4a", "Recordings", None),
    # Anything else
    ("Documents/scan.jpg", "Other/Documents", None),
    ("Bluetooth/photo.jpg", "Other/Bluetooth", None),
    ("root_photo.jpg", "Other", None),
    ("Samsung/Notes/img.jpg", "Other/Samsung/Notes", None),
    # Hidden, trash, pending
    ("DCIM/Camera/.trashed-1700000000-IMG_1.jpg", "Camera", "trashed"),
    ("DCIM/Camera/.pending-1700000000-IMG_2.jpg", "Camera", "pending"),
    ("DCIM/.thumbnails/123.jpg", "Camera/.thumbnails", "hidden"),
    ("Pictures/.thumbnails/1.jpg", "Pictures/.thumbnails", "hidden"),
    (".hidden/photo.jpg", "Other/.hidden", "hidden"),
    ("DCIM/Camera/.IMG_hidden.jpg", "Camera", "hidden"),
    ("Pictures/.gs_fs0/x.jpg", "Pictures/.gs_fs0", "hidden"),
    # Android/data
    ("Android/data/com.game/files/pic.jpg", "Other/Android/data/com.game/files", "android_data"),
    ("Android/data/com.whatsapp/cache/1.jpg", "Other/Android/data/com.whatsapp/cache", "android_data"),
    # System sounds
    ("Ringtones/ring.mp3", "Other/Ringtones", "system_sounds"),
    ("Notifications/ding.ogg", "Other/Notifications", "system_sounds"),
    ("Alarms/alarm.mp3", "Other/Alarms", "system_sounds"),
    ("Podcasts/show/ep1.mp3", "Other/Podcasts/show", "system_sounds"),
    # Cache segments
    ("Pictures/App/cache/1.jpg", "Pictures/App/cache", "cache"),
    ("Pictures/App/Thumbnails/1.jpg", "Pictures/App/Thumbnails", "cache"),
    ("Movies/App/tmp/1.mp4", "Videos/App/tmp", "cache"),
    ("Documents/temp/1.jpg", "Other/Documents/temp", "cache"),
    ("Pictures/thumbs/1.jpg", "Pictures/thumbs", "cache"),
]

NOT_MEDIA = [
    "Download/manual.pdf", "Download/app.apk", "Documents/notes.txt", "DCIM/.nomedia",
    "Android/data/x/files/db.sqlite", "WhatsApp/Databases/msgstore.db.crypt14",
    "Documents/no_extension_outside_media_folders", "Pictures/.nomedia", "Download/contacts.vcf",
]


@pytest.fixture
def android(rules):
    return Classifier(rules, "android")


@pytest.mark.parametrize("path,cat,reason", ANDROID_CASES)
def test_android_paths(android, path, cat, reason):
    c = android.classify(path, BIG)
    assert c is not None, path
    assert c.category.dest_dir == cat
    assert c.excluded == reason


def test_case_table_is_big_enough():
    assert len(ANDROID_CASES) + len(NOT_MEDIA) + len(IOS_CASES) >= 100


@pytest.mark.parametrize("path", NOT_MEDIA)
def test_not_media(android, path):
    assert android.classify(path, BIG) is None


def test_unknown_extension_in_media_folder_is_sniffed(android):
    c = android.classify("Download/photo_no_ext", BIG)
    assert c.media_type == "unknown" and c.excluded == "unknown"
    c = android.classify("DCIM/Camera/IMG_1.weird", BIG)
    assert c.media_type == "unknown"


def test_small_images(android, rules):
    small = rules.small_image_bytes - 1
    assert android.classify("Pictures/icons/icon.png", small).excluded == "small_image"
    assert android.classify("Download/tiny.gif", small).excluded == "small_image"
    # Camera, WhatsApp and Telegram are exempt
    assert android.classify("DCIM/Camera/tiny.jpg", small).excluded is None
    assert android.classify(f"{WA}/WhatsApp Images/tiny.jpg", small).excluded is None
    assert android.classify("Telegram/Telegram Images/tiny.jpg", small).excluded is None
    # Videos are never "small images"
    assert android.classify("Download/tiny.mp4", small).excluded is None


def test_zero_bytes(android):
    assert android.classify("DCIM/Camera/empty.jpg", 0).excluded == "empty"


def test_media_types(android):
    assert android.classify("x/a.HEIC", BIG).media_type == "image"
    assert android.classify("x/a.MOV", BIG).media_type == "video"
    assert android.classify("x/a.opus", BIG).media_type == "audio"
    assert android.classify("x/a.AAE", BIG).media_type == "sidecar"
    assert android.classify("x/a.xmp", BIG).media_type == "sidecar"


def test_nomedia_whitelist(android):
    assert android.nomedia_allowed(f"{WA}/WhatsApp Images/Sent")
    assert android.nomedia_allowed(f"{WA}/WhatsApp Images/Private")
    assert android.nomedia_allowed("WhatsApp/Media/WhatsApp Video/Sent")
    assert android.nomedia_allowed("Telegram/Telegram Images")
    assert not android.nomedia_allowed("Pictures/AppCache")
    assert not android.nomedia_allowed(f"{WA}/WhatsApp Stickers")


IOS_CASES = [
    ("DCIM/100APPLE/IMG_0001.HEIC", "Camera", None),
    ("DCIM/100APPLE/IMG_0001.MOV", "Camera", None),
    ("DCIM/100APPLE/IMG_0001.AAE", "Camera", None),
    ("DCIM/101APPLE/IMG_9999.JPG", "Camera", None),
    ("DCIM/102APPLE/IMG_0002.PNG", "Camera", None),
    ("DCIM/103APPLE/RPReplay_Final1793475900.MP4", "Camera", None),
    ("DCIM/100APPLE/IMG_E0003.HEIC", "Camera", None),
    ("DCIM/100APPLE/IMG_0004.DNG", "Camera", None),
    ("DCIM/202610__/IMG_0005.HEIC", "Camera", None),
]


@pytest.mark.parametrize("path,cat,reason", IOS_CASES)
def test_ios_paths_are_flattened(rules, path, cat, reason):
    c = Classifier(rules, "ios").classify(path, BIG)
    assert c.category.dest_dir == cat
    assert c.excluded == reason


def test_glob_patterns():
    rx = compile_glob("Android/data/org.telegram.messenger*/files/Telegram/**")
    assert rx.match("Android/data/org.telegram.messenger.web/files/Telegram/Telegram Images")
    assert rx.match("android/DATA/org.telegram.messenger/files/telegram")
    assert not rx.match("Android/data/com.other/files/Telegram")
    rx = compile_glob("**/WhatsApp Images/Sent/**")
    assert rx.match("WhatsApp/Media/WhatsApp Images/Sent")
    assert rx.match("a/b/c/WhatsApp Images/Sent/deeper")
    assert not rx.match("WhatsApp Images/Sentx")
    rx = compile_glob("Pictures/{app}/**")
    m = rx.match("Pictures/Instagram/2023")
    assert m.group("app") == "Instagram" and m.group("rest") == "2023"
    assert not rx.match("Pictures")
