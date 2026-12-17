"""Rotating app log file (no `print`, log in `%LOCALAPPDATA%\\VELA\\logs`).

Every line goes through the `LogMasker` before reaching the disk: passwords,
channel keys and perform commands never end up in the logs (CONTRACTS §15).
Nothing is sent to third parties: export is manual only, by the user.
"""

from __future__ import annotations

import logging
import logging.handlers
from collections.abc import Callable
from pathlib import Path

MAX_BYTES = 1_000_000
BACKUPS = 3
FILE_NAME = "vela.log"


class _MaskingFormatter(logging.Formatter):
    def __init__(self, mask: Callable[[str], str]) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")
        self._mask = mask

    def format(self, record: logging.LogRecord) -> str:
        return self._mask(super().format(record))


def configure(log_dir: Path, mask: Callable[[str], str], level: int = logging.INFO) -> Path:
    """Install the rotating file handler on the root logger; returns the path of the current log."""
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / FILE_NAME
    handler = logging.handlers.RotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding="utf-8")
    handler.setFormatter(_MaskingFormatter(mask))
    root = logging.getLogger()
    for h in list(root.handlers):
        if isinstance(h, logging.handlers.RotatingFileHandler):
            root.removeHandler(h)
            h.close()
    root.addHandler(handler)
    root.setLevel(level)
    return path
