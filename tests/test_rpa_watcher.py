"""Tests for the inbox watcher."""

import threading
from datetime import date
from pathlib import Path

import pytest

from autoinvoice.rpa import Destination, StabilityTracker, WorkflowFolders
from autoinvoice.rpa.watcher import watch
from autoinvoice.storage import InvoiceDatabase
from tests.pdf_factory import text_invoice_pdf

TODAY = date(2026, 12, 10)


@pytest.fixture
def folders(tmp_path: Path) -> WorkflowFolders:
    folders = WorkflowFolders.under(tmp_path / "out", inbox=tmp_path / "inbox")
    folders.ensure()
    return folders


def test_file_is_ready_only_after_it_stopped_changing(tmp_path: Path) -> None:
    file = tmp_path / "growing.pdf"
    file.write_bytes(b"%PDF part 1")
    tracker = StabilityTracker()

    assert tracker.ready([file]) == []  # first sighting
    with file.open("ab") as handle:
        handle.write(b" part 2")  # still being copied
    assert tracker.ready([file]) == []
    assert tracker.ready([file]) == [file]  # unchanged since the last look


def test_vanished_file_is_ignored(tmp_path: Path) -> None:
    tracker = StabilityTracker()
    assert tracker.ready([tmp_path / "gone.pdf"]) == []


def test_watch_processes_new_files(folders: WorkflowFolders, tmp_path: Path) -> None:
    text_invoice_pdf(folders.inbox / "a.pdf")
    seen = []

    with InvoiceDatabase(tmp_path / "w.db") as db:
        cycles = watch(folders, db, interval=0, max_cycles=2, today=TODAY, on_result=seen.append)

    assert cycles == 2
    assert [r.destination for r in seen] == [Destination.PROCESSED]
    assert (folders.processed / "a.pdf").is_file()


def test_watch_picks_up_files_that_arrive_later(folders: WorkflowFolders, tmp_path: Path) -> None:
    seen = []

    def deliver_after_first_cycle(cycle: int) -> None:
        if cycle == 1:
            text_invoice_pdf(folders.inbox / "late.pdf")

    with InvoiceDatabase(tmp_path / "w.db") as db:
        watch(
            folders,
            db,
            interval=0,
            max_cycles=3,
            today=TODAY,
            on_result=seen.append,
            on_cycle=deliver_after_first_cycle,
        )

    assert [r.source.name for r in seen] == ["late.pdf"]


def test_watch_stops_when_asked(folders: WorkflowFolders, tmp_path: Path) -> None:
    stop = threading.Event()
    stop.set()

    with InvoiceDatabase(tmp_path / "w.db") as db:
        assert watch(folders, db, interval=60, stop=stop) == 0  # returns at once


def test_watch_rejects_negative_interval(folders: WorkflowFolders, tmp_path: Path) -> None:
    with InvoiceDatabase(tmp_path / "w.db") as db, pytest.raises(ValueError):
        watch(folders, db, interval=-1, max_cycles=1)
