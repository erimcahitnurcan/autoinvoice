"""Tests for the command line of scripts/run_workflow.py."""

import importlib.util
import logging
from pathlib import Path

import pytest

from autoinvoice.rpa.audit import LOGGER_NAME

SCRIPT = Path(__file__).parents[1] / "scripts" / "run_workflow.py"


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("run_workflow", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def release_log():
    yield
    log = logging.getLogger(LOGGER_NAME)
    for handler in list(log.handlers):  # Windows keeps the log file locked otherwise
        log.removeHandler(handler)
        handler.close()


def test_vies_is_off_by_default(script) -> None:
    assert script.parse_args([]).vies is False
    assert script.parse_args(["--vies"]).vies is True


def test_once_with_vies_on_an_empty_inbox(script, tmp_path: Path, release_log) -> None:
    out = tmp_path / "out"
    code = script.main(["--once", "--vies", "--inbox", str(tmp_path / "in"), "--out", str(out)])

    assert code == 0
    log = (out / "logs" / "autoinvoice.log").read_text(encoding="utf-8")
    assert "VIES check: on" in log
