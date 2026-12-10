"""Logging: a global rotating log in %LOCALAPPDATA%\\OpenPhoneBackup\\logs and one app.log per job."""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

from .resources import local_app_data

FORMAT = "%(asctime)s %(levelname)-7s %(threadName)s %(name)s: %(message)s"
_job_handler: logging.Handler | None = None


def setup(level: int | str = logging.INFO) -> None:
    root = logging.getLogger()
    root.setLevel(level)
    if any(getattr(h, "_opb_global", False) for h in root.handlers):
        return
    log_dir = local_app_data() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    h = logging.handlers.RotatingFileHandler(log_dir / "openphonebackup.log", maxBytes=5 << 20,
                                             backupCount=5, encoding="utf-8")
    h.setFormatter(logging.Formatter(FORMAT))
    h._opb_global = True  # type: ignore[attr-defined]
    root.addHandler(h)
    # Chatty libraries
    for name in ("comtypes", "asyncio", "urllib3", "PIL"):
        logging.getLogger(name).setLevel(logging.WARNING)


def set_level(level: int | str) -> None:
    logging.getLogger().setLevel(level)


def attach_job_log(info_dir: Path) -> None:
    """Send log records to <job>/_backup-info/app.log while the job is open."""
    global _job_handler
    detach_job_log()
    info_dir.mkdir(parents=True, exist_ok=True)
    h = logging.handlers.RotatingFileHandler(info_dir / "app.log", maxBytes=20 << 20,
                                             backupCount=3, encoding="utf-8")
    h.setFormatter(logging.Formatter(FORMAT))
    logging.getLogger().addHandler(h)
    _job_handler = h


def detach_job_log() -> None:
    global _job_handler
    if _job_handler is not None:
        logging.getLogger().removeHandler(_job_handler)
        _job_handler.close()
        _job_handler = None
