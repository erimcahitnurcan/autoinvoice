"""Logging and the audit trail of the RPA workflow.

* The log (``autoinvoice.log``) is for operators: what happened, warnings, tracebacks.
* The audit trail (``audit.jsonl``) is for accounting: one JSON object per handled
  file, appended and never rewritten, so every decision of the bot can be traced.
"""

import json
import logging
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

LOGGER_NAME = "autoinvoice.rpa"
_LOG_FORMAT = "%(asctime)s %(levelname)-7s %(message)s"
_MAX_LOG_BYTES = 1_000_000
_LOG_BACKUPS = 5
# Line breaks and terminal escape codes in file names must not forge log lines.
_CONTROL_ESCAPES = {code: f"\\x{code:02x}" for code in [*range(32), 127]} | {
    ord("\n"): "\\n",
    ord("\r"): "\\r",
    ord("\t"): "\\t",
    0x85: "\\x85",
    0x2028: "\\u2028",
    0x2029: "\\u2029",
}


class _OneLinePerMessage(logging.Filter):
    """Escape control characters in the message; tracebacks keep their line breaks."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        safe = message.translate(_CONTROL_ESCAPES)
        if safe != message:
            record.msg, record.args = safe, None
        return True


def configure_logging(log_file: str | Path, *, level: int = logging.INFO) -> logging.Logger:
    """Log to the console and to a rotating file (5 x 1 MB at most)."""
    log_file = Path(log_file)
    log_file.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level)
    for handler in list(logger.handlers):  # configuring twice must not duplicate lines
        logger.removeHandler(handler)
        handler.close()

    formatter = logging.Formatter(_LOG_FORMAT)
    file_handler = RotatingFileHandler(
        log_file, maxBytes=_MAX_LOG_BYTES, backupCount=_LOG_BACKUPS, encoding="utf-8"
    )
    console_handler = logging.StreamHandler()
    for handler in (file_handler, console_handler):
        handler.setFormatter(formatter)
        handler.addFilter(_OneLinePerMessage())
        logger.addHandler(handler)
    return logger


class AuditLog:
    """Append-only JSON Lines file with one entry per handled file."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, **fields: Any) -> None:
        entry = {"timestamp": datetime.now(UTC).isoformat(timespec="seconds"), **fields}
        with self.path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
