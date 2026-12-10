"""
Error log for the till (Phase 10, Dec 2026). Everything that goes wrong -
including errors inside a button's action, which Tkinter would otherwise
only print to a console nobody sees - is written to
exports/logs/smartgrocer.log (one file per day, the last 30 days kept).
Send that file with a backup when asking for support.
"""

from __future__ import annotations

import logging
import logging.handlers
import sys

from . import db

_configured = False


def setup() -> logging.Logger:
    global _configured
    log = logging.getLogger("smartgrocer")
    if _configured:
        return log
    folder = db.ensure_output_dir() / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.TimedRotatingFileHandler(folder / "smartgrocer.log", when="midnight", backupCount=30,
                                                        encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)

    def excepthook(exc_type, exc, tb):
        log.error("Unhandled error", exc_info=(exc_type, exc, tb))
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = excepthook
    _configured = True
    return log
