"""The file log always goes through masking."""

import logging
from pathlib import Path

from vela.services import app_logging


def test_log_lines_are_masked_before_reaching_disk(tmp_path: Path) -> None:
    path = app_logging.configure(tmp_path, lambda s: s.replace("secret", "***"))
    logging.getLogger("trial").warning("password secret sent")
    for h in logging.getLogger().handlers:
        h.flush()
    text = path.read_text(encoding="utf-8")
    assert "password *** sent" in text
    assert "secret" not in text
    for h in list(logging.getLogger().handlers):
        if isinstance(h, logging.handlers.RotatingFileHandler):
            logging.getLogger().removeHandler(h)
            h.close()
