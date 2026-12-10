"""OpenPhoneBackup desktop app entry point."""

from __future__ import annotations

import logging
import multiprocessing
import sys


def main() -> int:
    multiprocessing.freeze_support()          # HEIC converter process pool in the frozen exe
    from PySide6.QtCore import QLockFile
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox

    from . import APP_NAME, __version__, logs
    from .resources import icon_file, local_app_data
    from .ui import style
    from .ui.main_window import MainWindow
    from .ui.settings import Settings

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    ico = icon_file()
    if ico.exists():
        app.setWindowIcon(QIcon(str(ico)))
    style.apply(app)
    lock = QLockFile(str(local_app_data() / "openphonebackup.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(200):
        QMessageBox.information(None, APP_NAME, "OpenPhoneBackup is already running.")
        return 0
    settings = Settings()
    logs.setup(getattr(logging, settings.log_level, logging.INFO))
    logging.getLogger(__name__).info("OpenPhoneBackup starting")
    win = MainWindow(settings)
    win.show()
    code = app.exec()
    lock.unlock()
    return code


if __name__ == "__main__":
    sys.exit(main())
