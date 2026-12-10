"""Drive the real main window through all five steps with a test phone (offscreen),
including a cable pull in the middle of the backup."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtWidgets import QApplication  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_full_ui_flow_with_disconnect(qapp, android_phone, tmp_path, monkeypatch):
    phone_dir = android_phone.storages["internal"]
    monkeypatch.setenv("OPENPHONEBACKUP_FAKE_PHONE", str(phone_dir))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("OPENPHONEBACKUP_FAKE_SPEED", "300000")

    from openphonebackup.ui import style
    from openphonebackup.ui.main_window import MainWindow
    from openphonebackup.ui.settings import Settings

    style.apply(qapp)
    settings = Settings()
    settings.first_run_done = True
    settings.adb_enabled = False
    settings.output_root = str(tmp_path / "out")
    win = MainWindow(settings)
    win.show()

    def pump(seconds: float, until) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            qapp.processEvents()
            if until():
                return True
            time.sleep(0.02)
        return until()

    try:
        assert pump(20, lambda: win.connect_page.scan_btn.isEnabled()), "test phone never ready"
        win.connect_page.customer.setText("Mary O'Brien")
        win.connect_page.scan_btn.click()
        assert pump(30, lambda: win.scan_page.next_btn.isEnabled()), "scan did not finish"
        assert win.scan_page.tree.topLevelItemCount() >= 5

        # Untick Screenshots in the tree: it must not be copied.
        tree = win.scan_page.tree
        shots = next(tree.topLevelItem(i) for i in range(tree.topLevelItemCount())
                     if tree.topLevelItem(i).text(0) == "Screenshots")
        from PySide6.QtCore import Qt
        shots.setCheckState(0, Qt.CheckState.Unchecked)
        qapp.processEvents()

        win.scan_page.next_btn.click()
        assert pump(5, lambda: win.options_page.start_btn.isEnabled())
        win.options_page.start_btn.click()
        assert pump(30, lambda: win.backup_page.panel.bar.value() > 100), "no progress"

        marker = Path(str(phone_dir) + ".unplugged")
        marker.write_text("x")                                    # cable pulled
        assert pump(30, lambda: win.backup_page.banner.isVisible()), "no disconnect banner"
        monkeypatch.setenv("OPENPHONEBACKUP_FAKE_SPEED", "0")
        marker.unlink()                                           # plugged back in
        assert pump(60, lambda: win.stack.currentWidget() is win.done_page), "backup did not finish"

        job = win.ctl.job
        counts = job.store.count_by_status()
        assert counts.get("pending", 0) == 0 and counts.get("copied", 0) == 0
        assert counts["verified"] >= 9
        assert not (job.folder / "Screenshots").exists()
        assert (job.folder / "_backup-info" / "report.html").exists()
        assert "Mary-O'Brien" in job.folder.name
    finally:
        win.close()
        pump(3, lambda: False)


def test_about_checks_and_worker_thread_pdf(qapp, tmp_path, monkeypatch):
    """Verify About dialog, ChecksDialog early-close safety (M10), and off-thread PDF render (C2)."""
    import threading

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    from openphonebackup.contacts.model import Contact, Item
    from openphonebackup.contacts.writers.pdf import write_pdf
    from openphonebackup.ui.about_dialog import AboutDialog
    from openphonebackup.ui.checks_dialog import ChecksDialog
    from openphonebackup.ui.settings import Settings

    # About dialog renders cleanly with QR & version
    about = AboutDialog()
    assert "OpenPhoneBackup" in about.windowTitle()
    about.close()

    # ChecksDialog closed immediately while worker runs must not crash
    s = Settings()
    s.output_root = str(tmp_path / "out")
    chk = ChecksDialog(s, adb_server=None)
    chk.done(0)

    # Off-thread write_pdf marshals safely to the GUI thread while events pump
    pdf_path = tmp_path / "worker_contacts.pdf"
    err: list[Exception] = []
    done = threading.Event()

    def worker():
        try:
            write_pdf([Contact(first="Łukasz", last="Ó Briain", phones=[Item("+353 87 123 4567")])],
                      pdf_path, "Thread Test")
        except Exception as e:
            err.append(e)
        finally:
            done.set()

    t = threading.Thread(target=worker)
    t.start()
    end = time.monotonic() + 15
    while not done.is_set() and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.02)
    t.join(timeout=5)
    assert done.is_set() and not err, err
    assert pdf_path.exists() and pdf_path.read_bytes()[:5] == b"%PDF-"
