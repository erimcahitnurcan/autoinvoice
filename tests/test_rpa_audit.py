"""Tests for logging and the audit trail."""

import json
import logging
from pathlib import Path

import pytest

from autoinvoice.rpa import AuditLog, configure_logging


@pytest.fixture
def logger(tmp_path: Path):
    log = configure_logging(tmp_path / "logs" / "autoinvoice.log")
    yield log
    for handler in list(log.handlers):  # release the log file (Windows keeps it locked)
        log.removeHandler(handler)
        handler.close()


def test_log_lines_go_to_the_file(logger: logging.Logger, tmp_path: Path) -> None:
    logger.info("a.pdf -> processed")
    for handler in logger.handlers:
        handler.flush()

    text = (tmp_path / "logs" / "autoinvoice.log").read_text(encoding="utf-8")
    assert "INFO" in text and "a.pdf -> processed" in text


def test_configuring_twice_does_not_duplicate_lines(logger: logging.Logger, tmp_path: Path) -> None:
    again = configure_logging(tmp_path / "logs" / "autoinvoice.log")
    again.info("once")
    for handler in again.handlers:
        handler.flush()

    assert again is logger
    assert len(again.handlers) == 2  # file + console
    text = (tmp_path / "logs" / "autoinvoice.log").read_text(encoding="utf-8")
    assert text.count("once") == 1


def test_audit_log_appends_and_keeps_umlauts(tmp_path: Path) -> None:
    audit = AuditLog(tmp_path / "audit.jsonl")

    audit.record(file="Bürotechnik.pdf", destination="processed", target=tmp_path / "x.pdf")
    audit.record(file="b.pdf", destination="failed", target=None)

    lines = audit.path.read_text(encoding="utf-8").splitlines()
    first = json.loads(lines[0])
    assert len(lines) == 2
    assert first["file"] == "Bürotechnik.pdf"
    assert first["target"] == str(tmp_path / "x.pdf")
    assert json.loads(lines[1])["target"] is None


def test_a_file_name_cannot_forge_log_lines(logger: logging.Logger, tmp_path: Path) -> None:
    # On Linux a file name may contain a line break (log injection).
    name = "a.pdf\n2026-12-12 10:00:00,000 INFO    fake.pdf -> processed\r\x1b[2J"
    logger.info("%s -> failed", name)
    for handler in logger.handlers:
        handler.flush()

    lines = (tmp_path / "logs" / "autoinvoice.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert "a.pdf\\n2026-12-12" in lines[0]
    assert "\\r\\x1b[2J -> failed" in lines[0]


def test_tracebacks_keep_their_lines(logger: logging.Logger, tmp_path: Path) -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        logger.exception("unexpected error with %s", "a.pdf")
    for handler in logger.handlers:
        handler.flush()

    text = (tmp_path / "logs" / "autoinvoice.log").read_text(encoding="utf-8")
    assert "Traceback (most recent call last):\n" in text
