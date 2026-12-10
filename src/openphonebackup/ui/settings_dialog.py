"""Settings: output folder, Workshop Mode & Shop Name, ADB, rules, ExifTool, log level."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from ..resources import default_rules_file, exiftool_exe
from .style import set_role


def _path_row(edit: QLineEdit, pick, clear_btn: bool = False) -> QWidget:
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.addWidget(edit, 1)
    b = QPushButton("Browse...")
    b.clicked.connect(pick)
    lay.addWidget(b)
    if clear_btn:
        c = QPushButton("Default")
        c.setToolTip("Use the built-in default bundled with the app")
        c.clicked.connect(edit.clear)
        lay.addWidget(c)
    return w


class SettingsDialog(QDialog):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("Settings")
        self.setMinimumWidth(660)
        lay = QVBoxLayout(self)
        lay.setSpacing(12)

        # General & Workshop Mode
        gen_box = QGroupBox("General && Workshop mode")
        gen_form = QFormLayout(gen_box)
        self.output = QLineEdit(settings.output_root)
        self.workshop = QCheckBox("Repair shop / Workshop mode (always show Ticket no. && Customer name)")
        self.workshop.setChecked(settings.workshop_mode)
        self.shop_name = QLineEdit(settings.shop_name)
        self.shop_name.setPlaceholderText("optional — shown as heading on backup reports (e.g. e-Doctor)")
        gen_form.addRow("Default backup folder", _path_row(self.output, self._pick_output))
        gen_form.addRow("", self.workshop)
        gen_form.addRow("Shop name on reports", self.shop_name)
        lay.addWidget(gen_box)

        # Advanced
        adv_box = QGroupBox("Advanced")
        adv_form = QFormLayout(adv_box)
        self.rules = QLineEdit(settings.rules_path)
        self.rules.setPlaceholderText(f"Built-in default ({default_rules_file().name})")
        self.exiftool = QLineEdit(settings.exiftool_path)
        self.exiftool.setPlaceholderText("Built-in default (bundled ExifTool)")
        self.small = QSpinBox()
        self.small.setRange(0, 1024)
        self.small.setSuffix(" KB")
        self.small.setValue(settings.small_image_kb)
        self.adb = QCheckBox("Use fast USB debugging (ADB) when available (requires restart to toggle)")
        self.adb.setChecked(settings.adb_enabled)
        self.level = QComboBox()
        self.level.addItems(["INFO", "DEBUG"])
        self.level.setCurrentText(settings.log_level)
        adv_form.addRow("Skip small images under", self.small)
        adv_form.addRow("", self.adb)
        adv_form.addRow("Custom rules file", _path_row(self.rules, self._pick_rules, clear_btn=True))
        adv_form.addRow("Custom ExifTool", _path_row(self.exiftool, self._pick_exiftool, clear_btn=True))
        adv_form.addRow("Log detail", self.level)
        hint = QLabel("Leave custom paths blank to always use the built-in defaults (portable-safe).")
        set_role(hint, muted=True)
        adv_form.addRow("", hint)
        lay.addWidget(adv_box)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def _pick_output(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Default backup folder", self.output.text())
        if d:
            self.output.setText(d)

    def _pick_rules(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Rules file", self.rules.text() or str(default_rules_file()),
                                           "TOML (*.toml)")
        if f:
            self.rules.setText(f)

    def _pick_exiftool(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "ExifTool", self.exiftool.text() or str(exiftool_exe()),
                                           "Programs (*.exe)")
        if f:
            self.exiftool.setText(f)

    def _save(self) -> None:
        s = self.settings
        s.output_root = self.output.text().strip()
        s.workshop_mode = self.workshop.isChecked()
        s.shop_name = self.shop_name.text().strip()
        s.rules_path = self.rules.text().strip()
        s.small_image_kb = self.small.value()
        s.adb_enabled = self.adb.isChecked()
        s.exiftool_path = self.exiftool.text().strip()
        s.log_level = self.level.currentText()
        self.accept()
