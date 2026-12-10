"""About & Support dialog: version, free commercial/private license, e-Doctor credit,
Google Review link + QR code, and third-party open-source attributions."""

from __future__ import annotations

import webbrowser

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
    QVBoxLayout,
)

from .. import APP_NAME, CREATOR_NAME, LICENSE_NAME, REPO_URL, REVIEW_URL, WEBSITE_URL, __version__
from ..resources import app_root, icon_file, qr_file
from .style import set_role

THIRD_PARTY_SUMMARY = """\
OpenPhoneBackup is licensed under the GNU General Public License v3.0 (GPL-3.0-or-later).
Free for personal and commercial use (including repair shops).

This app stands on the shoulders of awesome open-source projects:

• ExifTool by Phil Harvey — reads original photo and video dates
  License: Perl Artistic License / GNU GPL v1+ (https://exiftool.org)
• pymobiledevice3 & pyiosbackup — read-only iPhone (AFC / backup) access
  License: GNU GPL v3.0+ (https://github.com/doronz88/pymobiledevice3)
• Qt for Python (PySide6) — cross-platform desktop interface
  License: GNU LGPL v3.0 / GPL v3.0 (https://www.qt.io/qt-for-python)
• Pillow & pillow-heif (libheif / libde265) — HEIC to JPG conversion
  License: HPND / BSD-3-Clause / LGPL v3.0
• adbutils — Python client for Android Debug Bridge
  License: MIT
• comtypes & pywin32 — Windows Portable Devices (MTP/PTP) & Windows APIs
  License: MIT / PSF
• vobject — vCard parsing for contacts import
  License: Apache 2.0
• openpyxl — Excel (.xlsx) contacts export
  License: MIT
• Android Platform Tools (ADB) by Google — optional fast Android connection,
  downloaded directly from Google on user request (Apache 2.0 / Android SDK Terms).
"""


class LicencesDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} — Open-Source Licences & Credits")
        self.setMinimumSize(620, 440)
        lay = QVBoxLayout(self)
        text = QPlainTextEdit()
        text.setReadOnly(True)
        notices = app_root() / "THIRD_PARTY_NOTICES.txt"
        content = notices.read_text(encoding="utf-8") if notices.exists() else THIRD_PARTY_SUMMARY
        text.setPlainText(content)
        lay.addWidget(text)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btns.rejected.connect(self.reject)
        btns.accepted.connect(self.accept)
        lay.addWidget(btns)


class AboutDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"About {APP_NAME}")
        self.setMinimumWidth(640)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(14)

        # Header with app icon, name, version
        top = QHBoxLayout()
        top.setSpacing(14)
        ico_path = icon_file()
        if ico_path.exists():
            pic = QLabel()
            pix = QPixmap(str(ico_path)).scaled(
                56, 56, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            pic.setPixmap(pix)
            pic.setAlignment(Qt.AlignmentFlag.AlignTop)
            top.addWidget(pic)
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        name_lbl = QLabel(f"{APP_NAME}  <span style='font-size:11pt; font-weight:400'>v{__version__}</span>")
        name_lbl.setTextFormat(Qt.TextFormat.RichText)
        set_role(name_lbl, heading=True)
        sub_lbl = QLabel("Safe, verified phone photo, video, and contacts backup for Windows.")
        set_role(sub_lbl, muted=True)
        lic_lbl = QLabel(
            f"<b>100% Free &amp; Open Source ({LICENSE_NAME})</b>: free for both personal home "
            f"backups and commercial use in repair shops. Your files never leave your PC."
        )
        lic_lbl.setWordWrap(True)
        lic_lbl.setTextFormat(Qt.TextFormat.RichText)
        title_col.addWidget(name_lbl)
        title_col.addWidget(sub_lbl)
        title_col.addSpacing(4)
        title_col.addWidget(lic_lbl)
        top.addLayout(title_col, 1)
        lay.addLayout(top)

        # Support / Google Review card with QR code
        card = QFrame()
        set_role(card, card=True)
        card_lay = QHBoxLayout(card)
        card_lay.setContentsMargins(16, 14, 16, 14)
        card_lay.setSpacing(16)

        msg_col = QVBoxLayout()
        msg_col.setSpacing(8)
        support_head = QLabel(f"Built by {CREATOR_NAME}")
        set_role(support_head, subheading=True)
        msg_col.addWidget(support_head)

        story = QLabel(
            "This tool was originally built for our own repair bench and shared free with the world. "
            "If it saved your photos or made your repair shop's day easier, please consider leaving us "
            "a quick <b>Google Review</b>. It doesn't cost anything, takes 30 seconds, and genuinely "
            "helps our little repair shop keep the lights on!"
        )
        story.setWordWrap(True)
        story.setTextFormat(Qt.TextFormat.RichText)
        msg_col.addWidget(story)

        site = QLabel(f"Website: <a href='{WEBSITE_URL}'>{WEBSITE_URL.replace('https://', '')}</a>")
        site.setTextFormat(Qt.TextFormat.RichText)
        site.setOpenExternalLinks(True)
        msg_col.addWidget(site)

        btn_row = QHBoxLayout()
        review_btn = QPushButton("⭐ Leave a Google Review")
        set_role(review_btn, primary=True)
        review_btn.clicked.connect(lambda: webbrowser.open(REVIEW_URL))
        site_btn = QPushButton("Visit e-doctor.ie")
        site_btn.clicked.connect(lambda: webbrowser.open(WEBSITE_URL))
        gh_btn = QPushButton("GitHub")
        gh_btn.setToolTip("Open OpenPhoneBackup on GitHub (updates, issues & source code)")
        gh_btn.clicked.connect(lambda: webbrowser.open(REPO_URL))
        btn_row.addWidget(review_btn)
        btn_row.addWidget(site_btn)
        btn_row.addWidget(gh_btn)
        btn_row.addStretch(1)
        msg_col.addLayout(btn_row)
        card_lay.addLayout(msg_col, 1)

        qr_path = qr_file()
        if qr_path.exists():
            qr_col = QVBoxLayout()
            qr_col.setAlignment(Qt.AlignmentFlag.AlignCenter)
            qr_box = QLabel()
            qr_pix = QPixmap(str(qr_path)).scaled(
                132, 132, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation
            )
            qr_box.setPixmap(qr_pix)
            # White quiet-zone frame so phones scan reliably even in Dark Mode
            qr_box.setStyleSheet("background: #FFFFFF; padding: 8px; border-radius: 8px;")
            qr_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
            qr_cap = QLabel("Scan with your phone\nto leave a review")
            qr_cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
            set_role(qr_cap, muted=True)
            qr_cap.setStyleSheet("font-size: 9pt;")
            qr_col.addWidget(qr_box)
            qr_col.addWidget(qr_cap)
            card_lay.addLayout(qr_col)

        lay.addWidget(card)

        # Footer buttons
        bottom = QHBoxLayout()
        lic_btn = QPushButton("Open-Source Credits && Licences")
        lic_btn.clicked.connect(lambda: LicencesDialog(self).exec())
        bottom.addWidget(lic_btn)
        bottom.addStretch(1)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        bottom.addWidget(close_btn)
        lay.addLayout(bottom)
        lay.activate()
        w = max(self.minimumWidth(), lay.sizeHint().width())
        h = lay.totalHeightForWidth(w) if lay.hasHeightForWidth() else lay.sizeHint().height()
        if h > 0:
            self.setMinimumHeight(h)
            self.resize(w, h)
